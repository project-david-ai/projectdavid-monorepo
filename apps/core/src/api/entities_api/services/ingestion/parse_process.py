"""Parse one document in a process of its own, bounded in time and memory.

The ingestion worker is one process, and a document can take a parser for ever or all of its
memory, which would stop ingestion for every owner (specs/008-knowledge, FR-017). The worker
runs this module for each document, waits a bounded time for it and reads the chunks that it
wrote. The child cuts by length only; the model's token limit is applied by the worker, which
holds the model.
"""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - runs this module, with no shell
import sys
import time
from pathlib import Path

from .processor import MAX_CHUNKS, Chunk, _split, iter_chunks

DEFAULT_PARSE_SECONDS = 600
DEFAULT_PARSE_MEMORY_MB = 2048
TEXT_TOO_SLOW = "Document parsing exceeded its time limit."
TEXT_REFUSED = "Document could not be parsed."
# How the child says that the document itself is at fault, so that a retry would not help.
_REFUSED = 3
_BEAT_SECONDS = 10


def _limit(name, default):
    value = os.getenv(name, "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else default


def _command(path, output, memory_mb):
    return [sys.executable, "-m", __spec__.name, str(path), str(output), str(memory_mb)]


def _bound_memory(memory_mb):
    """Hold this process to ``memory_mb`` of address space."""
    import resource

    size = memory_mb * 1024 * 1024
    hard = resource.getrlimit(resource.RLIMIT_AS)[1]
    if hard != resource.RLIM_INFINITY:
        size = min(size, hard)
    resource.setrlimit(resource.RLIMIT_AS, (size, hard))


def parse_apart(path, fits, *, beat=lambda: None):
    """The chunks of the document at ``path``, parsed by a child process beside it.

    ``beat`` is called while the child works. ``ValueError`` for a document that the parser
    refuses, or that takes it longer than ``INGESTION_PARSE_SECONDS`` or more than
    ``INGESTION_PARSE_MEMORY_MB``.
    """
    path = Path(path)
    output = path.with_name("chunks.jsonl")
    child = subprocess.Popen(  # nosec B603 - no shell; the arguments are this module's
        _command(
            path,
            output,
            _limit("INGESTION_PARSE_MEMORY_MB", DEFAULT_PARSE_MEMORY_MB),
        ),
        env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, sys.path))},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        # A parser's messages can quote the document.
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + _limit(
        "INGESTION_PARSE_SECONDS", DEFAULT_PARSE_SECONDS
    )
    try:
        while child.poll() is None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise ValueError(TEXT_TOO_SLOW)
            try:
                child.wait(timeout=min(left, _BEAT_SECONDS))
            except subprocess.TimeoutExpired:
                beat()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    if child.returncode == _REFUSED:
        raise ValueError(TEXT_REFUSED)
    if child.returncode != 0:
        raise RuntimeError("Document parser ended early.")

    count = 0
    with output.open(encoding="utf-8") as lines:
        for line in lines:
            text, metadata = json.loads(line)
            for piece in _split(text, fits):
                count += 1
                if count > MAX_CHUNKS:
                    raise ValueError("Document chunk limit exceeded.")
                yield Chunk(piece, metadata)
    if not count:
        raise ValueError("Document contains no extractable text.")


def main(argv):
    source, output, memory_mb = argv[0], argv[1], int(argv[2])
    _bound_memory(memory_mb)
    try:
        with open(output, "w", encoding="utf-8") as out:
            for chunk in iter_chunks(source, lambda text: True):
                out.write(json.dumps([chunk.text, chunk.metadata]) + "\n")
    except (ValueError, MemoryError):
        return _REFUSED
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
