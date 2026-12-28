"""Operator-only vector reconciliation; dry run by default."""

import argparse
import json
import os
from dataclasses import asdict

from qdrant_client import QdrantClient

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.services.ingestion.physical_reconciliation import (
    reconcile_page,
    unowned_counts,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner-id")
    parser.add_argument("--store-id")
    parser.add_argument("--offset", type=json.loads)
    parser.add_argument("--limit", type=int, default=128)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--scan-unowned", action="store_true")
    args = parser.parse_args()
    if args.scan_unowned:
        if args.owner_id or args.store_id or args.apply or args.offset is not None:
            parser.error(
                "--scan-unowned is read-only and cannot be combined with a store"
            )
        try:
            with SessionLocal() as db:
                print(json.dumps(unowned_counts(db)))
        except Exception as exc:
            print(
                f"RECONCILIATION BLOCKED ({type(exc).__name__}); read-only scan failed."
            )
            raise SystemExit(1) from None
        return
    if not args.owner_id or not args.store_id:
        parser.error("--owner-id and --store-id are required")
    client = QdrantClient(
        url=os.environ["QDRANT_URL"],
        api_key=os.getenv("QDRANT_API_KEY") or None,
        timeout=30,
    )
    try:
        result = reconcile_page(
            client,
            SessionLocal,
            args.owner_id,
            args.store_id,
            offset=args.offset,
            limit=args.limit,
            apply=args.apply,
        )
        print(
            json.dumps(dict(asdict(result), mode="apply" if args.apply else "dry-run"))
        )
    except Exception as exc:
        # Do not leak point payload, source paths or storage topology.
        print(
            f"RECONCILIATION BLOCKED ({type(exc).__name__}); no accounting repair performed."
        )
        raise SystemExit(1) from None
    finally:
        client.close()


if __name__ == "__main__":
    main()
