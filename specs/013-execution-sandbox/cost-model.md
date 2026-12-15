# Cost model: what the hardened sandbox costs

The story asks for a commercially sustainable design: no permanent VM per customer, capacity
allocated by active demand, a documented comparison. This file prices four ways to run
model-written code. **Every input is labelled**, because the answer is only as good as its weakest
input:

- **Measured** here, on the benchmark machine of [benchmarks.md](benchmarks.md) (4 vCPU Xeon 2.3 GHz,
  a Firecracker guest). Not production hardware.
- **Vendor-published**: a price read from a vendor page on 2026-12-14 and not verified against the
  vendor's price API. The EC2 prices are from third-party listings of the AWS list price
  (us-east-1, on demand).
- **Assumed**: a number chosen for the model, which the reader should replace with their own.
- **Estimate**: a figure computed from the above. Nothing in the "Estimate" column was measured.

## Inputs

| Input | Value | Kind |
|---|---|---|
| Mean wall time of one program of the 28-program compatibility set, one vCPU busy | `none` 0.233 s, Firejail 0.261 s, gVisor 0.567 s | Measured |
| Startup of one trivial execution (p50, total) | 8.9 ms, 37.2 ms, 70.8 ms | Measured |
| Memory of one sandbox holding `numpy` (PSS) | 26.7 MiB, 26.7 MiB, 156.3 MiB | Measured |
| Memory added per sandbox with 100 at once (system-wide delta) | 15.7 MiB, 15.8 MiB, 32.1 MiB | Measured |
| EC2 m7i.xlarge (4 vCPU, 16 GiB) on demand, us-east-1 | $0.2016 per hour, about $147 per month | Vendor-published |
| EC2 t3.small (2 vCPU, 2 GiB) on demand, us-east-1 | $0.0208 per hour, about $15 per month | Vendor-published |
| AgentCore Runtime and Code Interpreter, us-east-1 | $0.0895 per vCPU-hour and $0.00945 per GB-hour (the vendor's example: 48 s of 2 vCPU plus 120 s of 4 GB is $0.003647) | Vendor-published |
| Utilization of a shared sandbox host | 30 % | Assumed |
| Shape and duration of one managed execution | 3 s, 2 vCPU, 4 GB | Assumed |
| Minimum fleet for availability | 2 hosts | Assumed |

## The model

- **Shared host**, per execution: `mean CPU seconds x price per vCPU-second / utilization`, with
  the price per vCPU-second `= host price per hour / vCPUs / 3600` ($1.4e-5 for the m7i.xlarge).
  One execution is taken to keep one vCPU busy for the measured mean time.
- **Managed**, per execution: `duration x (vCPUs x vCPU price + GB x GB price) / 3600`.
- **Dedicated VM per customer** (what the story rules out): one small instance per customer,
  always on.
- Capacity is bounded by CPU, not memory, for this mix: 100 concurrent gVisor sandboxes added 3.1
  GiB (measured), against 16 GiB on the host.

## Results (all **Estimates**)

Per execution of the library-heavy mix, compute only:

| Option | At 100 % utilization | At 30 % utilization (assumed) |
|---|---|---|
| Shared host, `none` | $0.0000033 | $0.0000109 |
| Shared host, Firejail | $0.0000037 | $0.0000122 |
| Shared host, gVisor | $0.0000079 | $0.0000265 |
| Managed Code Interpreter (3 s, 2 vCPU, 4 GB, assumed) | $0.00018 | $0.00018 (billed by use, no idle) |

For 1 000 customers at 1 000 executions a month each (1 million a month):

| Option | Monthly compute |
|---|---|
| Shared gVisor hosts, 30 % utilization | about $27 of CPU, but at least the minimum fleet: 2 x $147 = about $294 |
| Managed Code Interpreter | about $181 |
| A small VM per customer (t3.small, always on) | about $15 180 |

## What the model says

1. **A VM per customer costs about fifty times the minimum shared fleet** (and several hundred
   times the CPU actually used) for the same work, because it pays for idle time 24 hours a day. That is the story's commercial
   argument for sandboxes on shared hosts, and the model agrees with it.
2. **gVisor roughly doubles the compute** of a library-heavy workload compared with Firejail
   (2.4 times the CPU of the set, measured), and adds 62 ms to a trivial execution. At these prices
   the extra compute is a few thousandths of a cent per execution; it matters when the fleet is
   sized, not on the invoice of one execution. It is the price of making gVisor the default.
3. **At low volume the fixed fleet dominates.** With two hosts as the floor, managed execution is
   cheaper on compute alone below about 1.6 million executions a month (the fixed $294 divided by
   $0.00018), and shared hosts are cheaper above it. That crossover moves with the assumed
   utilization, the managed shape and duration, and with discounts nobody has applied (Savings
   Plans, Spot, Graviton), so it is a reason to measure real usage before choosing, not a
   conclusion.
4. **Managed has costs this model does not price**: moving execution and files out of the
   platform's own file infrastructure (the story's constraint to reuse it), the integration work,
   data transfer, and a dependency on one cloud. Shared hosts have costs it does not price either:
   operating them, patching gVisor, on-call.

## What is not priced

Engineering and operations time; storage and data transfer; discounts; the production fleet's real
size and utilization (no production data was read for this work); AgentCore's other services
(gateway, identity, observability); GPU workloads; the cost of an incident that a weaker sandbox
would have allowed. The long-lived tier ([architecture-note.md](architecture-note.md)) changes the
shape: an instance that lives for days pays for idle time by design, so its price is the instance's.

## How to redo it with real numbers

Run `tools/sandbox-bench/bench.py` on the hardware you will deploy on, take the mean CPU seconds
per execution of your own traffic instead of the compatibility set, replace the three assumed
inputs, and recompute the table above. Nothing else in the model needs to change.
