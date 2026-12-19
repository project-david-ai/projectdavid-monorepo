"""The git facts of coding sessions (spec 016 phase 2c, contracts/git-push.md, section 2).

Two tables, both facts that Core holds and that neither the sandbox service nor a client can
change (research D52):

- ``coding_git_links``: the GitHub account that an owner proved with GitHub's own sign-in, one
  per owner and host. It names the account and gives the platform nothing to act with.
- ``coding_workspace_repositories``: the repository that a thread's workspace was cloned from,
  the session's branch and the commit it started from. It belongs to the workspace and goes
  with it, with its thread and with its owner.

No column holds a token or any other secret.
"""

import time

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)

from .base import Base


def _now() -> int:
    return int(time.time())


class CodingGitLink(Base):
    """An owner's linked account on a git host: its id and login, never a token."""

    __tablename__ = "coding_git_links"

    id = Column(String(64), primary_key=True)
    owner_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    host = Column(String(64), nullable=False)
    account_id = Column(BigInteger, nullable=False)
    login = Column(String(64), nullable=False)
    linked_at = Column(Integer, nullable=False, default=_now)

    __table_args__ = (
        UniqueConstraint("owner_id", "host", name="uq_coding_git_links_owner_host"),
        CheckConstraint("account_id > 0", name="ck_coding_git_links_account"),
    )


class CodingWorkspaceRepository(Base):
    """The repository of a thread's workspace (its binding): the repository's id and full name
    as they were when it was cloned, the session's branch with the operator's prefix, and the
    commit the work started from."""

    __tablename__ = "coding_workspace_repositories"

    thread_id = Column(
        String(64),
        ForeignKey("threads.id", ondelete="CASCADE"),
        primary_key=True,
    )
    owner_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    host = Column(String(64), nullable=False)
    repository_id = Column(BigInteger, nullable=False)
    full_name = Column(String(255), nullable=False)
    branch = Column(String(255), nullable=False)
    base_commit = Column(String(40), nullable=False)
    created_at = Column(Integer, nullable=False, default=_now)

    __table_args__ = (
        CheckConstraint(
            "repository_id > 0", name="ck_coding_workspace_repositories_repository"
        ),
        Index("idx_coding_workspace_repositories_owner", "owner_id"),
    )
