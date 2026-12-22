from __future__ import annotations

import json
from datetime import datetime

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from . import discord
from .auth import check_login, login_required
from .logbuffer import buffer_handler
from .scrapers import FetchContext, FetchError, SourceSpec, fetch_posts
from .store import BROWSER_CHANNELS, UA_PRESETS, WEBHOOK_RE, ValidationError

bp = Blueprint("main", __name__)

STATUS_LABELS = {
    # status: (label, bootstrap icon, badge color)
    "sent": ("Sent", "check-circle-fill", "success"),
    "failed": ("Failed", "x-circle-fill", "danger"),
    "filtered": ("Filtered", "funnel-fill", "warning"),
    "seeded": ("Recorded", "bookmark-fill", "secondary"),
    "expired": ("Too old", "clock-history", "secondary"),
}


def store():
    return current_app.extensions["store"]


def poller():
    return current_app.extensions["poller"]


@bp.app_context_processor
def inject_globals():
    s = store().settings()
    return {
        "theme_color": s["theme_color"],
        "STATUS_LABELS": STATUS_LABELS,
        "poller_running": poller().running if poller() else False,
    }


# ---------- login ----------
@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if check_login(request.form.get("username", ""), request.form.get("password", "")):
            session.clear()
            session["logged_in"] = True
            session.permanent = True
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("main.dashboard"))
        flash("Wrong username or password", "error")
    return render_template("login.html")


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("main.login"))


@bp.get("/healthz")
def healthz():
    return {"ok": True}


# ---------- dashboard ----------
@bp.get("/")
@login_required
def dashboard():
    pages = store().pages()
    states = {p["id"]: store().page_state(p["id"]) for p in pages}
    hist = store().history()
    stats = {
        "pages": len(pages),
        "enabled": sum(1 for p in pages if p["enabled"]),
        "sent": sum(1 for h in hist if h["status"] == "sent"),
        "errors": sum(1 for p in pages if states[p["id"]]["last_error"]),
    }
    return render_template(
        "dashboard.html",
        pages=pages,
        states=states,
        recent=hist[:8],
        stats=stats,
        next_run=poller().next_run(),
        last_tick=poller().last_tick,
    )


@bp.post("/run")
@login_required
def run_all():
    if poller().run_now():
        flash("Started scraping all enabled pages in the background", "info")
    else:
        flash("A scrape is already running", "error")
    return redirect(request.referrer or url_for("main.dashboard"))


# ---------- pages ----------
@bp.get("/pages")
@login_required
def pages():
    items = store().pages()
    states = {p["id"]: store().page_state(p["id"]) for p in items}
    return render_template(
        "pages.html",
        pages=items,
        states=states,
        default_interval=store().settings()["default_interval_minutes"],
    )


@bp.post("/pages/save")
@login_required
def page_save():
    f = request.form
    data = {
        "name": f.get("name", ""),
        "url": f.get("url", ""),
        "enabled": f.get("enabled") == "on",
        "interval_minutes": f.get("interval_minutes", "15"),
        "max_posts": f.get("max_posts", "10"),
        "webhooks": f.get("webhooks", ""),
        "include_keywords": f.get("include_keywords", ""),
        "exclude_keywords": f.get("exclude_keywords", ""),
        "mention": f.get("mention", ""),
        "notify_existing": f.get("notify_existing") == "on",
    }
    if f.get("id"):
        data["id"] = f["id"]
    try:
        page = store().upsert_page(data)
        flash(f"Saved \"{page['name']}\"", "info")
    except ValidationError as e:
        flash(str(e), "error")
    return redirect(url_for("main.pages"))


@bp.post("/pages/<pid>/toggle")
@login_required
def page_toggle(pid):
    p = store().get_page(pid) or abort(404)
    try:
        store().set_page_enabled(pid, not p["enabled"])
        flash(f"{'Disabled' if p['enabled'] else 'Enabled'} \"{p['name']}\"", "info")
    except ValidationError as e:
        flash(str(e), "error")
    return redirect(request.referrer or url_for("main.pages"))


@bp.post("/pages/<pid>/delete")
@login_required
def page_delete(pid):
    p = store().get_page(pid) or abort(404)
    store().delete_page(pid)
    flash(f"Deleted \"{p['name']}\"", "info")
    return redirect(url_for("main.pages"))


@bp.post("/pages/<pid>/run")
@login_required
def page_run(pid):
    p = store().get_page(pid) or abort(404)
    if poller().run_now(pid):
        flash(f"Started scraping \"{p['name']}\" in the background", "info")
    else:
        flash("A scrape is already running", "error")
    return redirect(request.referrer or url_for("main.pages"))


@bp.post("/pages/<pid>/reset")
@login_required
def page_reset(pid):
    p = store().get_page(pid) or abort(404)
    store().reset_page_state(pid)
    flash(f"Reset seen-post records for \"{p['name']}\"; the next run will record existing posts again", "info")
    return redirect(url_for("main.pages"))


@bp.get("/pages/<pid>/screenshot.png")
@login_required
def page_screenshot(pid):
    f = current_app.config["DATA_DIR"] / "debug" / f"source_{pid}.png"
    if not f.exists():
        abort(404)
    return send_file(f, mimetype="image/png", max_age=0)


@bp.post("/api/preview")
@login_required
def api_preview():
    """Scrape once without sending or recording, to see what gets parsed."""
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify(ok=False, error="Enter a page URL first"), 400
    spec = SourceSpec(id=data.get("id") or "preview", name="Preview", target=url,
                      max_posts=min(20, int(data.get("max_posts") or 5)))
    ctx = FetchContext(settings=store().settings(), data_dir=current_app.config["DATA_DIR"])
    try:
        posts = fetch_posts(spec, ctx)
    except FetchError as e:
        return jsonify(ok=False, error=str(e))
    finally:
        ctx.close()
    return jsonify(ok=True, posts=[
        {"id": p.external_id, "url": p.url, "text": p.text[:500], "image": p.image_url,
         "author": p.author} for p in posts
    ])


@bp.post("/api/webhook-test")
@login_required
def api_webhook_test():
    url = ((request.get_json(silent=True) or {}).get("url") or "").strip()
    if not WEBHOOK_RE.match(url):
        return jsonify(ok=False, error="Not a valid Discord webhook URL"), 400
    try:
        discord.send_test(url, store().settings())
    except discord.DiscordError as e:
        return jsonify(ok=False, error=str(e))
    return jsonify(ok=True)


# ---------- history ----------
@bp.get("/history")
@login_required
def history():
    pid = request.args.get("page") or None
    status = request.args.get("status") or None
    items = store().history(pid, status)
    return render_template("history.html", items=items[:200], pages=store().pages(),
                           cur_page=pid, cur_status=status)


@bp.post("/history/<uid>/resend")
@login_required
def history_resend(uid):
    try:
        poller().resend(uid)
        flash("Sent again", "info")
    except (ValueError, discord.DiscordError) as e:
        flash(f"Resend failed: {e}", "error")
    return redirect(request.referrer or url_for("main.history"))


# ---------- settings ----------
SIMPLE_FIELDS = ("webhook_username", "webhook_avatar_url", "embed_color",
                 "default_interval_minutes", "theme_color")
ADVANCED_FIELDS = ("user_agent", "locale", "viewport_width", "viewport_height", "scroll_times",
                   "page_timeout_sec", "browser_channel", "browser_executable_path")


@bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    # Flow: GET renders the Simple or Advanced tab (?mode=...).
    #       POST saves ONLY the fields of the tab that was submitted (the hidden "mode" input),
    #       so saving one tab never blanks the other tab's values; then redirects back to that tab.
    mode = request.values.get("mode", "simple")
    if mode not in ("simple", "advanced"):
        mode = "simple"
    if request.method == "POST":
        f = request.form
        if mode == "simple":
            data = {k: f.get(k, "") for k in SIMPLE_FIELDS}
            if f.get("clear_cookies") == "on":
                data["fb_cookies"] = ""
            elif f.get("fb_cookies", "").strip():
                data["fb_cookies"] = f["fb_cookies"].strip()
        else:
            data = {k: f.get(k, "") for k in ADVANCED_FIELDS}
            data["headless"] = f.get("headless") == "on"
        try:
            store().update_settings(data)
            flash("Settings saved", "info")
        except ValidationError as e:
            flash(str(e), "error")
        return redirect(url_for("main.settings", mode=mode))

    s = store().settings()
    cookie_count = 0
    if s["fb_cookies"]:
        from .scrapers.playwright_fb import parse_cookies
        try:
            cookie_count = len(parse_cookies(s["fb_cookies"]))
        except FetchError:
            cookie_count = -1
    return render_template("settings.html", s=s, mode=mode, ua_presets=UA_PRESETS, channels=BROWSER_CHANNELS,
                           cookie_count=cookie_count, config_path=str(store().config_path))


@bp.get("/settings/export")
@login_required
def settings_export():
    data = store().export_config()
    if request.args.get("cookies") != "1":
        data["settings"]["fb_cookies"] = ""
    body = json.dumps(data, ensure_ascii=False, indent=2)
    fname = f"socialhook-config-{datetime.now():%Y%m%d-%H%M}.json"
    return Response(body, mimetype="application/json",
                    headers={"Content-Disposition": f"attachment; filename={fname}"})


@bp.post("/settings/import")
@login_required
def settings_import():
    file = request.files.get("file")
    if not file:
        flash("Choose a file", "error")
        return redirect(url_for("main.settings", mode="advanced"))
    try:
        raw = json.load(file.stream)
        keep_cookies = not (raw.get("settings") or {}).get("fb_cookies")
        old_cookies = store().settings()["fb_cookies"]
        store().import_config(raw)
        if keep_cookies and old_cookies:
            store().update_settings({"fb_cookies": old_cookies})
        flash("Config imported", "info")
    except (json.JSONDecodeError, UnicodeDecodeError):
        flash("Not a valid JSON file", "error")
    except ValidationError as e:
        flash(f"Import failed: {e}", "error")
    return redirect(url_for("main.settings", mode="advanced"))


@bp.post("/settings/reload")
@login_required
def settings_reload():
    store().reload()
    flash("Reloaded from config.json", "info")
    return redirect(url_for("main.settings", mode="advanced"))


# ---------- log / status ----------
@bp.get("/logs")
@login_required
def logs():
    return render_template("logs.html")


@bp.get("/api/logs")
@login_required
def api_logs():
    return jsonify(buffer_handler.since(request.args.get("since", 0, type=int)))


@bp.get("/api/status")
@login_required
def api_status():
    p = poller()
    return jsonify(running=p.running, current=p.current_page, last_tick=p.last_tick,
                   next_run=p.next_run())
