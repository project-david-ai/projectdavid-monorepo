"""Two activations at the same moment, on MySQL (marker ``mysql``): SQLite takes no row locks."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi import HTTPException
from projectdavid_orm.projectdavid_orm.models import BaseModel, InferenceDeployment
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from src.api.training.services.deployment_service import DeploymentService
from src.api.training.services.model_registry_service import ModelRegistryService

pytestmark = pytest.mark.mysql

PATHS = {
    "deployments": (
        DeploymentService,
        lambda service, base, user: service.activate_base_model(base),
    ),
    "legacy": (
        ModelRegistryService,
        lambda service, base, user: service.activate_base_model(base, user),
    ),
}


@pytest.fixture
def engine(mysql_database):
    eng = create_engine(mysql_database.address, hide_parameters=True)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.mark.invariant("INV-TRN-10")
@pytest.mark.parametrize("path", sorted(PATHS))
def test_two_activations_at_once_leave_one_deployment(
    mysql_database, db, make, monkeypatch, path
):
    mysql_database.holds({})
    service, activate = PATHS[path]
    admin = make.user(is_admin=True).id
    base = make._add(BaseModel(id="bm_one", name="base", endpoint="org/base")).id
    inside, answers = threading.Event(), []

    def look_at_the_node(self, node_id, tensor_parallel_size=1):
        # The first activation waits here, its check behind it, while the second arrives.
        if not inside.is_set():
            inside.set()
            time.sleep(1.5)

    monkeypatch.setattr(service, "_find_available_node", lambda self, **asked: "node")
    monkeypatch.setattr(service, "_check_node_capacity", look_at_the_node)
    sessions = sessionmaker(bind=db.get_bind())

    def one():
        with sessions() as session:
            try:
                activate(service(session), base, admin)
                answers.append(200)
            except HTTPException as refused:
                answers.append(refused.status_code)

    first, second = threading.Thread(target=one), threading.Thread(target=one)
    first.start()
    assert inside.wait(30)
    second.start()
    first.join(60)
    second.join(60)

    assert sorted(answers) == [200, 409]
    db.rollback()
    assert db.query(InferenceDeployment).count() == 1
