"""Training and serving context: datasets, training jobs, fine-tuned models and deployments."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from projectdavid_orm.enums import StatusEnum
from projectdavid_orm.projectdavid_orm.models import (
    Dataset,
    File,
    FileStorage,
    FineTunedModel,
    InferenceDeployment,
    TrainingJob,
)
from sqlalchemy.orm import sessionmaker
from src.api.training.services.dataset_service import DatasetService
from src.api.training.services.training_service import TrainingService

from invariant_support import answer, app_routes, http_status


class _Redis:
    """The stack's Redis as the training application uses it, in this process."""

    def __init__(self):
        self.values, self.lists = {}, {}

    def get(self, name):
        return self.values.get(name)

    def set(self, name, value, ex=None, nx=False):
        if nx and name in self.values:
            return None
        self.values[name] = value
        return True

    def delete(self, *names):
        return sum(self.values.pop(name, None) is not None for name in names)

    def lpush(self, name, *items):
        for item in items:
            self.lists.setdefault(name, []).insert(0, item)

    def lrange(self, name, start, stop):
        items = self.lists.get(name, [])
        return items[start:] if stop == -1 else items[start : stop + 1]

    def eval(self, script, numkeys, key, holder, *args):
        """The lease's two scripts: each acts only while the key holds the caller's id."""
        if self.values.get(key) != holder:
            return 0
        return self.delete(key) if 'redis.call("del"' in script else 1

    def queued(self):
        """The ids of the jobs that wait in the queue, the next one first."""
        return [json.loads(item)["job_id"] for item in self.lists.get(QUEUE, [])][::-1]


QUEUE = "training_jobs"


class _Training:
    """The training application's preparation and worker, run as they are, with their outside
    edges replaced: the storage backend records what it reads, the trainer is a subprocess that
    writes an adapter and reports, and Redis stays in this process."""

    content = b'{"messages": []}\n' * 4

    def __init__(self, db, monkeypatch, tmp_path):
        import projectdavid_services.storage
        from src.api.training import worker
        from src.api.training.db import database
        from src.api.training.services import dataset_service, training_service

        self.db, self.worker, self.redis = db, worker, _Redis()
        self.shared = tmp_path / "shared"
        self.shared.mkdir()  # the directory Core and the training services mount
        self.read, self.trainers = [], []
        self.during = None  # what happens while a trainer runs
        self.exit_code = 0
        self._preparation = dataset_service._run_preparation
        monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=db.get_bind()))
        monkeypatch.setattr(worker, "get_redis", lambda: self.redis)
        monkeypatch.setattr(training_service, "get_redis_client", lambda: self.redis)
        monkeypatch.setattr(worker, "LOCAL_SCRATCH", str(tmp_path / "scratch"))
        monkeypatch.setenv("SHARED_PATH", str(self.shared))
        monkeypatch.setattr(
            projectdavid_services.storage,
            "get_storage_backend",
            lambda *args, **kwargs: self,
        )
        world = self

        class Trainer:
            pid = 4242

            def __init__(self, command, **options):
                self.command = command
                self.args = dict(zip(command[3::2], command[4::2]))
                self.returncode = world.exit_code
                self.stdout = self._lines()
                world.trainers.append(self)

            def _lines(self):
                adapter = Path(self.args["--out"]) / "adapter.bin"
                adapter.write_bytes(b"weights")
                if world.during:
                    world.during()
                yield 'PROGRESS:{"step": 1}'

            def wait(self, timeout=None):
                return self.returncode

            def poll(self):
                return self.returncode

        monkeypatch.setattr(subprocess, "Popen", Trainer)

    # the storage backend
    def get_bytes(self, path):
        self.read.append(path)
        return self.content

    def download_to_path(self, path, target):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(self.get_bytes(path))

    def close(self):
        pass

    # the application
    def prepare(self, dataset):
        asyncio.run(self._preparation(dataset.id, dataset.file_id, dataset.format))
        self.db.expire_all()

    def run(self, job, user_id=None):
        self.worker.process_job(job.id, user_id or job.user_id)
        self.db.expire_all()


@pytest.fixture
def training(db, monkeypatch, tmp_path):
    return _Training(db, monkeypatch, tmp_path)


def _file(make, owner, path="datasets/mine.jsonl", deleted=False):
    file = make.file(owner, deleted=deleted)
    make._add(FileStorage(file_id=file.id, storage_path=path))
    return file


def _dataset(make, owner, file, status="active"):
    return make._add(
        Dataset(
            id=f"ds_{time.time_ns()}",
            user_id=owner.id,
            name="data",
            format="chatml",
            file_id=file.id,
            status=StatusEnum(status),
        )
    )


def _queued_job(make, dataset):
    return make._add(
        TrainingJob(
            id=f"job_{time.time_ns()}",
            user_id=dataset.user_id,
            dataset_id=dataset.id,
            base_model="base-model",
            framework="unsloth",
            status=StatusEnum.queued,
        )
    )


def _job(db, make, owner, status="queued", deleted=False):
    dataset = Dataset(
        id=f"ds_{time.time_ns()}",
        user_id=owner.id,
        name="data",
        format="jsonl",
        file_id="file_x",
        status=StatusEnum.active,
    )
    db.add(dataset)
    db.flush()
    job = TrainingJob(
        id=f"job_{time.time_ns()}",
        user_id=owner.id,
        dataset_id=dataset.id,
        base_model="base-model",
        framework="axolotl",
        status=StatusEnum(status),
        deleted_at=int(time.time()) if deleted else None,
    )
    db.add(job)
    db.commit()
    return job


@pytest.mark.invariant("INV-TRN-01")
def test_a_training_job_is_visible_and_cancellable_only_by_its_owner(db, make):
    owner, stranger = make.user(), make.user()
    job = _job(db, make, owner)
    deleted = _job(db, make, owner, deleted=True)
    service = TrainingService(db)

    # Foreign and deleted jobs look exactly like missing ones (no existence oracle).
    for job_id, user in (
        (job.id, stranger),
        (deleted.id, owner),
        ("job_missing", owner),
    ):
        assert http_status(service.get_training_job, job_id, user.id) == 404
        assert http_status(service.cancel_training_job, job_id, user.id) == 404
    assert service.list_training_jobs(stranger.id) == []
    assert [j.id for j in service.list_training_jobs(owner.id)] == [job.id]
    db.expire_all()
    assert db.get(TrainingJob, job.id).status == StatusEnum.queued


@pytest.mark.invariant("INV-TRN-02")
@pytest.mark.parametrize(
    "status, expected",
    [
        ("queued", "cancelled"),
        ("in_progress", "cancelling"),
        ("cancelling", "cancelling"),
        ("cancelled", "cancelled"),
        ("completed", "completed"),
        ("failed", "failed"),
    ],
)
def test_cancellation_never_rewrites_a_finished_job(db, make, status, expected):
    owner = make.user()
    job = _job(db, make, owner, status=status)
    answer = TrainingService(db).cancel_training_job(job.id, owner.id)
    db.expire_all()
    stored = db.get(TrainingJob, job.id)
    assert answer["status"] == expected and stored.status == StatusEnum(expected)
    if status in ("completed", "failed"):
        assert stored.cancelled_at is None
    again = TrainingService(db).cancel_training_job(job.id, owner.id)
    assert again["status"] == expected  # idempotent


# --- INV-TRN-04: a dataset's file is its owner's ----------------------------------------------


@pytest.mark.invariant("INV-TRN-04")
def test_a_dataset_is_registered_only_over_a_live_file_of_its_owner(db, make):
    owner, stranger = make.user(), make.user()
    theirs, mine = make.file(owner), make.file(stranger)
    binned = make.file(stranger, deleted=True)
    service = DatasetService(db)

    # Another tenant's file, a deleted one and one that does not exist look the same.
    for file_id in (theirs.id, binned.id, "file_missing"):
        assert answer(
            service.create, stranger.id, "d", "chatml", file_id, asked=(file_id,)
        ) == (404, "File not found.")
    assert db.query(Dataset).count() == 0
    assert service.create(stranger.id, "d", "chatml", mine.id).file_id == mine.id


@pytest.mark.invariant("INV-TRN-04")
def test_training_reads_and_deletes_only_a_file_of_the_datasets_owner(
    db, make, training
):
    owner, stranger = make.user(), make.user()
    file = _file(make, owner, path="datasets/theirs.jsonl")
    # A row that names another owner's file, as one written before this rule may.
    rogue = _dataset(make, stranger, file, status="processing")

    training.prepare(rogue)
    assert rogue.status == StatusEnum.failed and training.read == []

    rogue.status = StatusEnum.active
    db.commit()
    job = _queued_job(make, rogue)
    training.run(job)
    assert job.status == StatusEnum.failed and training.trainers == []
    assert training.read == [] and db.query(FineTunedModel).count() == 0

    assert DatasetService(db).delete(rogue.id, stranger.id, hard=True)["deleted"]
    db.expire_all()
    assert db.get(File, file.id).deleted_at is None

    # Its owner's dataset over it is prepared, trained on and deleted as before.
    own = _dataset(make, owner, file, status="processing")
    training.prepare(own)
    assert own.status == StatusEnum.active and (own.train_samples, own.eval_samples) == (
        3,
        1,
    )
    job = _queued_job(make, own)
    training.run(job)
    assert job.status == StatusEnum.completed
    assert training.read == ["datasets/theirs.jsonl"] * 2
    DatasetService(db).delete(own.id, owner.id, hard=True)
    db.expire_all()
    assert db.get(File, file.id).deleted_at is not None


# --- INV-TRN-05: only an administrator changes what is served ---------------------------------

#: The routes that change something and that any owner may call, on their own things. Every other
#: route that changes something is an administrator's.
OWNERS_MAY_CHANGE = {
    ("POST", "/v1/datasets/"),
    ("POST", "/v1/datasets/{dataset_id}/prepare"),
    ("DELETE", "/v1/datasets/{dataset_id}"),
    ("POST", "/v1/training-jobs/"),
    ("POST", "/v1/training-jobs/{job_id}/cancel"),
    ("DELETE", "/v1/fine-tuned-models/{model_id}"),
}
#: The routes that answer without a key: the service's name and its health.
OPEN_ROUTES = {("GET", "/"), ("GET", "/health")}
#: A body that every route that takes one accepts, so that its authorisation answers.
ANY_BODY = {
    "base_model_id": "bm_x",
    "model_id": "ftm_x",
    "hf_model_id": "org/model",
    "name": "n",
    "model_endpoint": "/models/x",
    "dataset_id": "ds_x",
    "base_model": "base",
    "format": "chatml",
    "file_id": "file_x",
    "framework": "unsloth",
}


def _training_app(db):
    from fastapi.testclient import TestClient
    from src.api.training.app import create_app
    from src.api.training.db.database import get_db

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    return app, TestClient(app)


def _key(db, user):
    from src.api.entities_api.services.api_key_service import ApiKeyService

    plain, _ = ApiKeyService(db).create_key(user.id)
    return {"X-API-Key": plain}


def _served(make, owner, *, fine_tuned=None, base=None, status="active"):
    return make._add(
        InferenceDeployment(
            id=f"dep_{time.time_ns()}",
            node_id="node",
            base_model_id=base.id,
            fine_tuned_model_id=fine_tuned.id if fine_tuned else None,
            status=StatusEnum(status),
            internal_hostname="http://inference_worker:8000/x",
        )
    )


def _base(make, endpoint="org/base"):
    from projectdavid_orm.projectdavid_orm.models import BaseModel

    return make._add(
        BaseModel(id=f"bm_{time.time_ns()}", name="base", endpoint=endpoint)
    )


def _model(make, owner, base, deleted=False):
    return make._add(
        FineTunedModel(
            id=f"ftm_{time.time_ns()}",
            user_id=owner.id,
            name="mine",
            base_model=base.endpoint,
            storage_path="models/mine",
            status=StatusEnum.active,
            deleted_at=int(time.time()) if deleted else None,
        )
    )


@pytest.mark.invariant("INV-TRN-05")
def test_every_training_route_authenticates_and_only_an_administrator_changes_serving(
    db, make
):
    from fastapi.routing import APIRoute

    tenant, admin = make.user(), make.user(is_admin=True)
    tenant_key = _key(db, tenant)
    base = _base(make)
    deployment = _served(make, admin, base=base)
    app, client = _training_app(db)

    routes = [
        (method, route.path)
        for route in app_routes(app)
        if isinstance(route.original_route, APIRoute)
        for method in sorted(route.methods)
    ]
    assert len(routes) >= 25 and OWNERS_MAY_CHANGE <= set(routes)
    wrong = []
    for method, path in routes:
        target = re.sub(r"\{[^}]*\}", base.id, path)
        body = ANY_BODY if method in ("POST", "PATCH", "PUT") else None
        anonymous = client.request(method, target, json=body).status_code
        if (method, path) not in OPEN_ROUTES and anonymous != 401:
            wrong.append((method, path, "without a key", anonymous))
        if method != "GET" and (method, path) not in OWNERS_MAY_CHANGE:
            status = client.request(
                method, target, json=body, headers=tenant_key
            ).status_code
            if status != 403:
                wrong.append((method, path, "a tenant", status))
    assert wrong == []
    db.expire_all()
    assert db.query(InferenceDeployment).one().status == StatusEnum.active
    assert deployment.node_id == "node"


@pytest.mark.invariant("INV-TRN-05")
def test_the_legacy_activation_and_teardown_still_serve_an_administrator(
    db, make, monkeypatch
):
    from src.api.training.services.model_registry_service import ModelRegistryService

    monkeypatch.setattr(ModelRegistryService, "_get_ray_nodes", lambda self: [])
    monkeypatch.setattr(
        ModelRegistryService, "_check_node_capacity", lambda self, *a, **k: None
    )
    owner, admin = make.user(), make.user(is_admin=True)
    base = _base(make)
    model = _model(make, owner, base)
    app, client = _training_app(db)
    key = _key(db, admin)

    activated = client.post(f"/v1/fine-tuned-models/{model.id}/activate", headers=key)
    assert activated.status_code == 200 and activated.json()["status"] == "deploying"
    assert db.query(InferenceDeployment).one().fine_tuned_model_id == model.id
    assert (
        client.post(
            f"/v1/fine-tuned-models/{model.id}/deactivate", headers=key
        ).status_code
        == 200
    )
    assert db.query(InferenceDeployment).count() == 0


# --- INV-TRN-02: a status changes only from the status the change leaves -----------------------


def _interleave(monkeypatch, module, status, action):
    """Run ``action`` just before ``module`` first changes a status to ``status``."""
    from src.api.training.services.job_state import move

    done = []

    def moving(db, model, row_id, leaving, to, **values):
        if to == StatusEnum(status) and not done:
            done.append(True)
            action()
        return move(db, model, row_id, leaving, to, **values)

    monkeypatch.setattr(module, "move", moving)


def _elsewhere(db, job_id, **values):
    """A change that another process commits."""
    with sessionmaker(bind=db.get_bind())() as other:
        other.query(TrainingJob).filter(TrainingJob.id == job_id).update(values)
        other.commit()


def _cancel_elsewhere(db, job):
    with sessionmaker(bind=db.get_bind())() as other:
        TrainingService(other).cancel_training_job(job.id, job.user_id)


@pytest.mark.invariant("INV-TRN-02")
def test_a_cancel_that_meets_the_worker_answers_with_what_is_stored(
    db, make, training, monkeypatch
):
    from src.api.training.services import training_service

    owner = make.user()
    dataset = _dataset(make, owner, _file(make, owner))

    # A worker claims the job between the cancel's read and its write.
    job = _queued_job(make, dataset)
    _interleave(
        monkeypatch,
        training_service,
        "cancelled",
        lambda: _elsewhere(db, job.id, status=StatusEnum.in_progress),
    )
    answered = TrainingService(db).cancel_training_job(job.id, owner.id)
    db.expire_all()
    assert answered["status"] == "cancelling" and job.status == StatusEnum.cancelling

    # The job ends between the cancel's read and its write.
    job = _queued_job(make, dataset)
    _elsewhere(db, job.id, status=StatusEnum.in_progress)
    db.expire_all()
    _interleave(
        monkeypatch,
        training_service,
        "cancelling",
        lambda: _elsewhere(db, job.id, status=StatusEnum.completed),
    )
    answered = TrainingService(db).cancel_training_job(job.id, owner.id)
    db.expire_all()
    assert answered["status"] == "completed" and job.status == StatusEnum.completed
    assert job.cancelled_at is None


@pytest.mark.invariant("INV-TRN-02")
def test_a_job_that_was_cancelled_is_neither_started_nor_completed(
    db, make, training, monkeypatch
):
    from src.api.training.services import job_state

    owner = make.user()
    dataset = _dataset(make, owner, _file(make, owner))

    # Cancelled between the worker's read and its claim: nothing starts.
    job = _queued_job(make, dataset)
    _interleave(
        monkeypatch, job_state, "in_progress", lambda: _cancel_elsewhere(db, job)
    )
    training.run(job)
    assert job.status == StatusEnum.cancelled and training.trainers == []
    assert job.started_at is None

    # Cancelled while the trainer runs: no model, and nothing of the output stays.
    monkeypatch.setattr(job_state, "move", job_state.move)
    job = _queued_job(make, dataset)
    training.during = lambda: _cancel_elsewhere(db, job)
    training.run(job)
    assert job.status == StatusEnum.cancelled and job.output_path is None
    assert db.query(FineTunedModel).count() == 0
    assert list(training.shared.glob("models/*")) == []

    # Cancelled after the trainer ended, as the worker writes its outcome: the same.
    training.during = None
    job = _queued_job(make, dataset)
    _interleave(
        monkeypatch, job_state, "completed", lambda: _cancel_elsewhere(db, job)
    )
    training.run(job)
    assert job.status == StatusEnum.cancelled and job.completed_at is None
    assert db.query(FineTunedModel).count() == 0
    assert list(training.shared.glob("models/*")) == []


@pytest.mark.invariant("INV-TRN-02")
def test_a_message_delivered_again_runs_nothing_and_the_owner_is_the_jobs(
    db, make, training
):
    owner, other = make.user(), make.user()
    job = _queued_job(make, _dataset(make, owner, _file(make, owner)))

    training.run(job, user_id=other.id)  # a message that names someone else
    model = db.query(FineTunedModel).one()
    assert job.status == StatusEnum.completed and model.user_id == owner.id
    assert (model.training_job_id, job.output_path) == (job.id, model.storage_path)

    training.run(job)  # the same job again
    assert len(training.trainers) == 1 and db.query(FineTunedModel).count() == 1
    assert job.status == StatusEnum.completed

    # A trainer that fails is recorded on the job it claimed, and leaves nothing behind.
    job = _queued_job(make, _dataset(make, owner, _file(make, owner)))
    training.exit_code = 1
    training.run(job)
    assert job.status == StatusEnum.failed and job.output_path is None
    assert db.query(FineTunedModel).count() == 1
    assert len(list(training.shared.glob("models/*"))) == 1


# --- INV-TRN-06: every job and preparation reaches a final state -------------------------------


class _Stopped(BaseException):
    """The process ends where it is: nothing of it runs any more."""


def _stop_the_process():
    raise _Stopped


def _later(seconds):
    return int(time.time()) + seconds


@pytest.mark.invariant("INV-TRN-06")
def test_a_job_whose_worker_stops_fails_and_leaves_nothing(db, make, training):
    from src.api.training.services.liveness import STALE_AFTER_SECONDS, sweep

    owner = make.user()
    dataset = _dataset(make, owner, _file(make, owner))
    job = _queued_job(make, dataset)
    training.during = _stop_the_process
    with pytest.raises(_Stopped):
        training.run(job)
    db.expire_all()
    assert job.status == StatusEnum.in_progress
    assert len(list(training.shared.glob("models/*/adapter.bin"))) == 1

    # Within the stated time nothing is given up; after it, the job ends.
    sweep(db, training.redis, now=_later(STALE_AFTER_SECONDS - 5), shared_root=str(training.shared))
    db.expire_all()
    assert job.status == StatusEnum.in_progress
    sweep(db, training.redis, now=_later(STALE_AFTER_SECONDS + 5), shared_root=str(training.shared))
    db.expire_all()
    assert job.status == StatusEnum.failed and job.failed_at and job.last_error
    assert job.output_path is None and list(training.shared.glob("models/*")) == []

    # A cancel that no worker is left to finish ends too.
    job = _queued_job(make, dataset)
    _elsewhere(db, job.id, status=StatusEnum.cancelling)
    sweep(db, training.redis, now=_later(STALE_AFTER_SECONDS + 5), shared_root=str(training.shared))
    db.expire_all()
    assert job.status == StatusEnum.cancelled


@pytest.mark.invariant("INV-TRN-06")
def test_a_job_that_is_worked_on_keeps_its_heartbeat(db, make, training, monkeypatch):
    from src.api.training.services import liveness

    monkeypatch.setattr(liveness, "HEARTBEAT_SECONDS", 0.01)
    owner = make.user()
    job = _queued_job(make, _dataset(make, owner, _file(make, owner)))
    seen = []

    def silent_trainer():
        _elsewhere(db, job.id, updated_at=0)  # as if long ago
        deadline = time.time() + 5
        while time.time() < deadline:
            with sessionmaker(bind=db.get_bind())() as other:
                if other.get(TrainingJob, job.id).updated_at:
                    break
            time.sleep(0.01)
        with sessionmaker(bind=db.get_bind())() as other:
            seen.append(liveness.sweep(other, training.redis)["jobs"])

    training.during = silent_trainer
    training.run(job)
    assert seen == [[]] and job.status == StatusEnum.completed


@pytest.mark.invariant("INV-TRN-06")
def test_a_preparation_that_stops_fails_and_can_be_started_again(db, make, training):
    from src.api.training.services.liveness import sweep

    owner = make.user()
    dataset = _dataset(make, owner, _file(make, owner), status="processing")
    fresh = _dataset(make, owner, _file(make, owner), status="processing")
    db.query(Dataset).filter(Dataset.id == dataset.id).update({"updated_at": 1})
    db.commit()

    assert sweep(db, training.redis)["preparations"] == [dataset.id]
    db.expire_all()
    assert dataset.status == StatusEnum.failed and dataset.config["preparation_error"]
    assert fresh.status == StatusEnum.processing

    async def again():
        return DatasetService(db).prepare(dataset.id, owner.id)

    assert asyncio.run(again())["status"] == "processing"


@pytest.mark.invariant("INV-TRN-06")
def test_a_queued_job_whose_message_was_lost_is_queued_again(db, make, training):
    from src.api.training.services.liveness import QUEUE_GRACE_SECONDS, sweep

    owner = make.user()
    dataset = _dataset(make, owner, _file(make, owner))
    service = TrainingService(db)
    lost, waiting = _queued_job(make, dataset), _queued_job(make, dataset)
    service._enqueue(waiting)

    # A job that was just queued is left alone: its message may be on the way.
    assert sweep(db, training.redis)["requeued"] == []
    later = _later(QUEUE_GRACE_SECONDS + 1)
    assert sweep(db, training.redis, now=later)["requeued"] == [lost.id]
    assert sorted(training.redis.queued()) == sorted([lost.id, waiting.id])
    assert sweep(db, training.redis, now=later)["requeued"] == []

    training.run(lost)
    training.run(lost)  # the message, had it not been lost after all
    assert lost.status == StatusEnum.completed and len(training.trainers) == 1


# --- INV-TRN-07: an account's erasure leaves nothing of its training ---------------------------


def _trained(db, make, training, owner, base):
    """An owner's dataset, a job that completed with a model and its adapter, and a deployment."""
    job = _queued_job(make, _dataset(make, owner, _file(make, owner)))
    training.run(job)
    model = db.query(FineTunedModel).filter_by(training_job_id=job.id).one()
    _served(make, owner, fine_tuned=model, base=base)
    return model


def _rows(db, user_id):
    db.expire_all()
    return [
        db.query(table).filter(table.user_id == user_id).count()
        for table in (Dataset, TrainingJob, FineTunedModel)
    ]


@pytest.mark.invariant("INV-TRN-07")
def test_erasure_removes_every_trace_of_an_accounts_training(db, make, training, erase):
    owner, other = make.user(), make.user()
    base = _base(make)
    model = _trained(db, make, training, owner, base)
    theirs = _trained(db, make, training, other, base)
    _served(make, owner, base=base)  # a base model is nobody's
    # A soft-deleted model and dataset, a job that failed and one that waits.
    deleted = _model(make, owner, base, deleted=True)
    (training.shared / deleted.storage_path).mkdir(parents=True)
    binned = _dataset(make, owner, _file(make, owner))
    db.query(Dataset).filter_by(id=binned.id).update({"deleted_at": 1})
    db.commit()
    training.exit_code = 1
    training.run(_queued_job(make, binned))
    _queued_job(make, binned)
    kept = [training.shared / theirs.storage_path]
    gone = [training.shared / model.storage_path, training.shared / deleted.storage_path]
    assert all(path.exists() for path in kept + gone)

    owner_id, other_id, theirs_id = owner.id, other.id, theirs.id
    assert erase(owner_id) == (204, None)

    assert _rows(db, owner_id) == [0, 0, 0] and _rows(db, other_id) == [1, 1, 1]
    assert not any(path.exists() for path in gone)
    assert all(path.exists() for path in kept)
    served = [d.fine_tuned_model_id for d in db.query(InferenceDeployment)]
    assert sorted(served, key=str) == sorted([None, theirs_id], key=str)


@pytest.mark.invariant("INV-TRN-07")
def test_the_quarantine_stops_training_and_erasure_waits_for_its_end(
    db, make, training, erase
):
    owner = make.user()
    base = _base(make)
    model = _model(make, owner, base)
    deployment = _served(make, owner, fine_tuned=model, base=base)
    dataset = _dataset(make, owner, _file(make, owner))
    running, waiting = _queued_job(make, dataset), _queued_job(make, dataset)
    _elsewhere(db, running.id, status=StatusEnum.in_progress)
    preparing = _dataset(make, owner, _file(make, owner), status="processing")

    assert erase(owner.id)[0] == 409
    db.expire_all()
    assert running.status == StatusEnum.cancelling
    assert waiting.status == StatusEnum.cancelled
    assert deployment.status == StatusEnum.cancelling

    # The worker ends the job it was asked to stop; a preparation still runs.
    _elsewhere(db, running.id, status=StatusEnum.cancelled)
    assert erase(owner.id)[0] == 409
    # One that stopped beating is over, so it cannot hold the erasure.
    db.query(Dataset).filter_by(id=preparing.id).update({"updated_at": 1})
    db.commit()
    owner_id = owner.id
    assert erase(owner_id) == (204, None)
    assert _rows(db, owner_id) == [0, 0, 0]


@pytest.mark.invariant("INV-TRN-07")
def test_erasure_refuses_while_the_adapter_directory_cannot_be_reached(
    db, make, training, erase, monkeypatch, tmp_path
):
    owner = make.user()
    _model(make, owner, _base(make))
    owner_id = owner.id
    monkeypatch.setenv("SHARED_PATH", str(tmp_path / "not-mounted"))

    assert erase(owner_id)[0] == 409
    assert _rows(db, owner_id) == [0, 0, 1]

    monkeypatch.setenv("SHARED_PATH", str(training.shared))
    assert erase(owner_id) == (204, None)


@pytest.mark.invariant("INV-TRN-07")
def test_no_training_starts_or_yields_a_model_for_an_account_being_erased(
    db, make, training
):
    owner, late = make.user(), make.user()
    waiting = _queued_job(make, _dataset(make, owner, _file(make, owner)))
    make.receipt(owner)
    training.run(waiting)
    assert waiting.status == StatusEnum.cancelled and training.trainers == []

    running = _queued_job(make, _dataset(make, late, _file(make, late)))

    def quarantine():
        with sessionmaker(bind=db.get_bind())() as other:
            from src.api.entities_api.services.erasure_state import (
                erasures,
                subject_hash,
            )

            other.execute(
                erasures.insert().values(
                    subject_hash=subject_hash(late.id),
                    state="pending",
                    created_at=1,
                )
            )
            other.commit()

    training.during = quarantine
    training.run(running)
    assert running.status == StatusEnum.cancelled
    assert db.query(FineTunedModel).count() == 0
    assert list(training.shared.glob("models/*")) == []


@pytest.mark.invariant("INV-TRN-07")
def test_the_worker_leaves_no_copy_of_a_dataset_behind(db, make, training, tmp_path):
    owner = make.user()
    scratch = tmp_path / "scratch"

    def cache():
        run = Path(training.trainers[-1].args["--scratch"])
        (run / "datasets").mkdir(parents=True)
        (run / "datasets" / "cache.arrow").write_bytes(training.content)

    for exit_code in (0, 1):
        training.exit_code, training.during = exit_code, cache
        training.run(_queued_job(make, _dataset(make, owner, _file(make, owner))))
        assert Path(training.trainers[-1].args["--scratch"]).parent == scratch
        assert list(scratch.glob("*.jsonl")) + list(scratch.glob("*_scratch")) == []

    # A worker that stopped mid-job leaves them; the next one removes them when it starts.
    (scratch / "job_gone.jsonl").write_bytes(training.content)
    (scratch / "job_gone_scratch").mkdir()
    training.worker.remove_left_copies()
    assert list(scratch.glob("job_gone*")) == []


@pytest.mark.invariant("INV-TRN-07")
def test_the_trainer_keeps_its_copies_of_the_data_in_the_runs_scratch(
    monkeypatch, tmp_path
):
    import importlib.util
    import sys
    import types

    from src.api import training as training_package

    seen = {}

    class _Any:
        def __init__(self, *args, **kwargs):
            seen.setdefault("args", kwargs)
            self.state = types.SimpleNamespace(
                log_history=[], global_step=1, max_steps=1, epoch=1
            )
            self.column_names = []

        def __getattr__(self, name):
            return lambda *args, **kwargs: _Any.__new__(_Any)

        def train(self):
            return types.SimpleNamespace(training_loss=0.0)

        def map(self, *args, **kwargs):
            return self

    def load_dataset(kind, **options):
        seen["load"] = options
        return _Any.__new__(_Any)

    model = types.SimpleNamespace(save_pretrained=lambda path: None)
    tokenizer = types.SimpleNamespace(
        eos_token="e", eos_token_id=1, save_pretrained=lambda path: None
    )
    stubs = {
        "unsloth": {
            "FastLanguageModel": types.SimpleNamespace(
                from_pretrained=lambda **kw: (model, tokenizer),
                get_peft_model=lambda m, **kw: m,
            ),
            "is_bfloat16_supported": lambda: True,
        },
        "datasets": {"load_dataset": load_dataset},
        "transformers": {"TrainerCallback": object},
        "trl": {"SFTConfig": lambda **kw: seen.update(config=kw), "SFTTrainer": _Any},
    }
    for name, members in stubs.items():
        module = types.ModuleType(name)
        vars(module).update(members)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    path = Path(training_package.__file__).parent / "unsloth_train.py"
    spec = importlib.util.spec_from_file_location("unsloth_train_under_test", path)
    trainer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(trainer)
    config, scratch = tmp_path / "config.json", tmp_path / "run_scratch"
    config.write_text("{}")
    monkeypatch.setattr(
        sys,
        "argv",
        ["t", "--model", "m", "--data", "d", "--out", str(tmp_path / "out")]
        + ["--config-path", str(config), "--scratch", str(scratch)],
    )
    trainer.main()
    assert Path(seen["load"]["cache_dir"]).parent == scratch
    assert Path(seen["config"]["output_dir"]).parent == scratch
    assert seen["config"]["save_strategy"] == "no"


# --- INV-TRN-08: what one tenant's training costs the shared service is bounded ----------------


def _refusal(action):
    with pytest.raises(HTTPException) as refused:
        action()
    return refused.value.status_code


@pytest.mark.invariant("INV-TRN-08")
def test_a_dataset_over_the_limits_is_refused_before_it_is_read(
    db, make, training, monkeypatch
):
    from src.api.training.services import limits

    owner = make.user()
    source = _file(make, owner)  # its record says 12 bytes; storage holds four records

    def prepared():
        dataset = _dataset(make, owner, source, status="processing")
        training.prepare(dataset)
        return str(dataset.status.value), dataset

    monkeypatch.setattr(limits, "MAX_DATASET_BYTES", 11)
    register = DatasetService(db).create
    arguments = dict(user_id=owner.id, name="n", fmt="chatml", file_id=source.id)
    assert _refusal(lambda: register(**arguments)) == 413
    assert db.query(Dataset).count() == 0
    # One registered before the limit is not read at all.
    status, dataset = prepared()
    assert status == "failed" and training.read == []
    assert "at most 11 bytes" in dataset.config["preparation_error"]

    # The size on record is not believed: what storage returns is measured too.
    monkeypatch.setattr(limits, "MAX_DATASET_BYTES", 12)
    status, dataset = prepared()
    assert status == "failed" and len(training.read) == 1
    assert "at most 12 bytes" in dataset.config["preparation_error"]

    monkeypatch.setattr(limits, "MAX_DATASET_BYTES", 10_000)
    monkeypatch.setattr(limits, "MAX_DATASET_RECORDS", 3)
    status, dataset = prepared()
    assert status == "failed"
    assert "at most 3 records" in dataset.config["preparation_error"]

    monkeypatch.setattr(limits, "MAX_DATASET_RECORDS", 4)
    status, dataset = prepared()
    assert (status, dataset.train_samples, dataset.eval_samples) == ("active", 3, 1)


@pytest.mark.invariant("INV-TRN-08")
def test_preparations_split_off_the_event_loop_and_only_a_few_at_once(
    db, make, training, monkeypatch
):
    from src.api.training.services import dataset_service

    owner = make.user()
    datasets = [
        _dataset(make, owner, _file(make, owner), status="processing") for _ in range(3)
    ]
    held, peak, split_on = [], [], []
    split, read = dataset_service._split_and_validate, training.get_bytes

    def get_bytes(path):
        held.append(path)
        peak.append(len(held))
        time.sleep(0.05)
        return read(path)

    def watched(*args):
        split_on.append(threading.get_ident())
        held.pop()
        return split(*args)

    monkeypatch.setattr(training, "get_bytes", get_bytes)
    monkeypatch.setattr(dataset_service, "_split_and_validate", watched)
    monkeypatch.setattr(dataset_service, "_SPLITS", asyncio.Semaphore(1))

    async def all_three():
        await asyncio.gather(
            *(training._preparation(d.id, d.file_id, d.format) for d in datasets)
        )
        return threading.get_ident()

    loop = asyncio.run(all_three())

    assert len(split_on) == 3 and loop not in split_on
    assert max(peak) == 1
    db.expire_all()
    assert [str(d.status.value) for d in datasets] == ["active"] * 3


@pytest.mark.invariant("INV-TRN-08")
def test_a_tenant_holds_a_bounded_number_of_jobs_and_preparations(
    db, make, training, monkeypatch
):
    from src.api.training.services import limits, training_service

    monkeypatch.setattr(limits, "MAX_UNFINISHED_JOBS", 2)
    monkeypatch.setattr(limits, "MAX_PREPARATIONS", 1)
    monkeypatch.setattr(training_service, "_is_model_in_hf_cache", lambda model: True)
    monkeypatch.setattr(training_service.DiskPreflight, "run", lambda self: [])
    owner, other = make.user(), make.user()

    def create(user):
        dataset = _dataset(make, user, _file(make, user))
        service = TrainingService(db)
        return service.create_training_job(user.id, dataset.id, "org/base", "unsloth")

    first = create(owner)
    create(owner)
    assert _refusal(lambda: create(owner)) == 429
    assert db.query(TrainingJob).filter_by(user_id=owner.id).count() == 2
    create(other)  # another tenant is not held back by it
    _elsewhere(db, first.id, status=StatusEnum.completed)
    create(owner)  # a job that ended makes room

    _dataset(make, owner, _file(make, owner), status="processing")
    waiting = _dataset(make, owner, _file(make, owner), status="pending")
    assert _refusal(lambda: DatasetService(db).prepare(waiting.id, owner.id)) == 429
    db.expire_all()
    assert waiting.status == StatusEnum.pending


@pytest.mark.invariant("INV-TRN-08")
def test_a_page_of_any_list_is_bounded(db, make):
    _, client = _training_app(db)
    key = _key(db, make.user())

    for path in ("/v1/datasets/", "/v1/training-jobs/", "/v1/fine-tuned-models/"):
        for wrong in ({"limit": 201}, {"limit": 0}, {"offset": -1}):
            answered = client.get(path, params=wrong, headers=key)
            assert answered.status_code == 422, (path, wrong)
        assert client.get(path, params={"limit": 200}, headers=key).status_code == 200


@pytest.mark.invariant("INV-TRN-08")
def test_a_stopping_instance_releases_only_its_own_lease(monkeypatch):
    from src.api.training import app as training_app

    redis = _Redis()
    monkeypatch.setattr(training_app, "get_redis_client", lambda: redis)
    lease = "cluster:active_training_api"

    async def life(taken_over):
        async with training_app.lifespan(None):
            assert redis.values[lease] == training_app.INSTANCE_ID
            if taken_over:
                redis.values[lease] = "another instance"

    asyncio.run(life(True))
    assert redis.values[lease] == "another instance"
    redis.values.clear()
    asyncio.run(life(False))
    assert lease not in redis.values


@pytest.mark.invariant("INV-TRN-03")
def test_deleting_a_fine_tuned_model_takes_its_deployments_down(db, make):
    _, client = _training_app(db)
    owner, other = make.user(), make.user()
    base = _base(make)
    mine, theirs = _model(make, owner, base), _model(make, other, base)
    served = _served(make, owner, fine_tuned=mine, base=base)
    kept = [
        _served(make, other, fine_tuned=theirs, base=base),
        _served(make, owner, base=base),
    ]

    answered = client.delete(f"/v1/fine-tuned-models/{mine.id}", headers=_key(db, owner))
    assert answered.status_code == 200
    db.expire_all()
    assert served.status == StatusEnum.cancelling
    assert [row.status for row in kept] == [StatusEnum.active] * 2


@pytest.mark.invariant("INV-ARC-03")
def test_the_disk_preflight_tells_a_tenant_nothing_of_the_server(
    db, make, training, monkeypatch
):
    from src.api.training.services import training_service
    from src.api.training.services.disk_preflight import DiskCheckResult

    full = DiskCheckResult(
        ok=False,
        path="/mnt/private_share",
        free_gb=0.25,
        required_gb=5.0,
        reason="Only 0.25 GB free on /mnt/private_share",
    )
    monkeypatch.setattr(training_service, "_is_model_in_hf_cache", lambda model: True)
    monkeypatch.setattr(training_service.DiskPreflight, "run", lambda self: [full])
    owner = make.user()
    dataset = _dataset(make, owner, _file(make, owner))

    with pytest.raises(HTTPException) as refused:
        TrainingService(db).create_training_job(
            owner.id, dataset.id, "org/base", "unsloth"
        )

    assert refused.value.status_code == 507
    assert refused.value.detail == {"error": "Insufficient storage for training job"}
    assert db.query(TrainingJob).count() == 0


# --- INV-TRN-09: a tenant's datasets and fine-tuned model records are theirs alone --------------


@pytest.mark.invariant("INV-TRN-09")
def test_a_tenant_reads_lists_counts_and_deletes_only_their_own_records(db, make):
    _, client = _training_app(db)
    owner, other = make.user(), make.user()
    base = _base(make)
    records = {}
    for user, count in ((owner, 3), (other, 2)):
        datasets = [
            _dataset(make, user, _file(make, user), status)
            for status in ["active", "active", "pending"][:count]
        ]
        records[user.id] = {
            "/v1/datasets/": datasets,
            "/v1/training-jobs/": [_queued_job(make, d) for d in datasets],
            "/v1/fine-tuned-models/": [_model(make, user, base) for _ in datasets],
        }
    key = _key(db, owner)

    for path, mine in records[owner.id].items():
        page = client.get(path, params={"limit": 1}, headers=key).json()
        assert len(page["data"]) == 1 and page["total"] == 3, path
        listed = client.get(path, headers=key).json()
        assert {row["id"] for row in listed["data"]} == {row.id for row in mine}
        assert listed["total"] == 3
    filtered = client.get("/v1/datasets/", params={"status": "pending"}, headers=key)
    assert filtered.json()["total"] == 1

    for path in ("/v1/datasets/", "/v1/fine-tuned-models/"):
        theirs = records[other.id][path][0]
        for method in ("get", "delete"):
            answered = client.request(method, f"{path}{theirs.id}", headers=key)
            assert answered.status_code == 404, (method, path)
        db.expire_all()
        assert theirs.deleted_at is None
    prepare = f"/v1/datasets/{records[other.id]['/v1/datasets/'][0].id}/prepare"
    assert client.post(prepare, headers=key).status_code == 404


# --- INV-TRN-10 and INV-TRN-11: one deployment, and what a job and a dataset need ---------------


@pytest.mark.invariant("INV-TRN-10")
def test_a_second_activation_is_refused_while_one_holds_the_gpu(db, make, monkeypatch):
    from src.api.training.services.deployment_service import DeploymentService

    monkeypatch.setattr(DeploymentService, "_find_available_node", lambda s, **k: "n")
    monkeypatch.setattr(DeploymentService, "_check_node_capacity", lambda s, n, **k: 1)
    base = _base(make)
    first = DeploymentService(db).activate_base_model(base.id)
    assert first["status"] == "deploying"

    for status in (StatusEnum.pending, StatusEnum.active, StatusEnum.cancelling):
        db.query(InferenceDeployment).update({"status": status})
        db.commit()
        service = DeploymentService(db)
        assert _refusal(lambda: service.activate_base_model(base.id)) == 409, status
    db.query(InferenceDeployment).update({"status": StatusEnum.cancelled})
    db.commit()
    assert DeploymentService(db).activate_base_model(base.id)["status"] == "deploying"


@pytest.mark.invariant("INV-TRN-11")
def test_a_dataset_that_is_prepared_or_in_use_is_not_deleted(db, make):
    owner = make.user()
    preparing = _dataset(make, owner, _file(make, owner), status="processing")
    used = _dataset(make, owner, _file(make, owner))
    job = _queued_job(make, used)
    service = DatasetService(db)

    for hard in (False, True):
        assert _refusal(lambda: service.delete(preparing.id, owner.id, hard=hard)) == 409
    for status in (StatusEnum.queued, StatusEnum.in_progress, StatusEnum.cancelling):
        _elsewhere(db, job.id, status=status)
        for hard in (False, True):
            assert _refusal(lambda: service.delete(used.id, owner.id, hard=hard)) == 409
    db.expire_all()
    assert used.deleted_at is None and preparing.deleted_at is None

    _elsewhere(db, job.id, status=StatusEnum.completed)
    assert service.delete(used.id, owner.id)["deleted"]


@pytest.mark.invariant("INV-TRN-11")
def test_a_job_needs_a_ready_dataset_and_a_cached_model_and_fails_if_not_queued(
    db, make, training, monkeypatch
):
    from src.api.training.services import training_service

    monkeypatch.setattr(training_service.DiskPreflight, "run", lambda self: [])
    cached = ["org/base"]
    monkeypatch.setattr(
        training_service, "_is_model_in_hf_cache", lambda model: model in cached
    )
    owner = make.user()

    def create(status="active", model="org/base"):
        dataset = _dataset(make, owner, _file(make, owner), status=status)
        service = TrainingService(db)
        return service.create_training_job(owner.id, dataset.id, model, "unsloth")

    for wrong in ({"status": "pending"}, {"status": "failed"}, {"model": "org/other"}):
        assert _refusal(lambda: create(**wrong)) == 400, wrong
    assert db.query(TrainingJob).count() == 0

    def refuse(*args):
        raise ConnectionError("redis at 10.0.0.9 is away")

    monkeypatch.setattr(training.redis, "lpush", refuse)
    assert _refusal(create) == 500
    job = db.query(TrainingJob).one()
    db.refresh(job)
    assert job.status == StatusEnum.failed


@pytest.mark.invariant("INV-TRN-08")
def test_an_instance_that_loses_the_master_lease_stops(monkeypatch):
    from src.api.training import app as training_app

    stopped = []

    def stop(code):
        stopped.append(code)
        raise SystemExit(code)

    waits = []

    async def at_once(seconds):
        waits.append(seconds)
        if len(waits) > 3:
            raise TimeoutError("the instance went on without its lease")

    monkeypatch.setattr(training_app.os, "_exit", stop)
    monkeypatch.setattr(training_app.asyncio, "sleep", at_once)
    redis = _Redis()
    redis.values["cluster:active_training_api"] = "another instance"

    with pytest.raises(SystemExit):
        asyncio.run(training_app.cluster_maintenance_loop(redis))
    assert stopped == [1]


@pytest.mark.invariant("INV-AUT-21")
def test_the_training_image_runs_the_schema_and_hashing_of_the_api_image(code_root):
    """The fences that the training API applies read what the main API writes: with an older
    ORM or another bcrypt it would not see it (spec 015 T043). Both images get this repository's
    packages of one release (INV-ARC-16), here in the lists for an image that is built by hand."""

    def pins(*names):
        text = "\n".join((code_root / "apps/core" / n).read_text() for n in names)
        found = re.findall(r"^([\w.-]+)(?:\[[^\]]*\])?==([^\s\\]+)", text, re.M)
        return {name.lower(): version for name, version in found}

    api = pins(
        "docker/siblings/api.txt", "api_unhashed_reqs.txt", "api_reqs_hashed.txt"
    )
    training = pins(
        "docker/siblings/training.txt",
        "training_reqs_unhashed.txt",
        "training_reqs_hashed.txt",
    )
    shared = {"projectdavid-orm", "projectdavid-common", "projectdavid-services"}
    for name in shared | {"bcrypt", "fastapi", "sqlalchemy", "pymysql"}:
        assert training[name] == api[name], name
