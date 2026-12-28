"""
worker.py

Sovereign Forge — Training Worker

Responsibilities:
  - Listen to the Redis training job queue
  - Dispatch training jobs as direct subprocesses (GPU claimed for duration)
  - Parse PROGRESS: lines from unsloth_train.py and write live metrics
    to job.metrics so users get feedback during training
  - Honour cancellation signals (DB status + Redis fast-path) and cleanly
    unwind subprocess + discard partial adapter artifacts

Ray is NOT used here. inference_worker owns the Ray cluster (HEAD node)
and manages all inference GPU reservations via Ray Serve.

Cancellation model:
    API flips DB status to CANCELLING and sets Redis key `cancel:job:{id}`.
    Worker polls the Redis key between stdout reads. On cancel:
        1. SIGTERM the subprocess (process group — kills children too)
        2. Wait up to SIGTERM_GRACE_SECONDS for clean exit
        3. SIGKILL if still alive
        4. Delete partial adapter output directory
        5. Flip DB status CANCELLING → CANCELLED

Config model:
    The training service resolves profile + user overrides into a complete
    config dict at job-create time and persists it on TrainingJob.config.
    This worker writes that dict verbatim to a per-job JSON file under
    /tmp/training/<job_id>_config.json and passes the path to the trainer
    via --config-path. No late resolution — the DB row IS the execution plan.
"""

import json
import os
import queue
import shutil
import signal
import socket
import threading
import time

import redis
from projectdavid_common import UtilsInterface

logging_utility = UtilsInterface.LoggingUtility()

# ─── CONFIGURATION ──────────────────────────────────────────────────────────
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
QUEUE_NAME = "training_jobs"
LOCAL_SCRATCH = "/tmp/training"  # nosec B108
SHARED_PATH = os.getenv("SHARED_PATH", "/mnt/training_data")
HF_CACHE_PATH = os.getenv("HF_CACHE_PATH", "/root/.cache/huggingface")
NODE_ID = os.getenv("NODE_ID", f"node_{socket.gethostname()}")

# Cancellation signaling — must match src/api/training/services/training_service.py
CANCEL_KEY_PREFIX = "cancel:job:"
SIGTERM_GRACE_SECONDS = 30  # Wait up to this long for graceful subprocess exit
DB_CANCEL_POLL_INTERVAL = 10  # How often to fall back to DB status check (seconds)

os.makedirs(LOCAL_SCRATCH, exist_ok=True)

# ─── INFRASTRUCTURE HELPERS ─────────────────────────────────────────────────


def get_redis():
    return redis.from_url(REDIS_URL, decode_responses=True)


def _cancel_key(job_id: str) -> str:
    return f"{CANCEL_KEY_PREFIX}{job_id}"


def _write_training_config(job_id: str, resolved_config: dict) -> str:
    """
    Persist the fully-resolved training config to a per-job JSON file.

    The file is the execution plan for unsloth_train.py — audit artefact
    and sole input to the trainer's hyperparameter resolution. Written
    sorted + indented so it's grep-friendly in container logs and shared
    storage dumps.

    Returns the absolute path, which gets passed to the subprocess as
    --config-path.
    """
    os.makedirs(LOCAL_SCRATCH, exist_ok=True)
    config_path = os.path.join(LOCAL_SCRATCH, f"{job_id}_config.json")
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(resolved_config or {}, f, indent=2, sort_keys=True)
    return config_path


# ─── TRAINING JOB ───────────────────────────────────────────────────────────
def process_job(job_id: str, user_id: str):
    """
    Core training job logic — runs as a direct subprocess.

    Progress feedback:
        unsloth_train.py emits PROGRESS:{...} lines on every logging step.
        The read loop parses these and pushes metrics dicts to a queue.
        A background writer thread drains the queue and commits to the DB.

    Cancellation:
        Between every stdout line read, the worker checks Redis for a cancel
        signal. A periodic DB status check (every DB_CANCEL_POLL_INTERVAL
        seconds) provides a backstop if Redis is unavailable.
    """
    import os as _os
    import subprocess as _subprocess  # nosec B404
    import time as _time

    from projectdavid_common.schemas.enums import StatusEnum as _StatusEnum
    from projectdavid_common.utilities.identifier_service import (
        IdentifierService as _IdentifierService,
    )
    from sqlalchemy import func as _func
    from sqlalchemy.orm import Session

    from src.api.training.db.database import SessionLocal as _SessionLocal
    from src.api.training.models.models import Dataset as _Dataset
    from src.api.training.models.models import FineTunedModel as _FineTunedModel
    from src.api.training.models.models import TrainingJob as _TrainingJob
    from src.api.training.services.dataset_service import (
        dataset_storage as _dataset_storage,
    )
    from src.api.training.services.file_service import SambaClient as _SambaClient
    from src.api.training.services.job_state import move as _move
    from src.api.training.services.key_policy import (
        owner_is_being_erased as _owner_is_being_erased,
    )
    from src.api.training.services.liveness import Heartbeat as _Heartbeat
    from src.api.training.services.safe_errors import JOB_FAILED as _JOB_FAILED
    from src.api.training.services.safe_errors import SafeError as _SafeError

    _NODE_ID = _os.getenv("NODE_ID", f"node_{__import__('socket').gethostname()}")
    _LOCAL_SCRATCH = LOCAL_SCRATCH
    _SHARED_PATH = _os.getenv("SHARED_PATH", "/mnt/training_data")
    _r = get_redis()

    def _get_samba_client():
        return _SambaClient(
            server=_os.getenv("SMBCLIENT_SERVER", "samba"),
            share=_os.getenv("SMBCLIENT_SHARE", "cosmic_share"),
            username=_os.getenv("SMBCLIENT_USERNAME", "samba_user"),
            password=_os.getenv("SMBCLIENT_PASSWORD"),
        )

    def _is_cancel_requested(job_id: str) -> bool:
        try:
            return _r.get(_cancel_key(job_id)) is not None
        except Exception as e:
            logging_utility.warning(
                f"[{job_id}] Redis cancel check failed (will fall back to DB): {e}"
            )
            return False

    def _db_confirms_cancel(job_id: str) -> bool:
        """True once the job is no longer this worker's: cancelled, ended or gone."""
        _db = _SessionLocal()
        try:
            _job = _db.query(_TrainingJob).filter(_TrainingJob.id == job_id).first()
            return not _job or _job.status != _StatusEnum.in_progress
        except Exception as e:
            logging_utility.warning(f"[{job_id}] DB cancel check failed: {e}")
            return False
        finally:
            _db.close()

    def _terminate_subprocess(process, job_id: str) -> None:
        if process.poll() is not None:
            return

        try:
            pgid = _os.getpgid(process.pid)
            _os.killpg(pgid, signal.SIGTERM)
            logging_utility.info(
                f"[{job_id}] SIGTERM sent to process group {pgid}, "
                f"waiting up to {SIGTERM_GRACE_SECONDS}s for graceful exit"
            )
        except ProcessLookupError:
            logging_utility.info(f"[{job_id}] Process already exited before SIGTERM")
            return
        except Exception as e:
            logging_utility.warning(f"[{job_id}] SIGTERM send failed: {e}")

        try:
            process.wait(timeout=SIGTERM_GRACE_SECONDS)
            logging_utility.info(f"[{job_id}] Subprocess exited cleanly after SIGTERM")
        except _subprocess.TimeoutExpired:
            logging_utility.warning(
                f"[{job_id}] SIGTERM grace period expired — escalating to SIGKILL"
            )
            try:
                pgid = _os.getpgid(process.pid)
                _os.killpg(pgid, signal.SIGKILL)
                process.wait(timeout=5)
                logging_utility.info(f"[{job_id}] Subprocess SIGKILLed")
            except Exception as e:
                logging_utility.error(
                    f"[{job_id}] SIGKILL failed — subprocess may be orphaned: {e}"
                )

    def _cleanup_partial_artifact(output_path: str, job_id: str) -> bool:
        """Remove what a job that did not complete wrote; True when nothing of it is left."""
        if not output_path or not _os.path.exists(output_path):
            return True
        try:
            shutil.rmtree(output_path)
            logging_utility.info(
                f"[{job_id}] Deleted partial adapter output: {output_path}"
            )
            return True
        except Exception as e:
            logging_utility.warning(
                f"[{job_id}] Could not delete partial adapter {output_path}: {e}"
            )
            return False

    def _finalize_cancelled(job_id: str, cleaned: bool = True) -> None:
        _db = _SessionLocal()
        try:
            now = int(_time.time())
            values = {
                "cancelled_at": _func.coalesce(_TrainingJob.cancelled_at, now),
            }
            if cleaned:
                values["output_path"] = None
            # Only a cancel that was asked for is finished here; a job that has ended stays.
            if _move(
                _db,
                _TrainingJob,
                job_id,
                (_StatusEnum.cancelling,),
                _StatusEnum.cancelled,
                **values,
            ):
                _db.commit()
                logging_utility.info(f"[{job_id}] Job finalized as CANCELLED")
        except Exception as e:
            logging_utility.error(
                f"[{job_id}] Failed to finalize cancelled status: {e}"
            )
        finally:
            _db.close()

        try:
            _r.delete(_cancel_key(job_id))
        except Exception:
            pass

    db: Session = _SessionLocal()
    local_data_path = None
    full_output_path = None
    config_path = None
    # The trainer's checkpoints and dataset cache: copies of the owner's data, removed after.
    scratch_path = _os.path.join(_LOCAL_SCRATCH, f"{job_id}_scratch")
    claimed = False
    heartbeat = None

    try:
        job = db.query(_TrainingJob).filter(_TrainingJob.id == job_id).first()
        if not job:
            logging_utility.warning(f"[{job_id}] Skipping — the job does not exist")
            return
        # The owner is the job row's, never the queue message's.
        owner_id = job.user_id

        if _owner_is_being_erased(db, owner_id):
            _move(
                db,
                _TrainingJob,
                job_id,
                (_StatusEnum.queued,),
                _StatusEnum.cancelled,
                cancelled_at=int(_time.time()),
            )
            db.commit()
            return

        model_uuid = _IdentifierService.generate_prefixed_id("ftm")
        model_rel_path = f"models/{model_uuid}"

        # The claim: only a queued job is started. A job cancelled before its start, and a
        # message that is delivered again, find another status and do nothing (INV-TRN-02).
        if not _move(
            db,
            _TrainingJob,
            job_id,
            (_StatusEnum.queued,),
            _StatusEnum.in_progress,
            started_at=int(_time.time()),
            output_path=model_rel_path,
        ):
            db.rollback()
            logging_utility.info(f"[{job_id}] Skipping — the job is not queued")
            _r.delete(_cancel_key(job_id))
            return
        db.commit()
        claimed = True
        logging_utility.info(f"🚀 Node {_NODE_ID} claiming Training Job: {job_id}")
        # The sweeper gives up a claimed job that stops beating (INV-TRN-06).
        heartbeat = _Heartbeat(
            _SessionLocal,
            _TrainingJob,
            job_id,
            (_StatusEnum.in_progress, _StatusEnum.cancelling),
        ).start()

        dataset = (
            db.query(_Dataset)
            .filter(_Dataset.id == job.dataset_id, _Dataset.user_id == owner_id)
            .first()
        )

        from projectdavid_services.storage import (
            get_storage_backend as _get_storage_backend,
        )

        storage = dataset and _dataset_storage(db, dataset.file_id, owner_id)
        if not storage or not storage.storage_path:
            raise _SafeError("The file of this job's dataset is not available.")
        local_data_path = _os.path.join(_LOCAL_SCRATCH, f"{job_id}.jsonl")
        storage_backend = _get_storage_backend(
            storage.storage_system,
            samba_client_factory=_get_samba_client,
        )
        try:
            storage_backend.download_to_path(storage.storage_path, local_data_path)
        finally:
            storage_backend.close()

        full_output_path = _os.path.join(_SHARED_PATH, model_rel_path)
        _os.makedirs(full_output_path, exist_ok=True)

        # ─── WRITE RESOLVED CONFIG FOR TRAINER ───────────────────────────────
        # TrainingJob.config was fully resolved at job-create time by the
        # service layer (BASE_DEFAULTS → profile preset → user overrides →
        # lora_alpha convention). We write it verbatim; the trainer applies
        # it without further resolution.
        resolved_config = dict(job.config or {})
        config_path = _write_training_config(job_id, resolved_config)
        logging_utility.info(
            f"[{job_id}] Resolved training config written to {config_path} "
            f"(profile={resolved_config.get('_profile')}, "
            f"max_steps={resolved_config.get('max_steps')}, "
            f"lr={resolved_config.get('learning_rate')}, "
            f"lora_r={resolved_config.get('lora_r')})"
        )

        cmd = [
            "python",
            "-u",
            "src/api/training/unsloth_train.py",
            "--model",
            job.base_model,
            "--data",
            local_data_path,
            "--out",
            full_output_path,
            "--config-path",
            config_path,
            "--scratch",
            scratch_path,
        ]

        process = _subprocess.Popen(  # nosec B603
            cmd,
            stdout=_subprocess.PIPE,
            stderr=_subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )

        # ─── STDOUT LOOP WITH PROGRESS PARSING (THREADED DB WRITES) ──────────
        metrics_queue: queue.Queue = queue.Queue()
        writer_stop = threading.Event()
        write_counter = {"attempted": 0, "succeeded": 0, "failed": 0}

        def _metrics_writer():
            while not writer_stop.is_set() or not metrics_queue.empty():
                try:
                    m = metrics_queue.get(timeout=0.5)
                except queue.Empty:
                    continue

                write_counter["attempted"] += 1
                t_start = _time.time()
                _db = _SessionLocal()
                try:
                    _job = (
                        _db.query(_TrainingJob)
                        .filter(_TrainingJob.id == job_id)
                        .first()
                    )
                    if _job:
                        _job.metrics = m
                        _job.updated_at = int(_time.time())
                        _db.commit()
                        write_counter["succeeded"] += 1
                        logging_utility.info(
                            f"[{job_id}] DB_WRITE_OK step={m.get('step')} "
                            f"elapsed={(_time.time() - t_start) * 1000:.1f}ms "
                            f"attempted={write_counter['attempted']} "
                            f"succeeded={write_counter['succeeded']}"
                        )
                    else:
                        write_counter["failed"] += 1
                        logging_utility.warning(
                            f"[{job_id}] DB_WRITE_MISS — TrainingJob not found"
                        )
                except Exception as write_err:
                    write_counter["failed"] += 1
                    logging_utility.warning(
                        f"[{job_id}] DB_WRITE_FAIL step={m.get('step')} "
                        f"err={write_err}"
                    )
                finally:
                    _db.close()
                    metrics_queue.task_done()

        writer_thread = threading.Thread(
            target=_metrics_writer, daemon=True, name=f"metrics_writer_{job_id}"
        )
        writer_thread.start()
        logging_utility.info(f"[{job_id}] Metrics writer thread started")

        cancel_detected = False
        last_db_cancel_check = _time.time()

        try:
            for line in process.stdout:
                line = line.strip()
                logging_utility.info(f"[{job_id}] {line}")

                if line.startswith("PROGRESS:"):
                    try:
                        metrics = json.loads(line[9:])
                        metrics_queue.put(metrics)
                        logging_utility.info(
                            f"[{job_id}] QUEUED step={metrics.get('step')} "
                            f"qsize={metrics_queue.qsize()}"
                        )
                    except Exception as parse_err:
                        logging_utility.warning(
                            f"[{job_id}] Failed to parse PROGRESS line: {parse_err}"
                        )

                # Cancel check — fast path (Redis) + periodic slow path (DB)
                if _is_cancel_requested(job_id):
                    cancel_detected = True
                    logging_utility.info(f"[{job_id}] Cancel signal detected via Redis")
                    break

                now = _time.time()
                if now - last_db_cancel_check >= DB_CANCEL_POLL_INTERVAL:
                    last_db_cancel_check = now
                    if _db_confirms_cancel(job_id):
                        cancel_detected = True
                        logging_utility.info(
                            f"[{job_id}] Cancel signal detected via DB backstop"
                        )
                        break

        finally:
            logging_utility.info(
                f"[{job_id}] Stopping metrics writer — "
                f"attempted={write_counter['attempted']} "
                f"succeeded={write_counter['succeeded']} "
                f"failed={write_counter['failed']} "
                f"qsize={metrics_queue.qsize()}"
            )
            writer_stop.set()
            writer_thread.join(timeout=10)
            logging_utility.info(
                f"[{job_id}] Metrics writer stopped — "
                f"final attempted={write_counter['attempted']} "
                f"succeeded={write_counter['succeeded']} "
                f"failed={write_counter['failed']}"
            )

        # Cancel path
        if cancel_detected:
            logging_utility.info(f"[{job_id}] Cancelling subprocess")
            _terminate_subprocess(process, job_id)
            _finalize_cancelled(
                job_id, _cleanup_partial_artifact(full_output_path, job_id)
            )
            return

        # Normal completion path
        process.wait()

        # Late-cancel race check
        if _db_confirms_cancel(job_id):
            logging_utility.info(
                f"[{job_id}] Late cancel detected post-subprocess — "
                f"discarding artifact"
            )
            _finalize_cancelled(
                job_id, _cleanup_partial_artifact(full_output_path, job_id)
            )
            return

        if process.returncode != 0:
            raise _subprocess.CalledProcessError(process.returncode, cmd)

        # The job completes only from in_progress, and its model is recorded by the same
        # transaction; a cancel that came in between, or the owner's erasure, discards it.
        now = int(_time.time())
        db.rollback()
        erased = _owner_is_being_erased(db, owner_id)
        if erased or not _move(
            db,
            _TrainingJob,
            job_id,
            (_StatusEnum.in_progress,),
            _StatusEnum.completed,
            completed_at=now,
        ):
            if erased:
                _move(
                    db,
                    _TrainingJob,
                    job_id,
                    (_StatusEnum.in_progress,),
                    _StatusEnum.cancelling,
                )
                db.commit()
            db.rollback()
            _finalize_cancelled(
                job_id, _cleanup_partial_artifact(full_output_path, job_id)
            )
            return

        db.add(
            _FineTunedModel(
                id=model_uuid,
                user_id=owner_id,
                training_job_id=job_id,
                name=f"FT: {job.base_model}",
                base_model=job.base_model,
                storage_path=model_rel_path,
                status=_StatusEnum.active,
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()
        logging_utility.info(f"✨ Job {job_id} finalized successfully.")

    except Exception as e:
        logging_utility.error("❌ Training Failure (%s): %s", job_id, e, exc_info=True)
        db.rollback()
        cleaned = _cleanup_partial_artifact(full_output_path, job_id)
        if claimed:
            failed = _move(
                db,
                _TrainingJob,
                job_id,
                (_StatusEnum.in_progress,),
                _StatusEnum.failed,
                last_error=_JOB_FAILED,
                failed_at=int(_time.time()),
                **({"output_path": None} if cleaned else {}),
            )
            db.commit()
            if not failed:
                _finalize_cancelled(job_id, cleaned)
    finally:
        if heartbeat:
            heartbeat.stop()
        if local_data_path and _os.path.exists(local_data_path):
            _os.remove(local_data_path)
        shutil.rmtree(scratch_path, ignore_errors=True)
        # Config file retained for post-mortem inspection — it's a tiny JSON
        # per job and a valuable audit artefact. LOCAL_SCRATCH is ephemeral
        # container storage, so it naturally clears on container restart.
        if config_path:
            logging_utility.info(
                f"[{job_id}] Training config retained at {config_path}"
            )
        db.close()


# ─── MAIN ───────────────────────────────────────────────────────────────────


def remove_left_copies() -> None:
    """Remove the copies of datasets that a worker which stopped mid-job left in its scratch
    space. One worker runs in a container, so none of them is in use when it starts."""
    for name in os.listdir(LOCAL_SCRATCH):
        path = os.path.join(LOCAL_SCRATCH, name)
        if name.endswith("_scratch"):
            shutil.rmtree(path, ignore_errors=True)
        elif name.endswith(".jsonl"):
            os.remove(path)


def main():
    remove_left_copies()
    r = get_redis()
    logging_utility.info(
        f"👷 Training Worker {NODE_ID} listening for jobs on queue: {QUEUE_NAME}"
    )

    while True:
        try:
            result = r.brpop(QUEUE_NAME, timeout=30)
            if result:
                _, data = result
                payload = json.loads(data)

                if payload.get("target_node") and payload.get("target_node") != NODE_ID:
                    r.rpush(QUEUE_NAME, data)
                    time.sleep(1)
                    continue

                job_id = payload["job_id"]
                user_id = payload["user_id"]
                logging_utility.info(
                    f"📬 Processing training job {job_id} on node {NODE_ID}"
                )
                process_job(job_id, user_id)

        except Exception as e:
            logging_utility.error(f"Critical Loop Error: {e}")
            time.sleep(5)


if __name__ == "__main__":
    main()
