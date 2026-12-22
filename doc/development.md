# 開發與本機測試

## 運作流程

```
scheduler tick (every 60 s)            app/worker.py  Poller.tick
  └─ pick due pages (interval elapsed, or "Scrape now")
       └─ _run_page(page)
            ├─ scrape  → app/scrapers/playwright_fb.py  (Playwright + FB cookie → link, text, image, post time)
            ├─ dedupe  → drop post IDs already in state.json "seen"
            ├─ first run? → only record as "seeded" (no sending)
            └─ _deliver(post)
                 ├─ older than the check interval (+5 min), or time unreadable → "expired"
                 ├─ keyword filter (include / exclude, re: supported) → "filtered"
                 └─ app/discord.py  build embed → POST each webhook (retry / 429 aware)
                      → history: "sent" / "failed"
```

Web UI: `app/views.py` (routes) → `app/templates/*` (English UI). Settings 有 **Simple**（cookie、Discord 外觀、預設間隔、主題）與 **Advanced**（瀏覽器、User-Agent、視窗、逾時、設定匯入/匯出）兩個分頁。儲存：`app/store.py` → `data/config.json`（設定、粉專）與 `data/state.json`（已見貼文、紀錄）。

## 單元測試

```bash
python -m unittest discover -s tests
```

## 本機測試（miniforge）

```bash
mamba env create -f environment.yml      # 或 conda env create -f environment.yml
conda activate socialhook

# 二選一：
playwright install chromium              # A. 下載 Playwright 的 Chromium
#                                          B. 不裝，到網頁「設定」把瀏覽器改成 Edge 或 Chrome

# Windows PowerShell
$env:ADMIN_PASSWORD="pw"; python wsgi.py
# macOS / Linux
ADMIN_PASSWORD=pw python wsgi.py
```

打開 http://127.0.0.1:8000 ，帳號 `admin`。本機除錯時可在設定頁取消「無頭模式」，看瀏覽器實際行為。

> Windows 上 gunicorn 不能用，本機用 `python wsgi.py`；Docker 內才用 gunicorn。

## Docker 補充

- 資料（`config.json`、`state.json`、截圖）在 `./data`，掛載到容器的 `/data`
- 映像檔用 Playwright 內建 Chromium（容器內瀏覽器設定請保持 `chromium` + 無頭模式）
- 只能跑 **1 個 gunicorn worker**（排程器在 app 行程裡，多個 worker 會重複推送），已在 `gunicorn.conf.py` 設好
