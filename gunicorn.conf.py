# 排程器跑在 app 行程裡，所以只能有 1 個 worker（不然會重複抓、重複推送）；
# 用多執行緒處理網頁請求。
bind = "0.0.0.0:8000"
workers = 1
worker_class = "gthread"
threads = 8
# 「預覽抓取」會同步開瀏覽器，需要比較長的逾時
timeout = 180
graceful_timeout = 30
accesslog = "-"
errorlog = "-"
loglevel = "info"
