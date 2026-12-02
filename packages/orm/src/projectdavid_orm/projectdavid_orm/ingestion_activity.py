"""Durable positive-acknowledgement registry for detached ingestion activity."""

from sqlalchemy import BigInteger, Column, ForeignKey, Index, String

from .base import Base


class IngestionActivity(Base):
    """One outstanding activity, independent of store and association lifetime."""

    __tablename__ = "ingestion_activities"

    id = Column(String(64), primary_key=True)
    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_ingestion_activity_user"),
        nullable=False,
    )
    worker_id = Column(String(64), nullable=False)
    kind = Column(String(24), nullable=False)
    started_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        Index("idx_ingestion_activity_owner", "user_id"),
        {"mysql_engine": "InnoDB"},
    )
