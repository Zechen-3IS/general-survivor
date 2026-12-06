"""后台线程：按间隔刷新进行中赛事的丘网比分。"""

from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger(__name__)

_started = False
_lock = threading.Lock()


def start_live_poller() -> None:
    global _started
    from app.core.config import get_settings

    settings = get_settings()
    if not settings.live_sync_enabled:
        logger.info("live poller disabled")
        return
    with _lock:
        if _started:
            return
        _started = True
    interval = max(15, int(settings.live_poll_seconds or 30))

    def _loop() -> None:
        from app.core.db import SessionLocal
        from app.domain.live_sync import refresh_all_live

        while True:
            db = SessionLocal()
            try:
                info = refresh_all_live(db)
                logger.info("live poller tick n=%s", info.get("n"))
            except Exception:  # noqa: BLE001
                logger.exception("live poller tick failed")
                try:
                    db.rollback()
                except Exception:  # noqa: BLE001
                    pass
            finally:
                db.close()
            time.sleep(interval)

    threading.Thread(target=_loop, name="live-poller", daemon=True).start()
    logger.info("live poller started interval=%ss", interval)
