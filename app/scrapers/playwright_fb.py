"""Scrape posts (link, text, image) from a Facebook page with Playwright + your FB cookie.

Facebook's DOM is obfuscated and changes often, so this uses several selectors plus
text heuristics. On failure a screenshot is saved to DATA_DIR/debug/source_<id>.png.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from urllib.parse import urlparse

from .base import (
    FetchContext,
    FetchError,
    ScrapedPost,
    SourceSpec,
    clean_fb_url,
    extract_post_id,
    text_hash,
)
from .posttime import parse_post_time

log = logging.getLogger("socialhook.playwright")

_SAMESITE = {
    "no_restriction": "None",
    "none": "None",
    "lax": "Lax",
    "strict": "Strict",
}


def parse_cookies(raw: str) -> list[dict]:
    """Two formats are supported:
    1. JSON array exported by Cookie-Editor / EditThisCookie
    2. Browser header format: c_user=123; xs=abc; datr=...
    """
    raw = (raw or "").strip()
    if not raw:
        return []
    cookies: list[dict] = []
    if raw.startswith("["):
        try:
            items = json.loads(raw)
        except json.JSONDecodeError as e:
            raise FetchError(f"Invalid cookie JSON: {e}") from e
        for c in items:
            if not c.get("name"):
                continue
            ck = {
                "name": c["name"],
                "value": str(c.get("value", "")),
                "domain": c.get("domain") or ".facebook.com",
                "path": c.get("path") or "/",
                "secure": bool(c.get("secure", True)),
                "httpOnly": bool(c.get("httpOnly", False)),
            }
            ss = _SAMESITE.get(str(c.get("sameSite", "")).lower())
            if ss:
                ck["sameSite"] = ss
            exp = c.get("expirationDate") or c.get("expires")
            if isinstance(exp, (int, float)) and exp > 0:
                ck["expires"] = float(exp)
            cookies.append(ck)
    else:
        for part in raw.split(";"):
            if "=" not in part:
                continue
            name, value = part.split("=", 1)
            cookies.append(
                {
                    "name": name.strip(),
                    "value": value.strip(),
                    "domain": ".facebook.com",
                    "path": "/",
                    "secure": True,
                    "httpOnly": False,
                }
            )
    return cookies


def normalize_target(target: str) -> str:
    t = target.strip()
    if not t:
        raise FetchError("The page URL is empty")
    if not t.startswith("http"):
        t = "https://www.facebook.com/" + t.lstrip("/")
    p = urlparse(t)
    host = p.netloc.lower()
    if not (host == "facebook.com" or host.endswith(".facebook.com") or host == "fb.com"):
        raise FetchError("Only facebook.com URLs are supported")
    # always use the desktop site
    return p._replace(scheme="https", netloc="www.facebook.com").geturl()


# Runs in the page: find post containers and extract data
_EXTRACT_JS = r"""
(maxPosts) => {
  const SELECTORS = [
    'div[aria-posinset]',
    'div[data-pagelet^="TimelineFeedUnit"]',
    'div[data-pagelet^="FeedUnit"]',
    'div[role="feed"] > div',
    'div[role="article"]',
  ];
  let cands = [];
  for (const sel of SELECTORS) {
    cands = cands.concat([...document.querySelectorAll(sel)]);
  }
  // Dedupe: keep only outermost containers (comments are role=article nested in posts)
  cands = [...new Set(cands)];
  const roots = cands.filter(el => !cands.some(o => o !== el && o.contains(el)));

  const POST_RE = /\/(posts|permalink|videos|reel)\/|story_fbid=|pfbid|\/photos\/|[?&]fbid=/;
  const out = [];
  for (const el of roots) {
    // Make FB swap href="#" timestamp links for real URLs
    el.querySelectorAll('a').forEach(a => {
      ['mouseover', 'focus'].forEach(t => a.dispatchEvent(new Event(t, {bubbles: true})));
    });
    const links = [...el.querySelectorAll('a[href]')].map(a => a.href);
    const permalink = links.find(h => POST_RE.test(h) && !/comment_id=/.test(h)) || '';

    let text = '';
    const msg = el.querySelector('[data-ad-preview="message"], [data-ad-comet-preview="message"]');
    if (msg) text = msg.innerText;
    if (!text) {
      const blocks = [...el.querySelectorAll('div[dir="auto"], span[dir="auto"]')]
        .map(d => d.innerText.trim())
        .filter(t => t.length > 0);
      blocks.sort((a, b) => b.length - a.length);
      text = blocks[0] || '';
    }

    const imgs = [...el.querySelectorAll('img')]
      .filter(i => (i.naturalWidth || i.width) >= 200 && /fbcdn|scontent/.test(i.src))
      .map(i => i.src);

    let author = '';
    const h = el.querySelector('h2, h3, h4');
    if (h) author = h.innerText.split('\n')[0].trim();

    // Candidate timestamp strings in page order; Python takes the first one it can parse.
    // Comment links are skipped: their time is the comment's, not the post's.
    const times = [...el.querySelectorAll('a[href], abbr')]
      .filter(a => a.tagName === 'ABBR' || (POST_RE.test(a.href) && !/comment_id=/.test(a.href)))
      .flatMap(a => [a.getAttribute('aria-label'), a.innerText])
      .map(s => (s || '').trim())
      .filter(s => s && s.length <= 40);

    if (!text && !permalink && imgs.length === 0) continue;
    out.push({ permalink, text, image: imgs[0] || '', author, times });
    if (out.length >= maxPosts) break;
  }
  return out;
}
"""

_SEE_MORE_JS = r"""
() => {
  const labels = ['See more', 'See More', '查看更多', '顯示更多', '更多'];
  let n = 0;
  document.querySelectorAll('div[role="button"], span[role="button"]').forEach(b => {
    const t = (b.innerText || '').trim();
    if (labels.includes(t)) { try { b.click(); n++; } catch (e) {} }
  });
  return n;
}
"""

# Closes the "See more from X / Log in" wall FB shows to logged-out visitors (and other popups).
# 1) click any Close button, 2) if a dialog containing a login form remains, remove it,
# 3) restore page scrolling (FB locks body overflow while the dialog is open).
_CLOSE_DIALOG_JS = r"""
() => {
  const CLOSE = ['Close', 'close', '關閉', '关闭', 'Close dialog', '關閉對話框', 'Not now', '稍後再說', '以後再說'];
  let n = 0;
  document.querySelectorAll('[aria-label][role="button"], div[aria-label], span[aria-label]').forEach(b => {
    if (CLOSE.includes(b.getAttribute('aria-label')) && b.closest('div[role="dialog"], div[data-nosnippet]')) {
      try { b.click(); n++; } catch (e) {}
    }
  });
  const isLoginWall = d =>
    d.querySelector('input[name="email"], input[type="password"], #login_form, form[action*="login"]') ||
    /Log in|登入|Create new account|建立新帳號/.test(d.innerText || '');
  document.querySelectorAll('div[role="dialog"]').forEach(d => {
    if (isLoginWall(d)) {
      // remove the dialog's top-level wrapper so the dimmed backdrop goes with it
      let root = d;
      while (root.parentElement && root.parentElement !== document.body &&
             root.parentElement.querySelectorAll('div[role="dialog"]').length === 1 &&
             !root.parentElement.querySelector('div[role="feed"], div[role="main"]')) {
        root = root.parentElement;
      }
      try { root.remove(); n++; } catch (e) {}
    }
  });
  document.body.style.setProperty('overflow', 'auto', 'important');
  document.documentElement.style.setProperty('overflow', 'auto', 'important');
  return n;
}
"""


class FacebookScraper:
    def _browser(self, ctx: FetchContext):
        def factory():
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as e:  # pragma: no cover
                raise FetchError("playwright is not installed") from e
            s = ctx.settings
            opts: dict = {
                "headless": bool(s.get("headless", True)),
                "args": ["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            }
            exe = (s.get("browser_executable_path") or "").strip()
            channel = s.get("browser_channel") or "chromium"
            if exe:
                opts["executable_path"] = exe
            elif channel in ("chrome", "msedge"):
                opts["channel"] = channel
            pw = sync_playwright().start()
            try:
                browser = pw.chromium.launch(**opts)
            except Exception as e:  # noqa: BLE001
                pw.stop()
                hint = ("Run `playwright install chromium`, or switch to Edge / Chrome in Settings > Advanced"
                        if channel == "chromium" and not exe else "Check that the browser is installed or the path is correct")
                raise FetchError(f"Cannot launch browser ({exe or channel}): {hint}. Original error: {str(e).splitlines()[0]}") from e
            return pw, browser

        def closer(res):
            pw, browser = res
            try:
                browser.close()
            finally:
                pw.stop()

        return ctx.resource("playwright", factory, closer)[1]

    def _context(self, ctx: FetchContext):
        s = ctx.settings

        def factory():
            browser = self._browser(ctx)
            bctx = browser.new_context(
                user_agent=s.get("user_agent") or None,
                locale=s.get("locale") or "zh-TW",
                viewport={
                    "width": int(s.get("viewport_width") or 1280),
                    "height": int(s.get("viewport_height") or 2000),
                },
                timezone_id="Asia/Taipei",
            )
            cookies = parse_cookies(s.get("fb_cookies", ""))
            if cookies:
                bctx.add_cookies(cookies)
            return bctx

        return ctx.resource("pw_context", factory, lambda c: c.close())

    def fetch(self, source: SourceSpec, ctx: FetchContext) -> list[ScrapedPost]:
        """Flow:
        1. Validate/normalize the URL (facebook.com only, desktop site).
        2. Reuse the run's browser + cookie context, open a new tab.
        3. Open the page; a /login or /checkpoint redirect means the cookie is missing/expired.
        4. Wait for post containers, close popups, scroll to load more, expand "See more".
        5. Run _EXTRACT_JS in the page to get link / text / first image per post.
        6. Clean up: strip tracking params, derive a stable post ID (from the link, else a text hash),
           dedupe, return ScrapedPost objects.
        A screenshot is saved on every run for debugging.
        """
        url = normalize_target(source.target)
        timeout_ms = int(ctx.settings.get("page_timeout_sec") or 45) * 1000
        scrolls = int(ctx.settings.get("scroll_times") or 3)

        bctx = self._context(ctx)
        page = bctx.new_page()
        page.set_default_timeout(timeout_ms)
        try:
            log.info("[%s] Opening %s", source.name, url)
            page.goto(url, wait_until="domcontentloaded")
            cur = page.url
            if "/login" in cur or "/checkpoint" in cur:
                raise FetchError("Redirected to a login/checkpoint page: paste a Facebook cookie in Settings (or refresh an expired one)")
            try:
                page.wait_for_selector(
                    'div[aria-posinset], div[role="article"], div[role="feed"]',
                    timeout=timeout_ms,
                )
            except Exception as e:  # noqa: BLE001
                raise FetchError("No post containers found (login may be required, the URL may be wrong, or Facebook changed its layout)") from e

            self._dismiss_popups(page)
            for _ in range(max(0, scrolls)):
                page.mouse.wheel(0, 2500)
                page.wait_for_timeout(1500)
                self._dismiss_popups(page)  # the login wall often reappears after scrolling
            page.evaluate(_SEE_MORE_JS)
            page.wait_for_timeout(800)

            raw = page.evaluate(_EXTRACT_JS, source.max_posts)
            if not raw:
                self._screenshot(page, ctx, source)
                log.warning("[%s] Page loaded but no posts were parsed (login wall or layout change?)", source.name)
            else:
                self._screenshot(page, ctx, source)  # keep the last view for the admin UI
        except FetchError:
            self._screenshot(page, ctx, source)
            raise
        except Exception as e:  # noqa: BLE001
            self._screenshot(page, ctx, source)
            raise FetchError(f"Playwright error: {e}") from e
        finally:
            page.close()

        posts: list[ScrapedPost] = []
        seen: set[str] = set()
        for item in raw:
            link = clean_fb_url(item.get("permalink") or "")
            text = _clean_text(item.get("text") or "")
            ext_id = extract_post_id(link) or text_hash(text + (item.get("image") or ""))
            if ext_id in seen:
                continue
            seen.add(ext_id)
            now = datetime.now()
            posted_at = next(filter(None, (parse_post_time(t, now) for t in item.get("times") or [])), None)
            posts.append(
                ScrapedPost(
                    external_id=ext_id,
                    url=link or url,
                    text=text,
                    author=item.get("author") or source.name,
                    image_url=item.get("image") or "",
                    posted_at=posted_at,
                )
            )
        log.info("[%s] Parsed %d posts", source.name, len(posts))
        return posts

    @staticmethod
    def _dismiss_popups(page) -> None:
        try:
            page.keyboard.press("Escape")
            page.evaluate(_CLOSE_DIALOG_JS)
            page.wait_for_timeout(300)
            page.evaluate(_CLOSE_DIALOG_JS)  # second pass for dialogs that animate in
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _screenshot(page, ctx: FetchContext, source: SourceSpec) -> None:
        try:
            d = ctx.data_dir / "debug"
            d.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(d / f"source_{source.id}.png"), full_page=False)
        except Exception:  # noqa: BLE001
            pass


_UI_NOISE = re.compile(r"\n?(See more|See translation|查看更多|顯示更多|查看翻譯)\s*$")


def _clean_text(t: str) -> str:
    t = _UI_NOISE.sub("", t.strip())
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()
