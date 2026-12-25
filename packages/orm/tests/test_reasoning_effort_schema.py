import sqlalchemy as sa

from projectdavid_orm.projectdavid_orm.inference_usage import InferenceUsageAttempt
from projectdavid_orm.projectdavid_orm.models import Assistant, Run


def test_assistant_and_run_have_nullable_reasoning_effort_column():
    for model in (Assistant, Run):
        col = model.__table__.columns["reasoning_effort"]
        assert isinstance(col.type, sa.String)
        assert col.type.length == 16
        assert col.nullable is True
        assert col.server_default is None


def test_inference_usage_attempt_unchanged_by_primitives():
    assert "reasoning_effort" not in InferenceUsageAttempt.__table__.columns
