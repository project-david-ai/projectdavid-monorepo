"""Resource limits, termination and cleanup against real runtimes.

Wall time, output size and workspace size are enforced by the execution service
for every runtime. Memory, processes, file size and CPU come from the runtime:
Firejail applies rlimits, gVisor applies them inside its sentry and adds a
host watchdog for aggregate memory. ``none`` has no rlimit support.
"""

from __future__ import annotations

import os
import threading
import time

import pytest

from .conftest import RUNTIMES, probe

MIB = 1024 * 1024
# Written in two parts so that this file's own text, which a shell wrapper may
# carry on its command line, is not mistaken for a surviving sandbox process.
BUNDLES = "/bundles/" + "sbx-"


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_wall_clock_limit_stops_the_run(harness, available, runtime):
    available(runtime)
    harness.limits(wall_seconds=3)
    outcome = harness.run(
        runtime,
        probe(
            """
            import time
            print("start", flush=True)
            while True:
                time.sleep(0.2)
                print("tick", flush=True)
            """
        ),
    )
    assert any("longer than 3 seconds" in error for error in outcome.errors)
    assert outcome.seconds < 15
    assert not os.path.exists(outcome.workspace)


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_output_cap_stops_a_flood(harness, available, runtime):
    available(runtime)
    harness.limits(output_mb=1)
    outcome = harness.run(
        runtime,
        probe(
            """
            line = "x" * 1000 + "\\n"
            for _ in range(20000):
                print(line, end="", flush=True)
            """
        ),
    )
    assert any("more than 1 MiB" in error for error in outcome.errors)
    assert len(outcome.stdout) <= 1 * MIB + 2000
    assert outcome.seconds < 30


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_workspace_growth_is_stopped(harness, available, runtime):
    available(runtime)
    harness.limits(workspace_mb=8, wall_seconds=60)
    outcome = harness.run(
        runtime,
        probe(
            """
            import time
            block = b"0" * (2 * 1024 * 1024)
            for index in range(200):
                with open("fill-%d.bin" % index, "wb") as handle:
                    handle.write(block)
                time.sleep(0.1)
            """
        ),
    )
    assert any("grew past 8 MiB" in error for error in outcome.errors)
    assert outcome.seconds < 30


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_memory_growth_is_stopped(harness, available, runtime):
    available(runtime)
    harness.limits(memory_mb=256, wall_seconds=60)
    outcome = harness.run(
        runtime,
        probe(
            """
            import time
            chunks = []
            for step in range(1, 100):
                try:
                    chunks.append(bytearray(b"1") * (32 * 1024 * 1024))
                except MemoryError:
                    print("MemoryError at", step * 32, "MiB", flush=True)
                    break
                print("allocated", step * 32, "MiB", flush=True)
                time.sleep(0.15)
            """
        ),
    )
    stopped = any("more than 256 MiB of memory" in error for error in outcome.errors)
    refused = "MemoryError" in outcome.stdout
    assert stopped or refused, outcome.stdout[-300:]
    allocated = [
        int(part.split()[1])
        for part in outcome.stdout.splitlines()
        if part.startswith("allocated")
    ]
    # A 256 MiB limit must never let a script reach multiple gigabytes.
    assert not allocated or max(allocated) < 1800


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_memory_that_programs_share_is_held_to_the_limit_too(
    harness, available, runtime
):
    available(runtime)
    harness.limits(memory_mb=256, wall_seconds=60)
    outcome = harness.run(
        runtime,
        probe(
            """
            import mmap, time
            shared = mmap.mmap(-1, 400 * 1024 * 1024)
            for at in range(0, len(shared), 4096):
                shared[at] = 1
            print("holds 400 MiB", flush=True)
            time.sleep(20)
            print("was left alone", flush=True)
            """
        ),
    )
    assert any("more than 256 MiB of memory" in error for error in outcome.errors)
    assert "was left alone" not in outcome.stdout
    assert outcome.seconds < 15


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_a_program_within_its_memory_is_left_alone(harness, available, runtime):
    """Each page counts once, however many processes of the runtime show it."""
    available(runtime)
    harness.limits(memory_mb=256, wall_seconds=60)
    outcome = harness.run(
        runtime,
        probe(
            """
            import json, time
            held = bytearray(190 * 1024 * 1024)
            for at in range(0, len(held), 4096):
                held[at] = 1
            time.sleep(2)
            print(json.dumps({"held": len(held) // (1024 * 1024)}))
            """
        ),
    )
    assert outcome.errors == [] and outcome.result() == {"held": 190}


def test_what_a_run_holds_decides_when_the_kernel_ends_it(harness, available):
    """Where the service's container or the host has no memory left, the runs go before the
    service, and the one that holds the most of its limit goes first (INV-SBX-20)."""
    from sandbox.services.isolation import watchdog

    available("gvisor")
    harness.limits(memory_mb=512, wall_seconds=60)
    service = os.getpid()
    own = watchdog.first_to_go()
    seen, ended = [], threading.Event()

    def look():
        while not ended.wait(0.05):
            places = []
            for pid in watchdog.process_tree(service)[1:]:
                try:
                    with open(f"/proc/{pid}/oom_score_adj") as place:
                        places.append(int(place.read()))
                except (OSError, ValueError):
                    continue
            if places and max(places) >= own:
                seen.append(max(places))

    looking = threading.Thread(target=look)
    looking.start()
    try:
        outcome = harness.run(
            "gvisor",
            probe(
                """
                import json, time
                time.sleep(1.5)
                held = bytearray(384 * 1024 * 1024)
                for at in range(0, len(held), 4096):
                    held[at] = 1
                time.sleep(2)
                print(json.dumps({"held": len(held) // (1024 * 1024)}))
                """
            ),
        )
    finally:
        ended.set()
        looking.join()
    assert outcome.errors == [] and outcome.result() == {"held": 384}
    # It started ahead of the service, and moved up by three quarters of the way to the end.
    assert seen[0] == own
    assert max(seen) >= own + 0.75 * (watchdog.FIRST_OF_ALL - own)


@pytest.mark.parametrize("runtime", ["firejail", "gvisor"])
def test_process_limit_makes_fork_fail(harness, available, runtime):
    available(runtime)
    if runtime == "firejail" and os.geteuid() == 0:
        pytest.skip("the kernel exempts uid 0 from RLIMIT_NPROC")
    harness.limits(processes=40, wall_seconds=60)
    outcome = harness.run(
        runtime,
        probe(
            """
            import json, os, time
            children, failed = [], 0
            for _ in range(400):
                try:
                    pid = os.fork()
                except OSError:
                    failed += 1
                    break
                if pid == 0:
                    time.sleep(8)
                    os._exit(0)
                children.append(pid)
            for pid in children:
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass
            print(json.dumps({"forked": len(children), "failed": failed}))
            """
        ),
    )
    result = outcome.result()
    assert result["failed"] == 1 and result["forked"] < 400


@pytest.mark.parametrize("runtime", ["firejail", "gvisor"])
def test_file_size_limit_blocks_a_large_file(harness, available, runtime):
    available(runtime)
    harness.limits(file_size_mb=4, wall_seconds=60)
    outcome = harness.run(
        runtime,
        probe(
            """
            import json
            try:
                with open("big.bin", "wb") as handle:
                    handle.write(b"0" * (16 * 1024 * 1024))
                wrote = True
            except OSError:
                wrote = False
            print(json.dumps({"wrote": wrote}))
            """
        ),
    )
    assert outcome.result() == {"wrote": False}


def test_tmp_is_size_limited_and_private(harness, available):
    available("gvisor")
    harness.limits(tmp_mb=16, wall_seconds=60)
    outcome = harness.run(
        "gvisor",
        probe(
            """
            import json
            try:
                with open("/tmp/fill.bin", "wb") as handle:
                    handle.write(b"0" * (64 * 1024 * 1024))
                wrote = True
            except OSError:
                wrote = False
            print(json.dumps({"wrote": wrote}))
            """
        ),
    )
    assert outcome.result() == {"wrote": False}


@pytest.mark.parametrize("runtime", ["firejail", "gvisor"])
def test_the_default_limits_reach_the_sandbox(harness, available, runtime):
    """GAP-24: with no SANDBOX_LIMIT_* variable set, the hardened defaults are in force."""
    available(runtime)
    outcome = harness.run(
        runtime,
        probe(
            """
            import json, resource
            names = ("RLIMIT_NOFILE", "RLIMIT_NPROC", "RLIMIT_FSIZE", "RLIMIT_CPU")
            print(json.dumps({n: resource.getrlimit(getattr(resource, n))[1] for n in names}))
            """
        ),
    )
    assert outcome.result() == {
        "RLIMIT_NOFILE": 1024,
        "RLIMIT_NPROC": 256,
        "RLIMIT_FSIZE": 256 * MIB,
        "RLIMIT_CPU": 300,
    }


@pytest.mark.parametrize("runtime", ["firejail", "gvisor"])
def test_cpu_limit_kills_a_spin(harness, available, runtime):
    available(runtime)
    harness.limits(cpu_seconds=2, wall_seconds=120)
    started = time.monotonic()
    outcome = harness.run(
        runtime,
        probe(
            """
            while True:
                pass
            """
        ),
    )
    assert time.monotonic() - started < 30
    assert outcome.exit_code not in (0, None)
    assert not any("longer than" in error for error in outcome.errors)


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_nothing_survives_a_limit_kill(harness, available, runtime):
    """Children of the code and the runtime's own processes die with it."""
    available(runtime)
    harness.limits(wall_seconds=2)
    marker = f"sleeper-{os.getpid()}-{runtime}"
    harness.run(
        runtime,
        probe(
            """
            import subprocess, sys, time
            subprocess.Popen([sys.executable, "-c",
                "import time; time.sleep(300)  # __MARKER__"])
            while True:
                time.sleep(0.1)
            """,
            marker=marker,
        ),
    )
    time.sleep(1.0)
    ancestors = set()
    walk = os.getpid()
    while walk > 1:
        ancestors.add(walk)
        try:
            walk = int(open(f"/proc/{walk}/stat").read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    survivors = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) in ancestors:
            continue
        try:
            command = (
                open(f"/proc/{entry}/cmdline", "rb").read().decode(errors="replace")
            )
        except OSError:
            continue
        if marker in command or BUNDLES in command:
            survivors.append(command[:120])
    assert survivors == []
