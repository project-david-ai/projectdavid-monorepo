# Benchmarks: the isolation runtimes of the Code Interpreter

Every number in this file was **measured on one machine, on 2026-12-14**, and describes that
machine and nothing else. It is a Firecracker microVM guest (kernel 6.18.44, Intel Xeon 2.30 GHz,
4 vCPUs, 15.7 GiB, no `/dev/kvm`, cgroup v1) with Firejail 0.9.72, gVisor `runsc` release
20261207.4 and Python 3.11.18, running as an unprivileged user. It is not production hardware and
the absolute figures will differ there; what carries over is the **shape** (the ratios between the
runtimes). The raw results, with the environment recorded next to them, are in
[benchmarks/](benchmarks/): `all-systrap.json` (all three runtimes, gVisor on the `systrap`
platform), `startup-ptrace.json` and `workloads-ptrace.json` (gVisor on `ptrace`, for the choice of
platform). The harness is `tools/sandbox-bench/` (`python tools/sandbox-bench/bench.py all --out
results/ --base /srv/sbx-bench`).

What was **not** measured, and why:

| Not measured | Why | Where the figure comes from instead |
|---|---|---|
| gVisor on the `kvm` platform, Kata Containers, Firecracker microVMs started by the platform | the benchmark machine has no `/dev/kvm` (it is itself a microVM without nested virtualization) | vendor documentation only, see [research.md](research.md) |
| AgentCore Runtime / Code Interpreter latency | no AWS execution was made for this work | vendor-published: microVM start under 2 s at P75, see [architecture-note.md](architecture-note.md) |
| aarch64 gVisor | no aarch64 host; the Dockerfile pins the aarch64 digest but it was never run | none |
| The figures inside the platform's container, under Docker's AppArmor and seccomp settings, an SELinux host, cgroup delegation, a production container | the benchmark ran outside the platform's container | none. The CI job `image` of the workflow `sandbox-isolation` runs the start-up check and the probes inside the image (pass or fail, not latency); which container and host settings gVisor starts under is in [migration-plan.md](migration-plan.md), section 2.3 |

## Startup latency (50 runs of one trivial program, first output and total)

| Runtime | Total p50 | Total p95 | First output p50 |
|---|---|---|---|
| `none` (no isolation) | 8.9 ms | 11.4 ms | 7.2 ms |
| `firejail` | 37.2 ms | 38.0 ms | 24.3 ms |
| `gvisor`, platform `systrap` | 70.8 ms | 80.7 ms | 63.2 ms |
| `gvisor`, platform `ptrace` | 90.9 ms | 103.9 ms | 84.0 ms |

Starting and tearing down one gVisor sandbox costs about 62 ms more than starting a bare process
(median 70.8 ms against 8.9 ms); Firejail costs about 28 ms more.

## Compatibility (28 programs of the library set the Code Interpreter is used for)

28 of 28 programs give the same result on `none`, `firejail` and `gvisor`: the standard library,
threads, asyncio and signals, processes (`multiprocessing`, `ProcessPoolExecutor`, `subprocess`),
`ctypes`, sqlite, archives, locale and Unicode, `numpy`, `scipy`, `pandas`, `scikit-learn`
(including `n_jobs`), `matplotlib` and `seaborn` (PNG files), `Pillow`, OpenCV (headless),
`lxml`, `openpyxl`, `xlsxwriter`, `python-docx`, `python-pptx`, `pdfplumber`, large files (a 64 MiB
write) and a large output. File generation works: the files the program wrote to its working
directory are the files the service uploads. One of the 28 is a program that must be **refused**,
a connection to a public host; the outbound policy of the benchmark machine refuses it for every
runtime, so that case cannot tell the runtimes apart here. The network isolation of each runtime
is proved by the probes against a loopback listener (`apps/core/tests/sandbox_isolation`) and by
INV-SBX-03 instead.

Wall time of the whole set (28 programs, one run each, seconds): `none` 6.5, `firejail` 7.3,
`gvisor` 15.9, so **gVisor costs 2.4 times the time of the set** and Firejail 1.1 times. Per
program the factor is between 1.4 and 8: the heavy library imports (`numpy` 0.11 s to 0.38 s,
`matplotlib` 0.87 s to 1.63 s, `seaborn` 0.92 s to 2.09 s, `pandas` 0.32 s to 0.68 s,
`scikit-learn` 0.67 s to 1.38 s) pay for every file they open, and programs that start processes
or print a lot pay more.

## Workloads (median of 3 runs, seconds)

| Workload | `none` | `firejail` | `gvisor` systrap | `gvisor` ptrace |
|---|---|---|---|---|
| CPU bound, pure Python (15 million loop steps) | 1.006 | 1.018 | 1.192 | 1.252 |
| CPU bound, `numpy` (three 1500 x 1500 matrix products) | 0.194 | 0.207 | 0.461 | 0.626 |
| Sequential file write and read (256 MiB) | 0.126 | 0.143 | 0.228 | 0.285 |
| Many small files (3 000 created and removed) | 0.074 | 0.083 | 0.356 | 1.690 |
| Library import stack (numpy, pandas, matplotlib, scipy, sklearn, seaborn, openpyxl, docx) | 1.210 | 0.996 | 2.299 | 4.348 |
| Process spawn (150 `subprocess.run(["true"])`) | 0.168 | 0.170 | 0.763 | 1.786 |
| 100 000 output lines | 0.181 | 0.182 | 1.090 | 21.822 |
| `os.stat` in a loop (200 000 system calls) | 0.143 | 0.161 | 0.894 | 9.461 |

Reading: pure computation is within 20 % of bare metal on gVisor; what costs is every system call
(file metadata, process creation, output). The `ptrace` platform is up to 20 times slower than
`systrap` on call-heavy work, so **`systrap` is the platform the runtime defaults to**
(`SANDBOX_GVISOR_PLATFORM`). On the `kvm` platform gVisor is documented to be faster for system
calls; that was not measurable here.

## Memory

| Runtime | One sandbox that imported `numpy` and idles: processes | PSS | RSS | Ten at once: PSS each |
|---|---|---|---|---|
| `none` | 1 | 26.7 MiB | 31.9 MiB | 17.3 MiB |
| `firejail` | 3 | 26.7 MiB | 36.9 MiB | 17.3 MiB |
| `gvisor` | 13 | 156.3 MiB | 233.6 MiB | 80.6 MiB |

A gVisor sandbox is a dozen host processes that map one file in memory, in which the runtime keeps
what all programs of the sandbox hold. Summing the resident sizes of the processes counts the guest's
pages several times (the heaviest library set read 1 363 MiB that way), and their proportional shares,
which the watchdog charged until 2026-12-23, are no measure of the file either: two processes run each
address space of the guest and both show all of it, and what stands in no process at that moment is not
shown at all (GAP-101). The watchdog therefore charges what the file itself holds, and beside it what
each process holds for itself (`Pss_Anon` of `smaps_rollup`). Measured on 2026-12-23 in one coding
session with programs that hold a known amount, as MB charged:

| What the programs of the session hold | Charged |
|---|---|
| Nothing but a shell | 13 |
| 200 MB of one program's own | 213 |
| 300 MB that programs share | 313 |
| A file of 400 MB in the workspace, read or mapped | 13 |
| 200 MB in files in memory (`/tmp`) | 213 |
| Nothing any more | 13 |

One look takes 5 to 7 ms. A runtime without such a file runs the programs as host processes and is
charged their proportional share of the anonymous and shared pages (`Pss_Anon` plus `Pss_Shmem`), which
counts each page once. The invariant INV-SBX-06 and its mutants M-SBX06-06, M-SBX06-07 and M-SBX06-12 to
M-SBX06-17 hold these decisions in place. The PSS and RSS of the table above stay what the host shows of
the processes; for gVisor they are not what a limit charges.

## Density (N sandboxes at once, each importing `numpy` and holding for 4 s, 4 vCPUs, 0 failures in every cell)

| Runtime | N = 10 | N = 25 | N = 50 | N = 100 | Memory added per sandbox at N = 100 |
|---|---|---|---|---|---|
| `none` | 4.30 s | 4.60 s | 5.11 s | 6.15 s | 15.7 MiB |
| `firejail` | 4.31 s | 4.67 s | 5.19 s | 6.31 s | 15.8 MiB |
| `gvisor` | 5.40 s | 7.71 s | 11.85 s | 21.30 s | 32.1 MiB |

(Wall time for all N to finish; the ideal is 4 s. The difference is what launching and tearing
down costs when every launch competes for 4 CPUs.) Memory added is the system-wide difference
before and after, so shared pages count once. gVisor's cost is **launch CPU**, not memory: the 100
launches took 1.9 s at p95 against 1.8 s for bare processes, and the rest of the difference is the
interception of every system call (the `numpy` import opens many files). On this machine the
density is bounded by the 4 vCPUs well before it is by the 15.7 GiB.

## What this means

* gVisor is **usable as the default runtime**: nothing in the compatibility set fails, a trivial
  execution costs 71 ms instead of 9 ms, and a library-heavy one costs about 2.4 times the CPU.
* It is **not free**: a deployment that runs many executions concurrently needs roughly twice the
  compute of the same deployment on Firejail or `none` for the same throughput, which is the price
  of making it the default. The cost model ([cost-model.md](cost-model.md)) turns that into money,
  with each input labelled.
* The `none` and Firejail rows were measured before every runtime started from the hardened limits
  (the limits are rlimits and a half-second poll, so the difference is expected to be small); that
  was **not re-measured**. The gVisor rows already included them.
* The figures say nothing about security. What a runtime guarantees is the subject of the
  invariants INV-SBX-03 and INV-SBX-04 and of the probes in `apps/core/tests/sandbox_isolation`.
