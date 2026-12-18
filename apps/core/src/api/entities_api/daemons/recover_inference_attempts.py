"""Operator-only: list an account's unfinished inference attempts, or close one; dry run by default.

An attempt stays reserved or streaming when the process that ran its call stopped without
recording how the call ended (a killed process; a process that shuts down records it). Account
erasure waits for such an attempt (PI-18), and a billing service that holds credit for the call
may wait for it too. Closing one records it as incomplete with no token counts. Close one only once you have proved
that its call cannot still be running, for example because every process that could run it has
restarted since the attempt started: age alone is not proof (PI-04). If the call does end later,
its own end is refused and logged, and the closed record stays.

    python -m src.api.entities_api.daemons.recover_inference_attempts --owner-id USER
    python -m src.api.entities_api.daemons.recover_inference_attempts --owner-id USER \
        --attempt-id ATTEMPT [--confirmed-inactive]
"""

import argparse
import json

from projectdavid_orm import InferenceUsageAttempt
from sqlalchemy import select

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.services.inference_usage_service import (
    _TERMINAL,
    InferenceUsageService,
)

_SHOWN = (
    "attempt_id",
    "transport_status",
    "provider",
    "requested_model",
    "run_id",
    "created_at_us",
    "started_at_us",
    "finished_at_us",
)


def _shown(row) -> dict:
    return {field: getattr(row, field) for field in _SHOWN}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--owner-id", required=True)
    parser.add_argument("--attempt-id")
    parser.add_argument(
        "--confirmed-inactive",
        action="store_true",
        help="close the attempt: you have proved that its call cannot still be running",
    )
    args = parser.parse_args(argv)
    if args.confirmed_inactive and not args.attempt_id:
        parser.error(
            "--confirmed-inactive closes one attempt: name it with --attempt-id"
        )
    try:
        if not args.confirmed_inactive:
            with SessionLocal() as db:
                query = select(InferenceUsageAttempt).where(
                    InferenceUsageAttempt.owner_user_id == args.owner_id
                )
                if args.attempt_id:
                    query = query.where(
                        InferenceUsageAttempt.attempt_id == args.attempt_id
                    )
                else:
                    query = query.where(
                        InferenceUsageAttempt.transport_status.not_in(_TERMINAL)
                    )
                rows = db.execute(
                    query.order_by(InferenceUsageAttempt.created_at_us)
                ).scalars()
                for row in rows:
                    print(json.dumps(dict(_shown(row), mode="dry-run")))
            return
        with SessionLocal() as db, db.begin():
            closed = InferenceUsageService().recover_abandoned_attempt(
                db,
                owner_user_id=args.owner_id,
                attempt_id=args.attempt_id,
                confirmed_inactive=True,
            )
        print(
            json.dumps(
                {"attempt_id": args.attempt_id, "closed": closed, "mode": "apply"}
            )
        )
    except Exception as exc:
        # Fixed words only: no identifiers, SQL or connection details.
        print(f"RECOVERY BLOCKED ({type(exc).__name__}); nothing was changed.")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
