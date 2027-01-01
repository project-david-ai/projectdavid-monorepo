"""The reasoning that a provider wants back with the thread (specs/005-run-execution, FR-032).

DeepSeek's API refuses a request with functions unless each earlier reply comes with the reasoning
that led to it, also those of other Runs. So the engine keeps the reasoning of such a reply beside
it, in the metadata of its message, where it goes when the message goes. Only a worker whose
provider asks for it puts it into a context; every other model is sent the reply alone.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

#: Its name in the metadata of a message, and in the message of a context that holds it.
KEY = "reasoning_content"


def reasoning_of(role: str, run_id: Optional[str], meta_data: Any) -> Optional[str]:
    """The reasoning that the engine kept with a reply, or None.

    Only the engine writes messages with a Run's id, so what a client puts there is none.
    """
    if role != "assistant" or not run_id or not isinstance(meta_data, Mapping):
        return None
    kept = meta_data.get(KEY)
    return kept if isinstance(kept, str) and kept else None
