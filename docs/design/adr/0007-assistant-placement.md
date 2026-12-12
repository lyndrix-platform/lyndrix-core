# ADR-0007: Assistant placement – control plane on every instance, runs from a DB queue

> Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.

**Status:** accepted (supervisor decision within design revision 2); amended in revision 3 (direct runtime)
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
* Bridge sessions and approvals live in memory today; a runner restart relies on SDK `resume`. SDK
  transcripts are local files under the CLI's config directory and a resume needs the file on the same
  machine ("Work with sessions", Agent SDK documentation); the plugin keeps them on a home volume of the
  runner host (`app/logic/runner.py`, `HOME_VOLUME`). Docker volumes exist on one host.
* Every bus emit is logged at INFO with its payload on every instance unless the topic is on the noise list
  (core `app/core/bus.py`), and cluster events are rows in `cluster_events`; per-delta events would multiply
  both.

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
   *Consequences:* reuses the pattern and vocabulary of the IaC Orchestrator;
   execution stays where Docker is; all state moves to the shared DB.

## Decision

Option 3.

* `placement="any"`. Conversations, approvals, secret requests, the MCP broker, voice session broker,
  OpenAI-compatible endpoint, schedules and gateways run on every instance from the shared DB; schedules and
  bot connections run under cluster leases.
* Runs are rows in `ai_runs`, claimed with a single conditional `UPDATE` by `runner`-role instances, fenced
  by `claim_token` + `owner_incarnation`, heartbeated on the DB clock. Runner inserts use
  `INSERT … SELECT … WHERE EXISTS (SELECT 1 FROM ai_runs WHERE id=? AND claim_token=?)`.
* Run events are persisted in `ai_run_events`. Clients are fed by polling that table (250–500 ms) only
  while a client is connected. Cluster events are sent only for status changes and carry ids only; `ai:`
  wake topics are on the bus noise list.
* The tool broker for a run runs in the process of the runner worker that owns the run, because it calls
  routes in process. A target plugin pinned elsewhere answers 503 `remote`; the broker fails closed
  ("tool unavailable on this instance").
* An orphan sweep under the lease `ai_assistant:orphan_sweep` marks runs of dead runners `interrupted`
  (resumable); in-flight tool calls are marked `outcome_unknown` and never re-executed automatically.
* Approvals are persisted in `ai_approvals` (kinds `tool` and `builtin`) and bound to a hash that includes
  the run; only the run they were granted to can consume them.
* **Transcripts** are stored through the SDK's session-store adapter in `ai_run_transcripts` (written by the
  worker), so a run without a workspace, or a chat segment, resumes on any runner. **Workspaces are
  host-bound in v1** (`ai_workspaces.runner_host`, claims filter on it): a workspace run resumes only on the
  host that holds the workspace volume. **Fallback** if the I3c verification of the adapter fails: host
  affinity for every run (a run resumes only on the host that holds its transcript).
* While no runner is alive the plugin reports `degraded`; runs stay queued.
* Delivered in three steps (I3a identity and broker on the existing runner, I3b this placement with run
  queue, approvals and DB streaming, I3c per-run containers and transcript store);
  [assistant-platform.md, section 13](../assistant-platform.md).

**Direct runtime (amended in revision 3, [ADR-0013](0013-voice-on-the-phone.md)).** Voice turns of the phone run on
the direct runtime, which is part of the control plane and therefore runs on **any** instance, not only on runner
instances: the instance that receives the turn inserts an `ai_runs` row with `runtime = 'direct'` already claimed by
itself, drives the model loop in process within its limits (`direct_max_tool_calls`, `max_turns`, timeouts,
`direct_max_concurrent` per instance), calls tools through the broker in the same process and writes run events to
`ai_run_events`, so a client reconnects to any instance. It runs no code and needs no container. If the instance
dies, the orphan sweep marks the turn `interrupted` (a tool call in flight `outcome_unknown`) and the user repeats it;
an approval created by a direct turn is executed on the instance that records the decision, which re-claims the run
there ([assistant-platform.md §4.7](../assistant-platform.md#47-direct-runtime)).

## Consequences

* Positive: runner loss pauses runs, never the chat API; approvals survive a restart of every instance; a
  client whose streaming instance dies continues on another instance.
* Positive: a second runner adds capacity for new workspaces and for chats without a workspace. It does not
  take over existing workspaces of another host.
* Positive: same operational model as the orchestrator (one mental model for operators).
* Negative: losing a runner host loses the uncommitted files of its workspaces and makes them unavailable
  until the host returns or an admin re-homes them (fresh checkout); conversations, tasks and transcripts
  survive in the DB.
* Negative: streaming goes through the DB (coalesced deltas, polling while a client listens); more write
  load than in-memory SSE. Deltas are purged after the final message exists. A load test with N concurrent
  runs is part of the HA bench.
* Negative: DDL and migrations of new tables must be idempotent under the bootstrap advisory lock.

## Security notes

* All state transitions (claim, cancel, approval decision and consumption, schedule firing) are single
  conditional `UPDATE`s with rowcount checks, retried on MariaDB 1020/1205/1213; no per-instance caches.
* Bus events carry ids only (`ai:run_queued`, `ai:run_cancel_requested`, run status changes); no content
  on the bus or in `cluster_events`.
* A fenced runner stops its containers and writes nothing more.

## Revisit triggers

* The runner role moves into Kubernetes (then ADR-0008's second backend applies; placement stays).
* DB write load from run events becomes a bottleneck (then an event store or log driver).
* The session-store adapter fails the I3c verification (then host affinity for runs, as stated above).
* Workspace content becomes reproducible from git and DB artifacts alone (then workspaces can move between
  hosts).

## Links

* [assistant-platform.md, sections 4.1 and 4.2](../assistant-platform.md) · [ADR-0008](0008-execution-backend.md)
* [security-model.md, section 6](../security-model.md) (cluster-safe state transitions)
* Architecture review finding A-B1 and owner question 3; security review H10, sec-M3. Review 2: A2-B2,
  A2-B3, A2-M6, A2-m8, A2-m12, wrong claims 4 and 13.
* "Persist sessions to external storage" (Agent SDK documentation): session-store adapter (`append`,
  `load`); resume on another host from a matching working directory; mirror writes are best-effort.
