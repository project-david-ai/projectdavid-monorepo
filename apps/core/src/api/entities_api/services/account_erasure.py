"""Administrative erasure coordinator. Never infer completion from a missing user."""

import logging
import os
import time

from fastapi import HTTPException
from redis import Redis
from sqlalchemy import delete, or_, select, update

from src.api.entities_api.cache.message_cache import MessageCache
from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.models.models import (
    ApiKey,
    Assistant,
    AuditLog,
    Base,
    Message,
    Run,
    Scratchpad,
    Thread,
    User,
)

from . import coding_revocations, deletion_journal, mcp_sign_in
from .agent_memory import erase_notes
from .coding_credentials import forget_owner_later
from .coding_frames import owner_pattern as frames_pattern
from .coding_git import close_owner_later, delete_owner_facts
from .coding_steering import owner_pattern as steering_pattern
from .erasure_content import erase_shared_content, holdings
from .erasure_state import (
    COMPLETE,
    PENDING,
    erasure_state,
    erasures,
    lock_user,
    subject_hash,
)
from .inference_usage_service import require_inference_drain
from .ingestion.activity import require_ingestion_drain
from .ingestion.erasure_inventory import (
    assert_erasure_accounted,
    prepare_erasure_accounting,
)
from .ingestion.inventory import InventoryConflict
from .request_activity import request_activity
from .sandbox_drain import require_sandbox_drain
from .training_erasure import erase_training, require_training_drain, stop_training

TERMINAL = {"completed", "failed", "cancelled", "expired"}

log = logging.getLogger(__name__)


def _blocked():
    raise HTTPException(
        status_code=409,
        detail="Account deletion is pending resource reconciliation.",
    )


def _check_credential_boundary(db, tables, user_id: str) -> None:
    credentials = tables["credentials"]
    registrations = tables["mcp_server_registrations"]
    owned_credentials = select(credentials.c.id).where(
        credentials.c.owner_id == user_id
    )
    # A registration owned by another tenant must never be removed to
    # satisfy the credential foreign key. Keep the account pending instead.
    if db.execute(
        select(registrations.c.id)
        .where(
            registrations.c.credential_id.in_(owned_credentials),
            or_(
                registrations.c.owner_id != user_id,
                registrations.c.owner_id.is_(None),
            ),
        )
        .limit(1)
        .with_for_update()
    ).first():
        _blocked()


def _erase_owned_credentials(db, tables, user_id: str) -> None:
    # MySQL does not guarantee a safe ordering between sibling cascades.
    # Registration tool attachments cascade from the registration itself.
    registrations = tables["mcp_server_registrations"]
    credentials = tables["credentials"]
    db.execute(delete(registrations).where(registrations.c.owner_id == user_id))
    db.execute(delete(credentials).where(credentials.c.owner_id == user_id))


def cancel_coding_runs(user_id: str) -> list[str]:
    """Cancel the account's coding Runs that have not ended; returns their ids (spec 016, tasks
    T086, INV-COD-34).

    A coding Run keeps running when its stream closes and may work for hours, and erasure waits
    for every Run of the account to end: the quarantine asks the Runs that declare the coding tool
    to stop. The quarantine has committed and goes on whatever comes of it: a Run that is left is
    for the next attempt.
    """
    from . import coding_tool

    return cancel_runs(
        user_id, lambda run: coding_tool.run_declaration(run) is not None
    )


def cancel_runs(user_id: str, wanted=lambda run: True) -> list[str]:
    """Cancel the account's Runs that have not ended and that ``wanted`` names; returns their ids.

    Through the Run service, as the owner's own cancel does. That ends each Run's ledger attempt
    in the transaction of its cancel and closes its sessions once it commits (PI-16). Nothing is
    deleted here, and a status is no proof that a worker stopped: erasure still waits for the
    Runs' attempts to record their end and for the sandbox's drain. A Run that has ended
    meanwhile, or that cannot be cancelled now, is left as it is, and so are all of them when
    they cannot be listed.
    """
    from .runs_service import TERMINAL_RUN_STATUSES, RunService

    try:
        with SessionLocal() as db:
            runs = db.scalars(
                select(Run).where(
                    Run.user_id == user_id, Run.status.notin_(TERMINAL_RUN_STATUSES)
                )
            )
            unfinished = [run.id for run in runs if wanted(run)]
    except Exception:
        log.warning("The unfinished Runs of an account could not be listed.")
        return []
    service = RunService()
    cancelled = []
    for run_id in unfinished:
        try:
            service.cancel_run(run_id, user_id=user_id)
        except HTTPException:
            continue  # ended meanwhile
        except Exception:
            log.warning("An unfinished Run of an account was not cancelled.")
            continue
        cancelled.append(run_id)
    return cancelled


def begin_erasure(user_id: str, *, _notify_later: bool = True) -> str:
    """
    Durably quarantine an account and revoke every API credential.

    No physical or relational resources are deleted here.

    Lock ordering is shared with credential issuance:
        1. User row.
        2. Erasure receipt.
        3. API credentials.
    """
    receipt_id = subject_hash(user_id)

    with SessionLocal() as db:
        # The receipt that is looked for and then written must not lock the gap between the
        # receipts of others: two accounts can be erased at the same moment.
        read_committed(db)
        user = lock_user(db, user_id)
        state = erasure_state(
            db,
            user_id,
            for_update=True,
        )

        if user is None:
            if state == COMPLETE:
                return COMPLETE

            raise HTTPException(
                status_code=404,
                detail="Erasure completion cannot be confirmed.",
            )

        if state not in (None, PENDING):
            _blocked()

        if state is None:
            db.execute(
                erasures.insert().values(
                    subject_hash=receipt_id,
                    state=PENDING,
                    created_at=int(time.time()),
                )
            )

        # Revoke ordinary and protected service credentials alike.
        db.execute(
            update(ApiKey).where(ApiKey.user_id == user_id).values(is_active=False)
        )

        # Logical vector erasure follows the quarantine boundary, not the
        # eventual remote cleanup or worker-drain acknowledgement.
        prepare_erasure_accounting(db, user_id, newly_quarantined=state is None)
        # Durably record egress and Git revocation so restarts or proxy outages retry.
        coding_revocations.enqueue_owner_if_absent(
            db, kind=coding_revocations.KIND_EGRESS_OWNER, owner_id=user_id
        )
        coding_revocations.enqueue_owner_if_absent(
            db, kind=coding_revocations.KIND_GIT_OWNER, owner_id=user_id
        )
        db.commit()

    # Noted outside the database twice, now and once it is complete, so that a backup made before
    # either does not bring the account back for good (INV-ARC-14).
    if state is None:
        deletion_journal.note_erasure(user_id)

    # The git sockets of the owner's coding sessions close now, which revokes their tokens
    # (spec 016 phase 2c), and the egress proxy drops the owner's network credentials from
    # the sessions that hold them (T047); nothing waits for either.
    if _notify_later:
        close_owner_later(user_id)
        forget_owner_later(user_id)
    # Their sign-ins to MCP servers end at the services that gave them (INV-TOL-23).
    mcp_sign_in.end_later(user_id)
    # Their training jobs and the deployments of their fine-tuned models stop (INV-TRN-07).
    stop_training(user_id)
    # The owner's coding Runs stop now rather than when they would have ended (T086).
    cancel_coding_runs(user_id)
    return PENDING


def erase_user(storage, user_id: str) -> None:
    """
    Attempt account erasure after durable quarantine.

    Failed reconciliation preserves the pending receipt and database
    locators so that the operation can be retried.

    The quarantine boundary does not independently establish that
    previously admitted requests or detached workers have stopped.
    Nothing is deleted while the account has an inference attempt that has
    not recorded its end (PI-18): such a call may still be running after its
    request ended, and its attempt is the evidence its accounting needs.
    """
    receipt_id = subject_hash(user_id)

    if begin_erasure(user_id, _notify_later=False) == COMPLETE:
        return

    # Drain durable egress/git revocations once synchronously here instead of spawning
    # duplicate background threads from begin_erasure(); erase_user still blocks below
    # before deleting any physical or relational state if confirmation failed.
    revocations_drained = coding_revocations.drain_owner(SessionLocal, user_id)

    # Registration precedes the fresh authentication receipt read.
    # Once quarantine commits, an already-admitted HTTP request is
    # still counted; a newly registered request cannot pass admission.
    # A managed provider call stays counted until it has recorded its end
    # and its request to settle has returned, also after its request ended
    # (PI-18).
    # This is a necessary local check, not proof of detached-worker drain.
    if request_activity.active_count(user_id):
        raise HTTPException(
            status_code=409,
            detail="Account deletion is pending active request reconciliation.",
        )

    with SessionLocal() as db:
        # Canonical lock order: user row, then erasure receipt.
        user = lock_user(db, user_id)
        state = erasure_state(
            db,
            user_id,
            for_update=True,
        )

        if user is None and state == COMPLETE:
            return

        if user is None or state != PENDING:
            _blocked()

        try:
            assert_erasure_accounted(db, user_id)
        except InventoryConflict:
            _blocked()

        # The quarantine and canonical lock prevent new activity admission.
        # Do not touch physical resources while a detached worker may retain data.
        require_ingestion_drain(db, user_id)
        # Durable, so it also holds for calls running in another process.
        require_inference_drain(db, user_id)

        tables = Base.metadata.tables

        # -------------------------------------------------------------
        # Execution reconciliation
        # -------------------------------------------------------------

        runs = list(db.scalars(select(Run).where(Run.user_id == user_id)))

        run_ids = [run.id for run in runs]

        if any(
            str(getattr(run.status, "value", run.status)) not in TERMINAL
            for run in runs
        ):
            # Status-only cancellation is not proof that workers stopped.
            _blocked()

        # These resource classes have external runtimes or artifacts
        # without a verified account-erasure acknowledgement.
        # Preserve their locators for reconciliation.
        for name in ("sandboxes",):
            table = tables[name]

            if db.execute(
                select(table.c.id).where(table.c.user_id == user_id).limit(1)
            ).first():
                _blocked()
        require_training_drain(db, user_id)

        # -------------------------------------------------------------
        # Execution ledger and retention holds
        # -------------------------------------------------------------

        epochs = tables["run_execution_epochs"]
        actors = tables["execution_actors"]
        events = tables["execution_events"]
        delegations = tables["run_delegations"]
        holds = tables["evidence_retention_holds"]

        epoch_rows = (
            db.execute(
                select(epochs).where(
                    or_(
                        epochs.c.owner_user_id == user_id,
                        epochs.c.run_id.in_(run_ids),
                        epochs.c.root_run_id.in_(run_ids),
                    )
                )
            )
            .mappings()
            .all()
        )

        if any(
            row["owner_user_id"] != user_id or row["state"] not in TERMINAL
            for row in epoch_rows
        ):
            _blocked()

        epoch_ids = [row["id"] for row in epoch_rows]

        # Every associated execution actor must be retired.
        if db.execute(
            select(actors.c.id)
            .where(
                actors.c.epoch_id.in_(epoch_ids),
                actors.c.state != "retired",
            )
            .limit(1)
        ).first():
            _blocked()

        # Never bypass an investigation hold, including one
        # awaiting review.
        if db.execute(
            select(holds.c.id)
            .where(
                holds.c.root_run_id.in_(run_ids),
                holds.c.released_at.is_(None),
            )
            .limit(1)
        ).first():
            _blocked()

        links = (
            db.execute(
                select(delegations).where(
                    or_(
                        delegations.c.parent_epoch_id.in_(epoch_ids),
                        delegations.c.child_epoch_id.in_(epoch_ids),
                    )
                )
            )
            .mappings()
            .all()
        )

        # Do not delete a delegation spanning an execution
        # outside this account's erasure boundary.
        if any(
            row["parent_epoch_id"] not in epoch_ids
            or row["child_epoch_id"] not in epoch_ids
            for row in links
        ):
            _blocked()

        # -------------------------------------------------------------
        # Resource ownership and sharing
        # -------------------------------------------------------------

        # What the account owns goes, except a thread that holds something of another
        # account, which is kept for it without what only this account wrote. No other
        # account's record holds the erasure open (INV-IAM-13).
        held = holdings(db, user_id)

        # -------------------------------------------------------------
        # Snapshot resource locators
        # -------------------------------------------------------------

        affected_threads = set(held.threads)

        affected_threads.update(
            db.scalars(
                select(Message.thread_id).where(
                    or_(
                        Message.sender_id == user_id,
                        Message.run_id.in_(run_ids),
                    )
                )
            )
        )

        scratchpads = list(
            db.scalars(select(Scratchpad).where(Scratchpad.owner_id == user_id))
        )

        # -------------------------------------------------------------
        # Physical storage reconciliation
        # -------------------------------------------------------------

        # Physical cleanup must precede removal of durable locators.
        # Exceptions leave the pending receipt and relational data intact.
        _check_credential_boundary(db, tables, user_id)
        require_sandbox_drain(user_id)
        if not revocations_drained:
            _blocked()
        erase_training(db, user_id)
        storage._erase_physical_files(db, user_id)
        storage._erase_vector_store_collections(db, user_id)

        # -------------------------------------------------------------
        # Redis cache reconciliation
        # -------------------------------------------------------------

        cache = Redis.from_url(
            os.getenv(
                "REDIS_URL",
                "redis://localhost:6379/0",
            ),
            socket_timeout=10,
            socket_connect_timeout=5,
        )

        try:
            # A Run that loads one of these histories while the erasure runs must not keep
            # it: each is fenced before the copies go and before the rows do (INV-CNV-10).
            history = MessageCache(redis=cache)
            for identifier in affected_threads:
                history.forget_deleted_sync(identifier)

            keys = [f"assistant:{identifier}:config" for identifier in held.assistants]

            keys += [f"thread:{identifier}:history" for identifier in affected_threads]

            keys += [f"scratchpad:{identifier}:notebook" for identifier in held.threads]

            keys += [
                f"scratchpad:{user_id}:{scratchpad.id}:{suffix}"
                for scratchpad in scratchpads
                for suffix in ("content", "entries")
            ]

            # Escape Redis glob metacharacters even though generated
            # user identifiers normally contain none.
            escaped = "".join(
                "\\" + character if character in "*?[]\\" else character
                for character in user_id
            )

            keys += list(
                cache.scan_iter(
                    match=f"net_eng:usr:{escaped}:inv:*",
                    count=100,
                )
            )

            # The messages that wait for the owner's coding Runs hold the owner's own text
            # (spec 016 T079, PI-20).
            keys += list(cache.scan_iter(match=steering_pattern(user_id), count=100))
            # The frames of the owner's coding Runs that keep running when their stream closes
            # (spec 016 T080, PI-21).
            keys += list(cache.scan_iter(match=frames_pattern(user_id), count=100))

            for offset in range(0, len(keys), 100):
                cache.delete(*keys[offset : offset + 100])

        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Cache erasure is incomplete; retry required.",
            ) from None

        finally:
            cache.close()

        # -------------------------------------------------------------
        # Relational erasure
        # -------------------------------------------------------------

        db.execute(
            delete(events).where(
                or_(
                    events.c.epoch_id.in_(epoch_ids),
                    events.c.origin_run_id.in_(run_ids),
                )
            )
        )

        db.execute(
            delete(delegations).where(delegations.c.parent_epoch_id.in_(epoch_ids))
        )

        db.execute(delete(actors).where(actors.c.epoch_id.in_(epoch_ids)))

        db.execute(delete(epochs).where(epochs.c.id.in_(epoch_ids)))

        db.execute(delete(holds).where(holds.c.root_run_id.in_(run_ids)))

        erase_shared_content(db, user_id, held, run_ids)

        db.execute(
            delete(Message).where(
                or_(
                    Message.thread_id.in_(held.exclusive_threads),
                    Message.sender_id == user_id,
                    Message.run_id.in_(run_ids),
                )
            )
        )

        db.execute(delete(Scratchpad).where(Scratchpad.owner_id == user_id))

        # What the owner's agents remember about its end users and itself (spec 020).
        erase_notes(db, user_id)

        # The records of what the proxies were told to forget, all confirmed by now.
        coding_revocations.erase_owner(db, user_id)

        # The owner's git link and workspace bindings (spec 016 phase 2c), before the
        # threads they point at.
        delete_owner_facts(db, user_id)

        db.execute(delete(Thread).where(Thread.id.in_(held.exclusive_threads)))

        db.execute(delete(Assistant).where(Assistant.id.in_(held.assistants)))

        # -------------------------------------------------------------
        # Audit data minimisation
        # -------------------------------------------------------------

        # Preserve action/type/time evidence while removing direct
        # identifiers and arbitrary historical payloads.
        # This is minimisation, not guaranteed anonymity.
        audit_ids = [
            user_id,
            *held.threads,
            *held.assistants,
            *run_ids,
        ]

        db.execute(
            update(AuditLog)
            .where(
                or_(
                    AuditLog.user_id == user_id,
                    AuditLog.entity_id.in_(audit_ids),
                )
            )
            .values(
                user_id=None,
                entity_id="erased",
                ip_address=None,
                details=None,
            )
        )

        # -------------------------------------------------------------
        # Account deletion and durable completion receipt
        # -------------------------------------------------------------

        _erase_owned_credentials(db, tables, user_id)

        # SQL DELETE deliberately avoids ORM relationship nullification.
        db.execute(delete(User).where(User.id == user_id))

        # The receipt and relational deletion commit atomically.
        db.execute(
            update(erasures)
            .where(erasures.c.subject_hash == receipt_id)
            .values(
                state=COMPLETE,
                completed_at=int(time.time()),
            )
        )

        db.commit()

    deletion_journal.note_erasure(user_id)
