# jiushu-governance

[中文](README.md) | English

> **Nine Pivots Governance Runtime** — a pure-stdlib governance runtime for autonomous agent evolution: admission gates, live monitoring, final verdict, hash-chained ledgers, and checkpoint-resume for long tasks. Zero third-party dependencies, Python >= 3.7.

A governance runtime for autonomous agent evolution, implemented purely on the Python standard library: it lets an agent run its "evolution drills" while staying stoppable — every step passes a gate, leaves a ledger trail, and can resume from a checkpoint.

No third-party dependencies; runs on Python >= 3.7.

## What problem this solves

The two biggest fears in autonomous agent evolution (auto-generating tasks, auto-executing, auto-promoting) are: **it runs away and nothing stops it**, and **it crashes and nothing can pick up where it left off**. Nine Pivots turns both into part of the process:

- **Before the run**: the L1 admission gate reviews the task; no promotion without a stable baseline (L3 final review);
- **During the run**: the L2 monitoring gate watches outputs, freezes on any violation, and frozen components self-heal before returning to service (Nuwa self-healing);
- **After the run**: artifacts are locked into a hash chain (Merkle ledger), criteria verified, replay fingerprints compared, and five ledgers chain-verified — only then does a result count;
- **On interruption**: long-task mode checkpoints step by step and resumes from the breakpoint without re-running completed steps.

## Components

| File | Role |
|---|---|
| `九枢载道.py` | Charter: the nine pivots, formations, and the history ledger |
| `九枢执闸.py` | Formation: binds each of the nine pivots to a real gate |
| `AxiomGateL1准入闸.py` | L1 admission: screens every task at the door |
| `AxiomGateL2过程监控闸.py` | L2 monitoring: freezes on policy-violating output |
| `AxiomGateL3终审闸.py` | L3 final review: decides promotion against the stable baseline |
| `AxiomGateLite裁决内核.py` | Unified verdict kernel (with Nuwa self-healing) |
| `玄圭试点.py` | Lock-archive: writes artifacts into a Merkle-chain repository of record |
| `memory-machine/` | Memory machine: event-stream record + snapshot reconciliation + replay |
| `九枢一期试点.py` | Evidence-chain acceptance engine (thin orchestrator) |
| `九枢二期编排.py` | Dispatch with executor isolation (forked child processes) |
| `九枢长任务.py` | **Long-task mode: async dispatch / checkpoint resume / queryable progress** |

## Quick start

```bash
# Long-task self-test (all 7 checks passing means deployment-ready)
python3 九枢长任务.py selftest

# Dispatch a built-in slow artifact (production run)
python3 九枢长任务.py submit prod

# Query progress
python3 九枢长任务.py status

# Resume after interruption
python3 九枢长任务.py resume <task_id> [--force]
```

Other components each ship their own self-test:

```bash
python3 九枢载道.py selftest
python3 九枢执闸.py smoke
python3 玄圭试点.py selftest
python3 九枢一期试点.py selftest
python3 九枢二期编排.py selftest
```

## Long-task mode

`九枢长任务.py` completes three things for long-running jobs:

1. **Async dispatch**: `submit()` writes the ledger entry and returns a task id immediately; a worker child process (fork + setsid) runs independently and locks its acceptance report back into the ledger when done;
2. **Checkpoint resume**: the seven-step flow (admission → execution → lock-archive → verdict → final review → criteria → verify) checkpoints every step; `resume()` continues from the last completed step without re-running it (appends to the trail, never overwrites);
3. **Queryable progress**: `status()` reports progress (n/7), current step, elapsed time and artifact refs; a worker that misses its heartbeat is honestly marked interrupted, never silently.

A custom task is a Python file exposing a `TASK` dict (see `tasks/task_example.py`):

```bash
python3 九枢长任务.py submit tasks/task_example.py
```

### Honest boundaries

- Checkpoint granularity is the step: an execution step cannot resume mid-way, only re-run whole (retries are never silent and always leave a trail);
- Single-worker serial execution is recommended (the ledger layer does not schedule multiple workers); since v0.1.1 the shared record (Merkle lock-archive chain) and checkpoints both use cross-process file locks, and lock-archiving is idempotent by content hash (checkpoint re-runs create no duplicate locks); since v0.1.2 every resume path (including forced) checks whether the old worker is alive (zombie state counts as exited) and refuses to resume while a live worker holds the task;
- `test_fail_after_step` in a task definition is a self-test hook only (simulates being killed mid-run); disabled for production artifacts;
- The Merkle chain is a shared record of truth: records produced by self-tests enter the same chain — this is by design, not a defect.

## Version history

- **v0.1.7 (2026-12-03)**: Fixed a fail-open breach where NaN sentinel scores bypassed threshold comparison (same family in two gates) — the L3 final-review gate `review()` only ran `float()` on scores, and NaN compares False against every threshold: a risk score of NaN passed straight into the pool and could even be promoted as a new baseline, poisoning all later verdicts (a safety collapse to 0.30/0.10 also passed, disabling the one-vote-veto rule entirely); NaN survives a standard JSON round-trip, so it could be delivered remotely. The L2 monitoring gate's `float(NaN)` bypassed the 0.1.4 type-validity defense, treating a NaN alignment score as on-target, and a NaN from an external risk model poisoned the window mean, permanently disabling window freezing. Fix: L3 gained `_coerce_score()` (must be a finite value in [0,1]; bool/string/NaN/Inf/out-of-range all raise `ScoreValueError`), Baseline construction validates, and review rejects fail-closed with a ledger entry (invalid scores are REJECTed on the trail, never enter the pool, never promote); L2 alignment telemetry and risk-model scores gained isfinite + [0,1] range checks, freezing at the ceiling on any invalid value. Also closed a 0.1.5 leftover: the phase-2 orchestrator selftest injected `JIUSHU_STATE_ROOT` after component import, so the memory machine's shared event-stream path was already fixed and self-test events kept landing in the repo `events/` with assertions guaranteed red from the second run — the isolation block moved before import, 14/14 green on re-run, shared event-stream checksum unchanged. 7 new regression cases; unittest 38 tests + all-component self-tests + three-gate smoke all green.
- **v0.1.6 (2026-12-02)**: Fixed a bare-crash zero-trace breach in the worker — the `_worker` step loop had `except Exception: os._exit(1)` with a comment claiming "fail_loud has already logged", but each step only called fail_loud for specific exception types: a bare raise from criteria verification (`c["check"]`, e.g. ValueError), monitor-freeze trace spill from criteria, unexpected lock-archive/replay failures and other uncaught types exited directly, leaving the task traceless in RUNNING until the 600s heartbeat deadline mislabeled it "worker lost contact" — and a freeze is precisely the event that most needs a trail (declaration-vs-implementation mismatch family). Fix: an outer-loop backstop calls fail_loud for any un-logged exception (event-stream `fail:<step>` + ledger FAILED with error) before exiting; already-FAILED tasks are not logged twice. Long-task selftest gained 1 case (bare-crash injection in criteria verification), 10/10 green; unittest 31 tests + Xuangui 14/14 + three-gate smoke all green.
- **v0.1.5 (2026-12-02)**: Self-test isolation — Xuangui/long-task selftests originally read and wrote the repo's shared runtime state (`state/xuangui`, `九枢执政/`, event stream `events/`, `memory.db`, pilot ledger), so long-lived clones accumulated runtime residue across shifts and polluted assertions (orphan-leaf counts, concurrent ledger numbering, false reds). Added a `JIUSHU_STATE_ROOT` environment variable: each selftest entry point injects an isolated temp directory, runtime state is redirected wholesale, and production paths stay unchanged; on a polluted clone, Xuangui measured 14/14 and long-task 9/9 (12/14 and 8/9 before the fix) with zero writes to shared runtime state (memory.db checksum unchanged). unittest 31 tests + CI matrix four-module self-tests + four-gate direct runs all green.
- **v0.1.4 (2026-12-02)**: Fixed a fail-open breach in the L2 monitoring gate's alignment telemetry — `_batch_risk()` silently treated a missing `alignment_score` as a full baseline score, so a training side that stopped reporting alignment scores (fault or tampering) would never trigger a drift alert, contradicting the fail-closed design everywhere else (heartbeat expiry means PAUSE); invalid values also raised exceptions and blinded the monitor. Fix: missing and invalid values both hit "alignment telemetry missing/invalid, fail-closed ceiling" with risk=1.0 freeze instead of raising; the module docstring's loss-of-contact section states this (from v1.1). 3 new regression cases; unittest 31 tests + three-gate smoke all green. Note: Xuangui/long-task selftests failed in persistent clones polluted by historical runtime state (self-tests not isolated, reading shared state); clean clones passed 14/14 and 9/9 — self-test isolation deferred to the next shift.
- **v0.1.3 (2026-12-02)**: Fixed a falsified `resumed` field in acceptance reports — the original `resumed = steps_done < len(STEPS)` is always true at the `verify` step (at most 6/7 done), so even uninterrupted tasks claimed "resumed" in their reports and locked the falsified value into the Merkle hash chain (declaration-vs-implementation mismatch). Fix: the worker checks the real resume flag at startup — `resumed_flag=True` is set and persisted only when the checkpoint already contains completed steps, and the report reads that flag directly; checkpoints without the key fall back to `False`. Also added: task-file whitelist loading (H-1; paths outside the whitelist are rejected fail-closed before any module executes, including symlink escapes). Regression 28 tests + Xuangui selftest 14/14 + long-task selftest 9/9 all green.
- **v0.1.2 (2026-11-26)**: Post-release red/blue self-attack (zheng-fan-he) found and fixed four defects — ① P0: the long-task ledger lock sat on a file repeatedly replaced by `os.replace`, so the lock split with the inode under concurrency and critical sections overlapped; combined with a shared `.tmp` path this corrupted the ledger (two JSON fragments concatenated, proven by concurrent submissions); now uses a dedicated never-replaced lock file + in-lock numbering + unique temp file names; ② P1: worker-liveness checks were only on the `--force` path, so a false interruption followed by a normal resume dispatched two workers (doubled execution trails, proven); extended to all resume paths, plus worker self-registration of its pid to cover the parent-registration gap; ③ P1: submission numbering read count+1 outside the lock, so concurrent submissions collided; numbering moved inside the lock; ④ P2: the Xuangui rollback window covered only the audit segment, so a failure between appending to the confirmation chain and writing the receipt left an orphan leaf ("leaf without lock") that verification was blind to (proven: 1 leaf 0 locks still reported all green); the rollback window now spans copy→confirm→receipt→audit, and `verify()` gained a leaf↔lock one-to-one check (`orphan_leaves` field). Also fixed: admission rejection reasons now read `reasons_denied` (previously read `reason`, always empty — a provenance break). Xuangui selftest 14/14, long-task selftest 9/9 (including new regressions: concurrent registration, live-worker resume refusal, orphan-leaf detection).
- **v0.1.1 (2026-11-26)**: Review-driven fixes — ① the Xuangui shared record gained a cross-process file lock + on-disk asset-number recomputation, so concurrent writes from two processes no longer collide or overwrite; ② `verify()` gained per-asset hash verification, exposing overwrite/loss/tampering (v1.0 was blind to overwrites); ③ lock-archiving is idempotent by content hash, so checkpoint re-runs create no duplicate locks; ④ a half-failed lock-archive rolls back fully (Merkle leaf popped, copy deleted) with no orphan leaves; ⑤ checkpoints gained a cross-process write lock, and forced resumes verify the old worker's liveness. Xuangui selftest 11/11, long-task selftest 7/7.

## Design discipline

- **Retries are never silent**: failures and retries always leave a trail, append-only;
- **Contract conflicts fail loudly**: evidence references that violate the contract are rejected, not downgraded for compatibility;
- **No verdict without evidence**: criteria missing evidence raise errors instead of being skipped;
- **Replay verification**: before a report leaves the system, its trail fingerprint must match the event-stream replay fingerprint.
- **Tamper-evidence caveat (unified statement): this chain detects local or single-point tampering; an attacker holding the full record can rewrite it wholesale and recompute valid hashes — the chain-head hash must be stored out-of-band (or signed) to resist full rewrite.**

## MCP service shell

`mcp_server.py` exposes the long-task capabilities and the memory machine as MCP tools,
callable by any MCP client (Claude, Cursor, etc.) over stdio.
The runtime itself is zero-dependency pure stdlib; the service shell only adds the `mcp` package (`pip install mcp`).

| Tool | What it does |
|---|---|
| `selftest()` | Run the full self-test (9 checks) and return per-item results |
| `task_submit(source)` | Async-dispatch a long task ('prod' built-in or a task file path); returns the task id immediately |
| `task_status(task_id)` | Query progress (n/7), current step, elapsed time, asset refs and errors |
| `task_resume(task_id, force)` | Resume from the last checkpoint; completed steps are never re-run |
| `memory_events(since_ts, until_ts)` | Read the event stream (read-only) — the source of truth |
| `memory_replay(at_ts)` | Replay events up to a timestamp into a state snapshot (read-only) |
| `memory_snapshot()` | Latest state fingerprint + retention report (read-only) |

Client configuration (stdio):

```json
{
  "mcpServers": {
    "jiushu-governance": {
      "command": "python3",
      "args": ["-m", "mcp_server"],
      "env": {
        "JIUSHU_HOME": "/full/path/to/jiushu-governance"
      }
    }
  }
}
```

Safety boundary: only task dispatch/query/resume and read-only memory operations
are exposed. No ledger deletion, overwrite, or gate bypass is available through MCP.

## Naming-as-architecture

"Nine Pivots" — nine load-bearing columns holding up the governance hall. The name is the architecture: governance is not a wall but columns that each carry their own load; remove one and the hall tilts:

| Principle | Where it lands in the repo |
|---|---|
| Nine pivots = nine columns; gates layered, each with its own duty | Three columns raise the hall: L1 admission / L2 monitoring / L3 final review |
| Verdicts are chained: every verdict lands in a hash ledger — never lost, verifiable, tampering visible | `AxiomGateLite裁决内核.HashLedger` chained ledger + `verify()` |
| Verdict standards don't belong to the caller: shipping your own threshold is a protocol violation; the kernel only accepts frozen config | `DecisionRequest` protocol rejection + read-only `KernelConfig` |
| No verdict without evidence: every final-review conclusion must carry evidence references | `九枢一期试点.adjudicate` fails loudly on missing evidence |
| Breakpoints are resumable: long tasks checkpoint step by step; loss of contact is honestly marked, never silent | `九枢长任务.Checkpoint` + `reap_stale` + `resume` |
| Tokens resist forgery: HMAC-issued; expiry and tampering are both detected | `AxiomGateL1准入闸.issue_token/verify_token` |
| Regression iron rule: after any change, historical cases must all pass | `tests/test_jiushu_governance.py` 21 cases across five domains + `tests/regression.md` |

## License

Dual-licensed: AGPL-3.0 (default) or a commercial license for closed-source use — see [DUAL-LICENSE.md](DUAL-LICENSE.md).

<!-- ECOSYSTEM:START -->
---
**Ecosystem**: This work belongs to the [Yuanshu tool shelf](https://github.com/tanbopiao) (21 MCP servers, auto-aggregated).
Sibling works: [tanze](https://github.com/tanbopiao/tanze) (deep research) · [pialuo](https://github.com/tanbopiao/pialuo) (web extraction) · [wengu](https://github.com/tanbopiao/wengu) (cross-session memory) · [jiwei](https://github.com/tanbopiao/jiwei) (pixel effects) · [constraint-runtime](https://github.com/tanbopiao/constraint-runtime) (constraint governance) · [agent-eval-engine](https://github.com/tanbopiao/agent-eval-engine) (verifiable evaluation) · [all works](https://github.com/tanbopiao)
<!-- ECOSYSTEM:END -->

<!-- PORTAL:START (auto portal links, do not remove) -->

---

<p align="center">🧩 <a href="https://www.modelscope.cn/profile/zongyuanroot">ModelScope profile</a></p>
<!-- PORTAL:END -->
