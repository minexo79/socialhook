# 設定檔

## config.json 範例

```json
{
  "settings": {
    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ...",
    "locale": "zh-TW",
    "browser_channel": "chromium",
    "browser_executable_path": "",
    "headless": true,
    "viewport_width": 1280,
    "viewport_height": 2000,
    "scroll_times": 3,
    "page_timeout_sec": 45,
    "fb_cookies": "",
    "default_interval_minutes": 15,
    "webhook_username": "SocialHook",
    "webhook_avatar_url": "",
    "embed_color": "#1877F2",
    "theme_color": "#1877F2"
  },
  "pages": [
    {
      "id": "a1b2c3d4",
      "name": "某音樂祭",
      "url": "https://www.facebook.com/somefestival",
      "enabled": true,
      "interval_minutes": 15,
      "max_posts": 10,
      "webhooks": ["https://discord.com/api/webhooks/123/xxxx"],
      "include_keywords": ["志工", "re:徵(求|選)"],
      "exclude_keywords": ["抽獎"],
      "mention": "",
      "notify_existing": false
    }
  ]
}
```
