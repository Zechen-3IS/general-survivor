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
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO)

    def _loop() -> None:
        from app.core.db import SessionLocal
        from app.domain.entry_ops import ensure_scheduled_wta_close_and_allocate
        from app.domain.live_sync import refresh_all_live

        while True:
            db = SessionLocal()
            try:
                closed = ensure_scheduled_wta_close_and_allocate(db)
                if closed:
                    logger.info("scheduled wta close/allocate %s", closed)
                info = refresh_all_live(db)
                ready = [
                    r.get("tournamentId")
                    for r in (info.get("results") or [])
                    if r.get("fetched")
                ]
                waiting = [
                    r.get("tournamentId")
                    for r in (info.get("results") or [])
                    if r.get("skipped") == "draw_not_ready"
                ]
                logger.info(
                    "live poller tick n=%s ready=%s waiting=%s",
                    info.get("n"),
                    len(ready),
                    len(waiting),
                )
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
