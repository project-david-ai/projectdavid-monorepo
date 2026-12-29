# src/api/entities_api/services/tool_output.py
"""What the model reads of one execution's output.

The sandbox bounds what a program may write (spec 013), but its bound is what a client may
receive, 16 MiB. The model reads far less: the start and the end of a long output, with the
middle left out, so that one command cannot fill a context window (and the bill for it) with
output. The client's stream is not clipped (INV-SBX-19).
"""

from __future__ import annotations

# The coding tool's bound for one call (services/coding_tool.py), for the same reason.
MODEL_OUTPUT_CHARS = 30_000


def for_model(text: str, limit: int = MODEL_OUTPUT_CHARS) -> str:
    """``text``, or its first two fifths and its last three fifths of ``limit`` characters, with
    a note of what is left out between them: the end of an output is where the failure is.
    """
    if len(text) <= limit:
        return text
    head = limit * 2 // 5
    tail = limit - head
    omitted = len(text) - limit
    return (
        f"{text[:head]}\n\n[... {omitted} characters of the output left out. Print less, or "
        f"write the output to a file and read the part you need. ...]\n\n{text[-tail:]}"
    )
