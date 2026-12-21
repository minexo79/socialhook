"""SocialHook: new Facebook page posts -> Discord webhook."""
from __future__ import annotations

import atexit
import logging
import os
from datetime import timedelta

from flask import Flask

from .auth import csrf_protect, csrf_token, ensure_secrets
from .config import Config
from .logbuffer import setup_logging
from .store import Store
from .worker import Poller

log = logging.getLogger("socialhook")


def create_app(config_object: type = Config) -> Flask:
    setup_logging()
    app = Flask(__name__)
    app.config.from_object(config_object)
    app.permanent_session_lifetime = timedelta(days=7)
    ensure_secrets(app)

    store = Store(app.config["DATA_DIR"])
    poller = Poller(store, app.config["SCHEDULER_TICK_SECONDS"], app.config["TIMEZONE"])
    app.extensions["store"] = store
    app.extensions["poller"] = poller

    app.before_request(csrf_protect)
    app.jinja_env.globals["csrf_token"] = csrf_token

    from .views import bp

    app.register_blueprint(bp)

    # flask --debug spawns two processes; start the scheduler only in the serving one
    is_reloader_parent = app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
    if app.config["SCHEDULER_ENABLED"] and not is_reloader_parent:
        poller.start()
        atexit.register(poller.shutdown)

    log.info("SocialHook started, data dir: %s", app.config["DATA_DIR"])
    return app
