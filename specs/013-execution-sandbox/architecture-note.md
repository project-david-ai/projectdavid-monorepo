# Architecture note: the sandbox layer and the AWS agent runtimes

The DevOps direction behind this work is that the agent runtime on AWS has two tiers: **Firecracker
microVMs for short-lived agents (up to 8 hours)** and **EC2 virtual machines for long-lived agents
(up to 14 days)**. This note checks that framing against the AWS documentation, places the
execution sandbox ([spec.md](spec.md)) relative to both tiers, and says what stays open. The AWS
statements were read from the documentation on 2026-12-14 (pages named below); **nothing was run on
AWS** for this work.

## What the AWS documentation says (read 2026-12-14)

| Fact | Source page (docs.aws.amazon.com/bedrock-agentcore/latest/devguide/) |
|---|---|
| AgentCore Runtime runs each session in its own Firecracker microVM; `maxLifetime` and `idleRuntimeSessionTimeout` go up to 28 800 s (8 hours), the default idle timeout is 15 minutes, up to 8 vCPU and 32 GB, start under 2 s at P75; memory is sanitized when the session ends; one runtime hosts one agent | `bedrock-agentcore-limits`, `runtime-lifecycle-settings`, `runtime-how-it-works` |
| **Instances**: AWS-managed EC2 in the customer's account (capacity providers, generally available since 2026-08), sessions up to 1 209 600 s (14 days), GPUs possible, one instance hosts several agents that share a filesystem when invoked with the same `runtimeSessionId` | the same pages, and the ML blog post on a multi-agent pipeline on Runtime Instances |
| AgentCore does not enforce the mapping of a session to a user on the microVM runtime or on Instances: the customer's backend must | `runtime-sessions` |
| "Any code or actor running inside the microVM can access execution role credentials by calling the metadata endpoint"; file permissions are not enforced inside the microVM | `runtime-security-best-practices` |
| AgentCore **Code Interpreter**: a managed, ephemeral microVM sandbox, default session 900 s up to 8 hours, network modes Sandbox, Public or VPC | `code-interpreter-session-characteristics`, `code-interpreter-resource-management` |
| Lambda MicroVMs (Firecracker, up to 8 hours) exist as another managed option | the Lambda announcement |
| EC2 nested virtualization is available on M7i/M8i, C7i/C8i, R7i/R8i families and their variants; AWS still recommends bare metal for performance-sensitive work | the EC2 documentation |

The framing is therefore right: microVMs for sessions of hours, instances for sessions of days. Two
details matter for this design: the boundary of a microVM is **around the session**, not inside it,
and an instance is **shared by several agents**.

## What the microVM and the instance do not do

- A microVM separates *sessions* from each other and from the host. Inside it, the agent's own
  code, any tool it runs and any code a model writes share one operating system, one filesystem
  and one set of credentials. Code that can reach the metadata endpoint can use the execution
  role. A microVM per session is a boundary between customers' agents, not between a customer's
  agent and the code the agent was asked to run.
- An instance holds several agents on one filesystem; the platform, not AWS, decides which user
  an agent works for.

Both are the cases the sandbox layer exists for: model-written code must not read the agent's
credentials, the other agents' files on a shared instance, or the role behind the host.

## Where the sandbox sits

```text
tenant -> Core (owner-scoped, other contexts)
            |
            v
   agent runtime  ---- short-lived: Firecracker microVM per session (<= 8 h)
                  ---- long-lived:  EC2 instance, several agents (<= 14 d)
            |
            v   WebSocket (unchanged protocol)
   sandbox service  --  SandboxRuntime.launch()   <- the seam of this change
            |
            v
   one disposable sandbox per execution: gVisor today (Kata or Firecracker later, where KVM exists)
            |
            v
   model-written Python: no credentials, no network, private scratch, its own workspace only
```

1. **The sandbox is the inner boundary, inside whichever agent runtime hosts the service.** The
   microVM or instance bounds the session; the sandbox bounds the code. The layers add up; neither
   replaces the other. gVisor needs no KVM, so it runs inside a Firecracker microVM guest (the
   benchmark machine of [benchmarks.md](benchmarks.md) is one) and inside an instance alike.
2. **No network inside the sandbox** (INV-SBX-03, `runsc --network=none`) closes the route to the
   metadata endpoint; no environment inheritance (INV-SBX-01) keeps the agent's secrets out; the
   per-execution workspace and private scratch keep one execution's files from another's, on a
   shared instance as in a single-session microVM.
3. **Short-lived tier.** A session is one microVM, so the platform already gets a disposable boundary
   per session. Within a session many executions run; PI-14 gives each its own sandbox so that one
   program's leftovers do not survive into the next, and a run's workspace is kept for the run on
   purpose.
4. **Long-lived tier.** An instance that lives for days is the case where an execution that does not
   end, or leaves state, matters most: the limits (INV-SBX-05, INV-SBX-06), the disposal
   (INV-SBX-07) and the sweepers keep the instance usable for the agents that share it. Because
   several agents share the filesystem and AgentCore does not map sessions to users, Core's
   owner-scoping and the sandbox's per-owner workspaces are the only things that do.
5. **Erasure and idle detection.** The erasure drain accepts only a sandbox container whose process
   table is exactly the supervisor and its worker (`namespace_idle`). gVisor's processes are
   children of the worker and end with the execution, so an idle service still looks idle; a stuck
   one makes erasure refuse (fail closed), and the cleanup of PI-14 (`runsc delete --force`) is what
   clears it.

## Build or buy

| Option | Boundary | What it costs the platform |
|---|---|---|
| **gVisor in the sandbox service** (this change, the default) | a user-space kernel per execution | running and patching `runsc`; about 2.4 times the CPU of the same programs ([cost-model.md](cost-model.md)); no new cloud dependency |
| A microVM `SandboxRuntime` (Kata, Firecracker) | a guest kernel per execution | KVM on every host (bare metal or nested virtualization), a way to build and ship guest images; unmeasured here (T020) |
| AgentCore Code Interpreter or Lambda MicroVMs behind the same seam | an AWS-run microVM | a remote runtime that streams output and moves files through the platform's file infrastructure; per-use price instead of capacity; a dependency on one cloud. The story's constraints (reuse the file infrastructure, avoid unnecessary infrastructure dependencies) point against it for now |

The seam is deliberately the place where any of them would plug in: a runtime that returns a
process-like handle with a stream and a cleanup. A remote runtime would need an adapter for output
streaming and file synchronisation; that is more work than a local runtime and is not started.

## Open

- Can `runsc` run inside the managed AgentCore Runtime container (user namespaces, privileges)? Not
  checked; it decides whether the sandbox service can live inside a managed microVM or needs its
  own hosts. The measured result that systrap works in a Firecracker guest says the technology is
  compatible, not that the managed container allows it.
- What the platform's long-lived tier will actually run (one agent per instance or several) decides
  how much the shared-filesystem point matters.
- The measurements of T020 (KVM-based options) are needed before a microVM `SandboxRuntime` is
  chosen over gVisor for the long-lived tier.
