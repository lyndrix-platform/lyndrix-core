# ADR-0008: One execution backend – containers on the runner's Docker host first

> Design proposal, revision 2. Reviewed, not implemented.

**Status:** accepted (supervisor decision within design revision 2)
**Date:** 2026-12-12

## Context

* Today one long-lived container per Docker host runs every session of every user, with one shared
  workspace mounted at `/workspace` and the Claude credential and the Lyndrix key in every process
  environment (AI-Assistant plugin `app/logic/runner.py`, `app/logic/workspace.py`, `runner/README.md`).
* The plugin creates it through the core socket manager (core `app/core/components/sockets/`, Docker
  provider `spawn_runner`; `docs/core-components/sockets.md`). The runner role is the instance with the
  Docker socket (core `docs/ha/architecture.md`); Kubernetes core pods have no `runner` role
  (`docs/ha/kubernetes/manifests.md`).
* Neither the core nor the plugin contains a Kubernetes client (no `kubernetes` import in either repo).
  Creating pods from the core would require pod-create rights for the core process, which every in-process
  plugin would inherit (security review C5).
* Revision 1 listed three environment providers (development host, Coder, cluster sandboxes) next to the
  existing runner and upstream workers: five substrates without a decision (architecture review A-B1).
* Coder: verified by the supervisor as running (server and database) with no workspaces and no OIDC
  configuration in its manifests; templates are not in the repository.
* The built-in `spawn_runner` passes env vars, mounts and one network, always pulls, and sets no resource
  limits or security options (limits are applied afterwards with `docker update` by the plugin).

## Options considered

1. **Several providers at once (revision 1)**: development host, Coder and cluster sandboxes behind an
   `Environment` interface.
   *Consequences:* three integrations, three isolation models, three credential paths before the first one
   works; the development host has no isolation; Coder's state was unknown; cluster sandboxes need pod
   rights.
2. **Kubernetes jobs first.**
   *Consequences:* good isolation primitives (pod security, network policy, quotas), but the runner role is
   not in the cluster, the core has no client, and the safe form needs a separate provisioning controller;
   largest effort before value.
3. **Docker on the runner host first, behind one interface (chosen).**
   *Consequences:* builds on the socket manager and the image pipeline that exist; isolation from container
   options, an internal network and an egress proxy; Kubernetes and Coder stay possible later.

## Decision

Option 3.

* One `ExecutionBackend` interface (`info`, `ensure_volume`, `delete_volume`, `start`, `attach`, `stop`,
  `status`, `list_active`, `collect`) with one implementation: per-run containers on the runner's Docker
  host through the core socket manager.
* Workload types `chat`, `task`, `coding` (and, should ADR-0009 ever choose it, an upstream worker) are
  kinds on this backend, not substrates.
* Per-run container, per-workspace volume, image by digest, read-only root, all capabilities dropped,
  `no-new-privileges`, non-root uid, limits at create, internal network.
* **No Lyndrix credential and no undisclosed secret inside.** Model and git credentials are added by an
  egress proxy outside the agent container; default-deny egress with a per-profile and per-workspace
  allow-list; spend caps enforced there.
* The core never gets pod-create rights.
* The development host is an owner-only environment for coding runs (dedicated unix user without
  sudo/docker, forced-command key with `from=`), never for workspaces with other members or gateway channels.

## Consequences

* Positive: one isolation model to build, test and operate; per-user and per-run separation replaces the
  shared trust domain; the backend interface keeps later backends additive.
* Negative: execution capacity is bound to Docker hosts with the `runner` role.
* Negative: container hardening options and network/volume operations are not offered by the built-in
  socket provider; I3 settles an additive extension of the built-in provider or a plugin-registered
  provider (`socket:provider:register`), without a core API bump.

## Security notes

* Container options are the isolation boundary between runs; the egress proxy is the boundary to the
  outside. The proxy holds credentials and must not be reachable from the agent network except on its
  proxy port.
* Preconditions for Coder as a backend: OIDC login, reviewed templates (no privileged containers, no
  Docker-in-Docker), per-user Coder accounts, a plugin token limited to template-scoped workspace creation,
  a named owner (D-12).
* Preconditions for Kubernetes jobs: runner role in the cluster; a separate provisioning controller with its
  own service account; target namespace with restricted pod security, resource quota, default-deny network
  policy (egress only to the proxy), no service-account token mounted.

## Revisit triggers

* The runner role moves into the cluster → Kubernetes jobs as second backend.
* Coder is in active use and meets the preconditions → third backend.
* A Docker host's capacity is not enough for concurrent runs.

## Links

* [assistant-platform.md, sections 4.3, 4.4 and 8.4](../assistant-platform.md) · [ADR-0007](0007-assistant-placement.md)
  · [ADR-0006](0006-secret-references-and-broker.md)
* [security-model.md](../security-model.md) (sections 1, 3, 10, 11)
* "Other LLM gateways" (Claude Code documentation): Claude Code pointed at a gateway base URL with the
  provider key kept server-side; basis for the model route of the egress proxy. Open verification item for
  I3: proxy product and client settings for model and git routes.
* Security review C5, H10, W9; architecture review A-B1, owner question 4.
