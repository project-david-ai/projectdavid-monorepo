"""Advance enrolled owners only. The background loop is disabled by default."""

import argparse
import logging
import os
import time

from sqlalchemy import select

from src.api.entities_api.services.ingestion.storage_entitlement import (
    OWNER,
    enroll,
    enroll_existing,
    reconcile_once,
)

log = logging.getLogger(__name__)


def advance(sessions, payer, *, budget=32):
    """Bound work per owner. Each step reacquires its lock and commits independently."""
    for _ in range(budget):
        result = reconcile_once(sessions, payer, renew=True)
        if result in ("idle", "denied", "wallet-closed"):
            return result
    return "backlog"


def sweep(sessions, *, page_size=100):
    after = None
    while True:
        statement = (
            select(OWNER.c.payer)
            .where(OWNER.c.phase != "terminated")
            .order_by(OWNER.c.payer)
            .limit(page_size)
        )
        if after is not None:
            statement = statement.where(OWNER.c.payer > after)
        with sessions() as db:
            payers = db.scalars(statement).all()
        if not payers:
            return
        for payer in payers:
            try:
                advance(sessions, payer)
            except Exception as exc:
                log.warning("Storage reconciliation deferred (%s)", type(exc).__name__)
        after = payers[-1]


def serve(sessions):
    while True:
        if all(
            os.getenv(key) == "1"
            for key in (
                "VECTOR_STORAGE_BILLING_AUTOMATION",
                "VECTOR_STORAGE_BILLING_TRANSPORT",
                "VECTOR_INVENTORY_SHADOW",
            )
        ):
            try:
                sweep(sessions)
            except Exception as exc:
                log.warning("Storage sweep deferred (%s)", type(exc).__name__)
        time.sleep(30)


def main():
    from src.api.entities_api.db.database import SessionLocal

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payer", nargs="?")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--enroll-empty", action="store_true")
    actions.add_argument("--enroll-existing", action="store_true")
    actions.add_argument("--serve", action="store_true")
    actions.add_argument("--no-renew", action="store_true")
    args = parser.parse_args()
    if args.serve:
        if args.payer:
            parser.error("--serve does not accept a payer")
        serve(SessionLocal)
        return
    if not args.payer:
        parser.error("a payer is required")
    if args.enroll_empty:
        result = enroll(SessionLocal, args.payer)
    elif args.enroll_existing:
        from qdrant_client import QdrantClient

        client = QdrantClient(
            url=os.environ["QDRANT_URL"],
            api_key=os.getenv("QDRANT_API_KEY") or None,
            timeout=30,
        )
        try:
            result = enroll_existing(SessionLocal, args.payer, client)
        finally:
            client.close()
    else:
        result = reconcile_once(SessionLocal, args.payer, renew=not args.no_renew)
    print(result)


if __name__ == "__main__":
    main()
