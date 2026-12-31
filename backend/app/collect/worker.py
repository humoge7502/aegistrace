"""Standalone ingestion queue worker.

Usage:
    python -m backend.app.collect.worker --once     # drain one job then exit
    python -m backend.app.collect.worker            # poll until SIGINT/stop file

Run this on separate hosts with `AEGISTRACE_INGEST_WORKER_ENABLED=false` on the
API instances for horizontal ingestion scaling.
"""

from __future__ import annotations

import argparse
import logging
import time

from backend.app.collect.queue import process_one
from backend.app.core.config import get_settings
from backend.app.core.db import make_engine

logger = logging.getLogger("aegistrace.worker")


def main() -> int:
    parser = argparse.ArgumentParser(description="AegisTrace ingestion queue worker")
    parser.add_argument("--once", action="store_true", help="process queued jobs until empty, then exit")
    parser.add_argument("--poll", type=float, default=None, help="poll interval seconds")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    settings = get_settings()
    engine = make_engine(settings.database_url)
    poll = args.poll if args.poll is not None else settings.ingest_async_poll_seconds
    cache: dict = {}
    processed = 0
    try:
        while True:
            did = process_one(engine, settings, signer_cache=cache)
            if did:
                processed += 1
                if args.once:
                    continue
                continue
            if args.once:
                break
            time.sleep(max(0.05, poll))
    except KeyboardInterrupt:  # pragma: no cover
        pass
    finally:
        engine.dispose()
    logger.info("worker exiting (processed=%d)", processed)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
