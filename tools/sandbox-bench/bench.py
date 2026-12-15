#!/usr/bin/env python3
"""Compatibility, latency, overhead, memory and density benchmarks for the
Code Interpreter isolation runtimes (none, firejail, gvisor).

Run it as the user the sandbox service runs as, with a Python that has the
sandbox library set installed, for example::

    python tools/sandbox-bench/bench.py all --out results/ --base /srv/sbx-bench

Nothing here is a production measurement: numbers describe the machine they
ran on, which ``environment`` records next to them. KVM, Kata and Firecracker
need /dev/kvm; where it is absent the harness says so and measures nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "apps" / "core" / "src" / "api"))

import cases  # noqa: E402
from sandbox.services.isolation import (  # noqa: E402
    LaunchRequest,
    create_runtime,
    remove_tree,
    terminate_process,
)
from sandbox.services.isolation.watchdog import (  # noqa: E402
    process_tree,
    tree_resident_bytes,
)

MIB = 1024 * 1024


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def summary(values: list[float]) -> dict:
    return {
        "n": len(values),
        "min": round(min(values), 4),
        "p50": round(percentile(values, 0.50), 4),
        "p95": round(percentile(values, 0.95), 4),
        "p99": round(percentile(values, 0.99), 4),
        "max": round(max(values), 4),
        "mean": round(statistics.fmean(values), 4),
    }


def meminfo() -> dict[str, int]:
    out = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, _, rest = line.partition(":")
        out[key] = int(rest.split()[0]) * 1024
    return out


def used_memory() -> int:
    info = meminfo()
    return info["MemTotal"] - info["MemAvailable"]


def pss_bytes(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
            if line.startswith("Pss:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def environment() -> dict:
    def run(*argv: str) -> str:
        try:
            return subprocess.run(
                argv, capture_output=True, text=True, timeout=20
            ).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""

    cpu = ""
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        if line.startswith("model name"):
            cpu = line.partition(":")[2].strip()
            break
    return {
        "date_utc": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime()),
        "kernel": platform.release(),
        "cpu_model": cpu,
        "vcpus": os.cpu_count(),
        "memory_gib": round(meminfo()["MemTotal"] / 1024**3, 1),
        "python": sys.version.split()[0],
        "runsc": run("runsc", "--version").splitlines()[0:1],
        "firejail": run("firejail", "--version").splitlines()[0:1],
        "kvm_available": os.path.exists("/dev/kvm"),
        "user_uid": os.getuid(),
        "note": "Measured on this machine only. Not production hardware.",
    }


class Rig:
    """One runtime, one scratch area, one way to run a program in it."""

    def __init__(
        self, name: str, base: Path, *, platform_name: str = "systrap", **limits
    ):
        self.name = name
        self.base = base / f"{name}-{platform_name}"
        self.base.mkdir(parents=True, exist_ok=True)
        env = {
            "SANDBOX_RUNTIME": name,
            "SANDBOX_GVISOR_STATE_DIR": str(self.base / "state"),
            "SANDBOX_GVISOR_PLATFORM": platform_name,
        }
        env.update({f"SANDBOX_LIMIT_{k.upper()}": str(v) for k, v in limits.items()})
        self.runtime = create_runtime(env)
        self.cache = self.base / "mpl_cache"
        self.cache.mkdir(exist_ok=True)
        python_bin = os.path.dirname(sys.executable)
        self.env = {
            "PATH": f"{python_bin}:/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "MPLCONFIGDIR": str(self.cache),
        }

    def preflight(self) -> dict:
        return self.runtime.preflight()

    async def start(self, code: str, workspace: str | None = None):
        ws = workspace or tempfile.mkdtemp(prefix="execution-", dir=self.base)
        script = os.path.join(ws, "script.py")
        Path(script).write_text(code)
        launched = await self.runtime.launch(
            LaunchRequest(
                workspace=ws, script=script, env=self.env, limits=self.runtime.limits
            )
        )
        return ws, launched

    async def run(self, code: str, *, timeout: float = 180.0) -> dict:
        started = time.perf_counter()
        ws, launched = await self.start(code)
        launch_s = time.perf_counter() - started
        first = None
        chunks: list[bytes] = []

        async def drain():
            nonlocal first
            while True:
                line = await launched.process.stdout.readline()
                if not line:
                    return
                if first is None:
                    first = time.perf_counter() - started
                chunks.append(line)

        timed_out = False
        try:
            await asyncio.wait_for(drain(), timeout)
            code_rc = await launched.process.wait()
        except asyncio.TimeoutError:
            timed_out = True
            terminate_process(launched.process)
            code_rc = await launched.process.wait()
        exit_s = time.perf_counter() - started
        cleanup_started = time.perf_counter()
        if launched.cleanup:
            await launched.cleanup()
        remove_tree(ws)
        output = b"".join(chunks).decode(errors="replace")
        return {
            "rc": code_rc,
            "timed_out": timed_out,
            "launch_s": launch_s,
            "first_output_s": first,
            "total_s": exit_s,
            "cleanup_s": time.perf_counter() - cleanup_started,
            "output": output,
        }


def result_line(output: str) -> dict:
    for line in reversed(output.splitlines()):
        if line.startswith("RESULT "):
            return json.loads(line[7:])
    return {}


# ───────────────────────────────── benchmarks ─────────────────────────────────


async def bench_compat(rig: Rig) -> dict:
    rows = {}
    for name, code in cases.COMPAT.items():
        out = await rig.run(code)
        ok = out["rc"] == 0 and out["output"].strip().endswith("OK")
        rows[name] = {
            "ok": ok,
            "seconds": round(out["total_s"], 2),
            "note": (
                ""
                if ok
                else (out["output"].strip().splitlines() or ["no output"])[-1][:200]
            ),
            "stdout_noise": [
                line
                for line in out["output"].splitlines()
                if "error" in line.lower() and ok
            ][:2],
        }
    for name, code in cases.DENIED.items():
        out = await rig.run(code)
        rows[name] = {
            "ok": out["output"].strip().endswith("DENIED"),
            "seconds": round(out["total_s"], 2),
            "note": (
                out["output"].strip().splitlines()[-1] if out["output"].strip() else ""
            ),
        }
    return rows


async def bench_startup(rig: Rig, n: int) -> dict:
    await rig.run("pass\n")  # warm the skeleton and page cache
    totals, firsts, launches, cleanups = [], [], [], []
    for _ in range(n):
        out = await rig.run("print('x')\n")
        assert out["rc"] == 0, out
        totals.append(out["total_s"])
        firsts.append(out["first_output_s"])
        launches.append(out["launch_s"])
        cleanups.append(out["cleanup_s"])
    return {
        "total_s": summary(totals),
        "first_output_s": summary(firsts),
        "launch_call_s": summary(launches),
        "cleanup_s": summary(cleanups),
    }


async def bench_workloads(rig: Rig, repeats: int, only: list[str] | None) -> dict:
    rows = {}
    for name, code in cases.WORKLOADS.items():
        if only and name not in only:
            continue
        totals, inner = [], []
        for _ in range(repeats):
            out = await rig.run(code, timeout=300)
            if out["rc"] != 0:
                rows[name] = {"error": out["output"].strip()[-200:]}
                break
            totals.append(out["total_s"])
            inner.append(result_line(out["output"]))
        else:
            rows[name] = {"total_s": summary(totals), "inner": inner[len(inner) // 2]}
    return rows


async def bench_memory(rig: Rig, hold_s: int = 6, count: int = 10) -> dict:
    code = cases.HOLD.replace("__SECONDS__", str(hold_s))
    baseline_used = used_memory()
    ws, launched = await rig.start(code)
    await asyncio.sleep(hold_s / 2)
    tree = process_tree(launched.accounting_pid)
    one = {
        "processes": len(tree),
        "rss_mib": round(tree_resident_bytes(launched.accounting_pid) / MIB, 1),
        "pss_mib": round(sum(pss_bytes(p) for p in tree) / MIB, 1),
        "system_delta_mib": round((used_memory() - baseline_used) / MIB, 1),
    }
    await launched.process.wait()
    if launched.cleanup:
        await launched.cleanup()
    remove_tree(ws)

    await asyncio.sleep(1)
    baseline_used = used_memory()
    live = [await rig.start(code) for _ in range(count)]
    await asyncio.sleep(hold_s / 2 + 1)
    delta = used_memory() - baseline_used
    pss = sum(
        pss_bytes(pid)
        for _ws, item in live
        for pid in process_tree(item.accounting_pid)
    )
    many = {
        "count": count,
        "system_delta_mib_each": round(delta / count / MIB, 1),
        "pss_mib_each": round(pss / count / MIB, 1),
    }
    for ws, item in live:
        await item.process.wait()
        if item.cleanup:
            await item.cleanup()
        remove_tree(ws)
    return {"one": one, "many": many}


async def bench_density(rig: Rig, counts: list[int], hold_s: int = 4) -> dict:
    code = cases.HOLD.replace("__SECONDS__", str(hold_s))
    rows = {}
    for count in counts:
        await asyncio.sleep(1)
        before = used_memory()
        peak = before
        started = time.perf_counter()
        failures = 0
        launch_times: list[float] = []

        async def one():
            nonlocal failures
            t = time.perf_counter()
            try:
                ws, launched = await rig.start(code)
            except Exception:
                failures += 1
                return
            launch_times.append(time.perf_counter() - t)
            await launched.process.stdout.read()
            rc = await launched.process.wait()
            if rc != 0:
                failures += 1
            if launched.cleanup:
                await launched.cleanup()
            remove_tree(ws)

        async def sample():
            nonlocal peak
            while True:
                peak = max(peak, used_memory())
                await asyncio.sleep(0.2)

        sampler = asyncio.create_task(sample())
        await asyncio.gather(*(one() for _ in range(count)))
        sampler.cancel()
        wall = time.perf_counter() - started
        rows[str(count)] = {
            "wall_s": round(wall, 2),
            "ideal_s": hold_s,
            "overhead_s": round(wall - hold_s, 2),
            "failures": failures,
            "peak_memory_delta_mib": round((peak - before) / MIB, 1),
            "peak_memory_each_mib": round((peak - before) / count / MIB, 1),
            "launch_s": summary(launch_times) if launch_times else {},
            "load1": os.getloadavg()[0],
        }
    return rows


# ─────────────────────────────────────── cli ───────────────────────────────────────


async def main_async(args) -> dict:
    base = Path(args.base)
    base.mkdir(parents=True, exist_ok=True)
    out: dict = {"environment": environment(), "runtimes": {}}
    for name in args.runtimes.split(","):
        rig = Rig(name, base, platform_name=args.platform)
        entry: dict = {"preflight": rig.preflight(), "platform": args.platform}
        steps = args.steps.split(",")
        if "compat" in steps:
            entry["compat"] = await bench_compat(rig)
        if "startup" in steps:
            entry["startup"] = await bench_startup(rig, args.startup_n)
        if "workloads" in steps:
            only = args.only.split(",") if args.only else None
            entry["workloads"] = await bench_workloads(rig, args.repeats, only)
        if "memory" in steps:
            entry["memory"] = await bench_memory(rig)
        if "density" in steps:
            entry["density"] = await bench_density(
                rig, [int(c) for c in args.counts.split(",")]
            )
        out["runtimes"][name] = entry
        print(f"[{name}] done", file=sys.stderr)
        shutil.rmtree(rig.base / "state" / "runsc" / "x", ignore_errors=True)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=["all", "compat", "startup", "workloads", "memory", "density", "env"],
    )
    parser.add_argument("--runtimes", default="none,firejail,gvisor")
    parser.add_argument("--platform", default="systrap", help="gVisor platform")
    parser.add_argument("--base", default="/srv/sandbox-bench")
    parser.add_argument("--out", default="results")
    parser.add_argument("--startup-n", type=int, default=50)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--counts", default="10,25,50,100")
    parser.add_argument("--only", default="")
    parser.add_argument("--tag", default="")
    args = parser.parse_args()
    if args.command == "env":
        print(json.dumps(environment(), indent=2))
        return
    args.steps = (
        "compat,startup,workloads,memory,density"
        if args.command == "all"
        else args.command
    )
    result = asyncio.run(main_async(args))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"{args.command}-{args.platform}{('-' + args.tag) if args.tag else ''}.json"
    (out_dir / name).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"wrote {out_dir / name}", file=sys.stderr)


if __name__ == "__main__":
    main()
