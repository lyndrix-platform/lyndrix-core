# ADR-0007: Assistant placement – control plane on every instance, runs from a DB queue

> Design proposal, revision 2. Reviewed, not implemented.

**Status:** accepted (supervisor decision within design revision 2)
**Date:** 2026-12-12

## Context

* The AI-Assistant plugin is `placement="pinned:runner"` (plugin `entrypoint.py`) and holds the lease
  `ai_assistant:runner` to run one long-lived runner container (`app/logic/runner.py`).
* On every instance without the `runner` role the core mounts a stub that answers 503 with
  `X-Plugin-Runtime: {"phase": "remote"}` on every path (core `app/core/api/router_registry.py`,
  `_remote_router`). Conversations, approvals and any voice, gateway or OpenAI-compatible endpoint would
  therefore depend on one host.
* The runner role means "instance with the Docker socket" (core `docs/ha/architecture.md`, roles table);
  Kubernetes core pods carry no `runner` role (`docs/ha/kubernetes/manifests.md`).
* The IaC Orchestrator solved the same problem in 1.4: `placement="any"`, the control plane (API, UI data,
  webhooks, job queue, logs) on every instance from the shared DB, and only `runner`-role instances claim
  and execute jobs (orchestrator `entrypoint.py`; `app/controller/queue.py`; core
  `docs/ha/building-blocks/plugins.md`, placement table). Lost runners are handled by an orphan sweep
  under a lease with fencing (`app/controller/orphan_sweep.py`).
* The core offers `ctx.on_lease`, `ctx.lease`, fencing tokens (`ctx.lease_token`, API 1.14),
  `ctx.instance_state`, `ctx.incarnation` and roles (core `app/core/components/plugins/logic/context.py`).
* Bridge sessions and approvals live in memory today; a runner restart relies on SDK `resume`.

## Options considered

1. **Stay pinned to the runner.**
   *Consequences:* no change; the whole chat product, voice brain and gateways have a single point of
   failure; any load-balancer route must target one host; approvals keep living in memory.
2. **Move everything into cluster pods** (the agent loop and sandboxes as Kubernetes workloads created by
   the plugin).
   *Consequences:* needs a Kubernetes client and pod-create rights for the core process, which every
   in-process plugin would inherit; the runner role is a Docker host today, so this also needs a new
   credential and network path; large step before any value.
3. **Control plane `any` + DB run queue claimed by `runner`-role instances (chosen).**
   *Consequences:* reuses a pattern and vocabulary that already runs in production in this cluster;
   execution stays where Docker is; all state moves to the shared DB.

## Decision

Option 3.

* `placement="any"`. Conversations, approvals, secret requests, tool broker, voice session broker,
  OpenAI-compatible endpoint, schedules and gateways run on every instance from the shared DB; schedules and
  bot connections run under cluster leases.
* Runs are rows in `ai_runs`, claimed with a single conditional `UPDATE` by `runner`-role instances, fenced
  by `claim_token` + `owner_incarnation`, heartbeated on the DB clock. Run events are persisted in
  `ai_run_events` so any instance can stream them.
* An orphan sweep under the lease `ai_assistant:orphan_sweep` marks runs of dead runners `interrupted`
  (resumable); in-flight tool calls are marked `outcome_unknown` and never re-executed automatically.
* Approvals are persisted and bound to a hash; a run waiting for one can be resumed on another runner.
* While no runner is alive the plugin reports `degraded`; runs stay queued.

## Consequences

* Positive: runner loss pauses runs, never the chat API; approvals survive restarts; a second runner adds
  capacity without configuration.
* Positive: same operational model as the orchestrator (one mental model for operators).
* Negative: streaming goes through the DB (coalesced deltas, content-free wake events, polling fallback);
  more write load than in-memory SSE. Deltas are purged after the final message exists.
* Negative: DDL and migrations of new tables must be idempotent under the bootstrap advisory lock.

## Security notes

* All state transitions (claim, cancel, approval decision and consumption, schedule firing) are single
  conditional `UPDATE`s with rowcount checks, retried on MariaDB 1020/1205/1213; no per-instance caches.
* Bus events carry ids only (`ai:run_queued`, `ai:run_events`, `ai:run_cancel_requested`); no content on
  the bus or in `cluster_events`.
* A fenced runner stops its containers and writes nothing more.

## Revisit triggers

* The runner role moves into Kubernetes (then ADR-0008's second backend applies; placement stays).
* DB write load from run events becomes a bottleneck (then an event store or log driver).

## Links

* [assistant-platform.md, sections 4.1 and 4.2](../assistant-platform.md) · [ADR-0008](0008-execution-backend.md)
* [security-model.md, section 6](../security-model.md) (cluster-safe state transitions)
* Architecture review finding A-B1 and owner question 3; security review H10, sec-M3.
