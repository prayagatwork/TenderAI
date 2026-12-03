#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import signal

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services.automation import (
    dispatch_due_bid_reminders,
    enqueue_overdue_review_sla_alerts,
    scan_document_expiries,
)
from app.services.webhook_outbox import deliver_pending_outbox_events


async def cycle(batch_size: int) -> dict[str, object]:
    settings = get_settings()
    with SessionLocal() as db:
        expiries = scan_document_expiries(db, batch_size=batch_size)
        reminders = dispatch_due_bid_reminders(db, batch_size=batch_size)
        reviews = enqueue_overdue_review_sla_alerts(db, batch_size=batch_size)
        webhooks = None
        if settings.webhook_allowed_host_list and len(settings.webhook_secret_key) == 32:
            webhooks = await deliver_pending_outbox_events(
                db,
                settings=settings,
                limit=min(batch_size, 100),
            )
    return {
        "expiry_events": expiries.events_enqueued,
        "documents_expired": expiries.documents_expired,
        "reminders_dispatched": reminders.reminders_dispatched,
        "review_sla_events": reviews.events_enqueued,
        "webhooks_claimed": webhooks.claimed if webhooks else 0,
        "webhooks_delivered": webhooks.delivered if webhooks else 0,
        "webhooks_pending": webhooks.pending if webhooks else 0,
        "webhooks_failed": webhooks.failed if webhooks else 0,
    }


async def run(*, once: bool, interval_seconds: int, batch_size: int) -> None:
    settings = get_settings()
    if settings.is_deployed:
        settings.assert_production_ready()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signum, stop.set)
        except NotImplementedError:  # pragma: no cover - non-POSIX event loops
            pass
    while not stop.is_set():
        try:
            result = await cycle(batch_size)
            print(json.dumps({"status": "ok", **result}, separators=(",", ":")), flush=True)
        except Exception as exc:
            # Fixed error output avoids leaking payloads, signing secrets, or
            # document metadata into worker logs.
            print(
                json.dumps(
                    {"status": "error", "error_type": type(exc).__name__},
                    separators=(",", ":"),
                ),
                flush=True,
            )
        if once:
            return
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
        except TimeoutError:
            continue


def main() -> None:
    parser = argparse.ArgumentParser(description="Run TenderAI workflow automation and webhook delivery.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=15)
    parser.add_argument("--batch-size", type=int, default=100)
    args = parser.parse_args()
    if not 1 <= args.interval_seconds <= 300:
        raise SystemExit("--interval-seconds must be between 1 and 300")
    if not 1 <= args.batch_size <= 500:
        raise SystemExit("--batch-size must be between 1 and 500")
    asyncio.run(
        run(
            once=args.once,
            interval_seconds=args.interval_seconds,
            batch_size=args.batch_size,
        )
    )


if __name__ == "__main__":
    main()
