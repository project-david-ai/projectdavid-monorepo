"""The Agent Harness (specs/014-agent-harness).

A provider-independent harness around the Run and Action lifecycle that already exists. It is
a module of Core, not a service: it adds no process, no queue, no table and no dependency.

* ``activation``  decides, from the Run's own snapshot, whether the harness applies at all.
* ``recorder``    writes progress, checkpoints and outcomes to the execution ledger.
* ``lease``       says who is executing a Run, from the epoch's heartbeat.
* ``session``     is what the engine holds while it executes an Agent Mode Run.
* ``hooks``       is what the Run and Action services call at their write points.
* ``progress``    is the read model an operator sees.

Import the submodule you need. This package imports nothing heavy, so the services that call
the hooks can import it without a cycle.
"""
