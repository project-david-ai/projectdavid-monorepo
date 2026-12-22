"""Why the Agent Harness refuses to let a worker go on (spec 014, INV-HRN-06, INV-HRN-08)."""

from __future__ import annotations


class HarnessError(RuntimeError):
    """Base class of the harness's refusals."""


class HarnessBusy(HarnessError):
    """Another worker holds the Run's lease and has shown that it is alive.

    The caller must not touch the Run: the worker that holds the lease is executing it.
    """


class HarnessFenced(HarnessError):
    """The caller's generation of the Run was superseded.

    A worker that raises or receives this must stop without writing to the Run, its Actions
    or the thread: a newer generation owns them.
    """


class HarnessEnded(HarnessError):
    """The worker's Run ended (its owner cancelled it, say) before the step that it would begin.

    The worker stops, as it does when its own check of the Run's status finds the same.
    """
