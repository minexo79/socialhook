# SocialHook

定時抓 Facebook 公開粉絲專頁的新貼文，推送到 Discord webhook，附管理網頁。

## Docker 部署

```bash
cp .env.example .env        # 改 ADMIN_PASSWORD
docker compose up -d --build
docker compose logs -f
```

打開 http://localhost:8000 ，帳號 `admin`。資料存在 `./data`。

## 專案架構

```
app/
  __init__.py          Flask app factory，啟動排程器
  config.py            環境變數設定
  store.py             config.json / state.json 讀寫與驗證
  worker.py            排程、比對新貼文、關鍵字過濾、推送
  discord.py           Discord webhook（含 429 限流重試）
  scrapers/
    base.py            Fetcher 介面、貼文 ID 解析
    playwright_fb.py   FB 粉專抓取（Playwright）
  views.py / auth.py   管理網頁、登入、CSRF
  templates/ static/   Bootstrap 介面
```

之後要加 IG、Threads 等來源，在 `app/scrapers/` 加一個新的 Fetcher 並在 `scrapers/__init__.py` 註冊即可。

其餘說明（使用、設定、開發）見 [doc/](doc/)。
