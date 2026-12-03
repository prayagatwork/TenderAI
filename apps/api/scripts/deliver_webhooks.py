#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services.webhook_outbox import deliver_pending_outbox_events


async def run(limit: int) -> int:
    with SessionLocal() as db:
        batch = await deliver_pending_outbox_events(
            db,
            settings=get_settings(),
            limit=limit,
        )
    print(
        json.dumps(
            {
                "claimed": batch.claimed,
                "delivered": batch.delivered,
                "pending": batch.pending,
                "failed": batch.failed,
                "events": [
                    {
                        "event_id": result.event_id,
                        "status": result.status,
                        "attempts": result.attempts,
                        "http_attempts": result.http_attempts,
                    }
                    for result in batch.results
                ],
            },
            separators=(",", ":"),
        )
    )
    return 1 if batch.failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Deliver one bounded TenderAI webhook outbox batch.")
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()
    if not 1 <= args.limit <= 100:
        raise SystemExit("--limit must be between 1 and 100")
    raise SystemExit(asyncio.run(run(args.limit)))


if __name__ == "__main__":
    main()
