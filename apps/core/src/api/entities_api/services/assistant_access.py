"""Whether a caller may use an Assistant: the one rule that every write that names one shares.

A Run is admitted on an Assistant that the caller owns or that was shared with them, and a message
that names an Assistant (as the one it is for, or the one that said it) is held to the same rule.
Anyone else gets the answer for an id that does not exist, so a request never confirms that
another tenant's Assistant exists (INV-IAM-08, INV-AUT-15).

The rule is a function of the Assistant row and the caller, so a service reads it without owning
a second copy.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException


def assert_assistant_access(
    assistant: Any, user_id: str, *, is_protected_key: bool = False
) -> None:
    """Raise the missing-Assistant 404 unless ``user_id`` may use ``assistant``.

    ``assistant`` is the ORM row, read in the caller's session so that its ``users`` relationship
    (the share list) can be read.

    Back-fill window: if ``owner_id`` is still NULL, the many-to-many ``users`` relationship
    decides, as it does in ``AssistantService``.
    """
    if assistant.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Assistant not found")

    # Protected Playground assistants are strictly owner-only and require
    # that the caller authenticated with their protected service key.
    # Ordinary keys, shared users and legacy associations cannot bypass it.
    if assistant.is_protected:
        if not is_protected_key or assistant.owner_id != user_id:
            raise HTTPException(status_code=404, detail="Assistant not found")
        return

    if assistant.owner_id is not None:
        is_owner = assistant.owner_id == user_id
    else:
        is_owner = any(u.id == user_id for u in assistant.users)

    if is_owner:
        # The owner is let through before the share list is read, so the common case costs the
        # Assistant's own row and nothing else.
        return

    if not any(u.id == user_id for u in assistant.users):
        # Neither owner nor shared user: the answer for an id that does not exist.
        raise HTTPException(status_code=404, detail="Assistant not found")
