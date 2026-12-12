# ADR-0008: One execution backend – containers on the runner's Docker host first

> Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.

**Status:** accepted (supervisor decision within design revision 2; revised in 2.2); amended in revision 3 (backend contract, conformance suite, engine-neutral `RunSpec`, `ModelProvider` at the proxy; owner decisions D-20, D-23)
**Date:** 2026-12-12

## Context

* Today one long-lived container per Docker host runs every session of every user, with one shared
  workspace mounted at `/workspace` and the Claude credential and the Lyndrix key in every process
  environment (AI-Assistant plugin `app/logic/runner.py`, `app/logic/workspace.py`, `runner/README.md`).
  The in-container bridge shares one uid with every agent process (`runner/Dockerfile`,
  `runner/bridge/hardening.py`) and one bridge token serves the whole runner.
* The plugin creates it through the core socket manager (core `app/core/components/sockets/`, Docker
  provider `spawn_runner`; `docs/core-components/sockets.md`). The runner role is the instance with the
  Docker socket (core `docs/ha/architecture.md`); Kubernetes core pods have no `runner` role
  (`docs/ha/kubernetes/manifests.md`).
* Neither the core nor the plugin contains a Kubernetes client (no `kubernetes` import in either repo).
  Creating pods from the core would require pod-create rights for the core process, which every in-process
  plugin would inherit (security review C5).
* Revision 1 listed three environment providers (development host, Coder, cluster sandboxes) next to the
  existing runner and upstream workers: five substrates without a decision (architecture review A-B1).
* Coder is not in use; preconditions are listed below.
* The built-in `spawn_runner` passes env vars on the command line, mounts and one network, and sets no
  resource limits or security options (limits are applied afterwards with `docker update` by the plugin).
* SDK transcripts are local files under the CLI's config directory; a session-store adapter can mirror them
  to external storage ("Work with sessions", "Persist sessions to external storage", Agent SDK
  documentation).
* The CLI needs a credential variable of its own even with a gateway base URL ("Connect Claude Code to an
  LLM gateway"); the web-fetch tool sends the requested host name to the provider API regardless of the base
  URL ("Data usage"); environment switches disable non-essential traffic, updates, telemetry and error
  reporting ("Environment variables").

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
   options, a per-run network and an egress proxy; Kubernetes and Coder stay possible later.

## Decision

Option 3.

* One `ExecutionBackend` interface (`info`, `ensure_volume`, `delete_volume`, `start`, `attach`, `stop`,
  `status`, `list_active`, `collect`) with one implementation: per-run containers on the runner's Docker
  host through the core socket manager.
* Workload types `chat`, `task`, `coding` (and, should ADR-0009 ever choose it, an upstream worker) are
  kinds on this backend, not substrates.
* Per-run container, image pre-pulled by digest (no pull per run), read-only root, all capabilities
  dropped, `no-new-privileges`, non-root uid, limits at create, a per-run internal network (or
  inter-container traffic disabled with only the proxy port reachable), env values through an env file on
  tmpfs or the Docker API, never on a command line.
* **Volumes.** A workspace volume is a cache of git checkouts plus scratch files and is **host-bound in
  v1** (`ai_workspaces.runner_host`; claims filter on it). A chat without a workspace gets an ephemeral
  volume deleted at run end. SDK transcripts are on neither: the config directory is on tmpfs and the
  transcript is stored through the session-store adapter in the plugin DB (ADR-0007).
* **Chat run** = one conversation segment: it ends after an idle timeout (default 5 min) or the turn cap;
  the next message starts a new container from the transcript store. Target: warm start ≤ 3 s plus model
  latency; cold start ≤ N s, N measured in I3c.
* **One trust zone per container, bridge included.** The runner worker is the boundary: it takes the run id
  from the channel it opened to the container it started, proves the bridge with an HMAC challenge over a
  per-run token (never sends the token), and treats every bridge event as untrusted data. The bridge channel
  runs over the container engine's attach/exec stream or a Unix socket on a per-run tmpfs mount; the bridge
  listens on no network interface, the core never joins an agent network, and the egress proxy is the only peer
  on an agent network. From I3c the bridge runs as PID 1, non-dumpable, and its token file is removed after
  start.
* **Permission mode.** Runs use the SDK's `default` permission mode with explicit allow/deny rules; no mode
  that auto-approves the built-in tools a profile gates (no `bypassPermissions`, no `acceptEdits` where file
  edits are gated). Enforcement of built-in tools inside the container is convenience; the container and
  the egress proxy are the boundary for them.
* **No Lyndrix credential, no model or git credential and no undisclosed secret inside.** Model and git
  credentials are added by an egress proxy outside the agent container; default-deny egress with a
  per-profile and per-workspace allow-list; spend reserved and capped there.
* **Egress proxy rules.** Admin channel is a Unix socket or a network not attached to any agent network;
  values are fetched per request and kept no longer than the request; HTTP is parsed by an existing,
  maintained proxy core (no hand-written parser); read-only root, non-root, seccomp. Hosts are exact
  normalised names (lower case, no trailing dot, IDNA, port 443, no userinfo); no redirects followed on
  credentialed routes; resolution pinned per request and refused for loopback, link-local, private,
  unique-local and cluster ranges and an operator deny-list that always contains the platform's own API,
  secret store, database, push server and container-host addresses (also for CONNECT). Model route: only the
  messages and token-count endpoints, allowed-model list per profile, spend reserved from `max_tokens` plus an
  input estimate (request size ÷ 3 bytes per token, or the token-count endpoint) before forwarding and settled afterwards, a broken stream charged the reservation.
* The core never gets pod-create rights. On runner hosts it does hold the container-engine socket, which is
  root-equivalent on that host; any installed plugin can ask the core to start containers (plugins are
  trusted code).
* The v1 code environment is this container with a workspace volume. The development host, Coder and
  Kubernetes sandboxes are later, each behind preconditions (security notes; D-20).

### Amendment (revision 3): backend contract and conformance

Owner decision D-20: the container host is today's backend, and the backend must stay modular enough to switch to
Kubernetes-native execution or a workspace manager. The `ExecutionBackend` interface stays as it is; three rules
are added.

* **`RunSpec` carries no container-engine-specific field.** It holds `run_id`, `kind`, `image_digest`, `limits`
  (cpu, memory, pids, wall clock), `volume`, `egress` (the proxy address that must be the only way out), `env_file`
  (delivered without a command line), `labels` and `bridge` (`attach` or `unix_socket`). Network names, capability
  lists, security-option strings, mount syntax, namespaces and pod fields live only inside a backend.
* **Contract table** (normative for every backend):

| Guarantee | Container host (v1) | Kubernetes-native (later) | Workspace manager (later) |
|---|---|---|---|
| Volume | engine volume per workspace (host-bound) or ephemeral per run | persistent volume claim per workspace or ephemeral volume | the manager's workspace storage, one per Lyndrix workspace |
| Network isolation | per-run internal network or inter-container traffic off; only the proxy port reachable | default-deny network policy; egress only to the proxy | template network rules; egress only to the proxy |
| Bridge channel | attach/exec stream or per-run Unix socket; no listener | pod attach/exec through the runner component; no listener | the manager's exec channel through the runner component; no listener |
| Egress proxy placement | one proxy container per runner host | proxy in the run namespace, reachable only from run pods | proxy reachable only from workspaces of the template |
| Limits | CPU, memory, pids at create; wall clock by the worker | pod limits and namespace quota; wall clock by the worker | template quotas; wall clock by the worker |
| Image pinning | pre-pulled by digest | by digest; admission refuses tags | template pins the digest |
| Credentials in the zone | none (placeholders only) | none; no service-account token mounted | none; no manager token in the workspace |
| Cleanup | `stop`, `list_active` by labels, orphan sweep | job TTL, `list_active` by labels | stop/delete through the manager API, `list_active` by labels |
| Create rights | the core socket manager on runner hosts (trust statement) | a **runner component** with namespaced rights; the core never gets pod-create rights | a runner component with a template-scoped token |

* **Conformance suite.** Every backend passes one suite in CI against a real instance before it may claim a run:
  no credential in the zone, no reachability except the proxy port, bridge channel without a listener and run id
  from the channel, limits enforced, image only by digest, `list_active` complete after a worker restart, cleanup
  of ephemeral volumes, `RunSpec` round trip without engine fields. A backend that fails an item is not enabled.
* **Model calls.** The proxy's model route calls the `ModelProvider` interface (owner decision D-23,
  [assistant-platform.md §4.8](../assistant-platform.md#48-model-provider-interface)) for the endpoint allow-list,
  the model check, the credential header and usage parsing; v1 has one implementation and translates nothing.
* **The direct runtime is not a backend.** Profiles with `runtime: direct` run their model loop inside the
  plugin's control plane on any instance, with no workload, no container and no built-in tools; it implements no
  part of `ExecutionBackend` and needs no conformance run. It is decided in
  [ADR-0013](0013-voice-on-the-phone.md) and described in
  [assistant-platform.md §4.7](../assistant-platform.md#47-direct-runtime).

### Proxy contract

Each row is verified in I3c unless a documentation reference settles it.

| Item | Contract | Basis |
|---|---|---|
| Model credential in the container | a placeholder in the CLI's credential variable (`ANTHROPIC_API_KEY`, or `CLAUDE_CODE_OAUTH_TOKEN` for the subscription kind); `ANTHROPIC_BASE_URL` points at `http://egress-proxy/model`; the proxy replaces the placeholder with the real value | "Connect Claude Code to an LLM gateway" requires a credential of the CLI's own; placeholder replacement is not documented → verify in I3c, for both kinds |
| Subscription kind | the proxy forwards `Authorization` and the OAuth capability in the beta header | not documented for a long-lived token through a gateway → verify in I3c; if it fails, API keys are required (D-11) |
| Non-essential traffic | `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, plus `DISABLE_AUTOUPDATER=1`, `DISABLE_TELEMETRY=1`, `DISABLE_ERROR_REPORTING=1` set individually | "Environment variables" |
| Web-fetch pre-check | skipped by setting (`skipWebFetchPreflight`) by default; the egress allow-list is then the only gate for web fetches. Alternative per profile: allow the provider API host for that one call | "Data usage" (the pre-check sends the host name to the provider regardless of base URL and of the non-essential switch) |
| Git | HTTPS only, remotes rewritten with `insteadOf` to `http://egress-proxy/git/<host>`; ssh remotes and submodules over ssh fail | verify in I3c (LFS endpoints included) |
| CONNECT | only allow-listed hosts; never carries a credential | design rule |
| Authenticated CLIs | work only through `http://egress-proxy/h/<host>` with a `secret://` header reference (ADR-0006) | design rule; verify per CLI in I3c |
| Secrets on command lines | never; env file on tmpfs or the Docker API | design rule |
| Placeholder replaced | test: the container holds only the placeholder, upstream receives the real value, the placeholder is useless outside the proxy | red-team item, I3c |

## Consequences

* Positive: one isolation model to build, test and operate; per-user and per-run separation replaces the
  shared trust domain; the backend interface keeps later backends additive.
* Positive: a second runner host adds capacity for new workspaces and for chats without a workspace.
* Negative: execution capacity is bound to Docker hosts with the `runner` role; a workspace is bound to one
  host, and losing that host loses its uncommitted files.
* Negative: container hardening options and network/volume operations are not offered by the built-in
  socket provider; I3c settles an additive extension of the built-in provider or a plugin-registered
  provider (`socket:provider:register`), without a core API bump.
* Negative: the egress proxy is a component per runner host that must be operated (D-12, before the I3c
  rollout).

## Security notes

* Container options are the isolation boundary between runs; the egress proxy is the boundary to the
  outside. The proxy holds credentials only per request and must not be reachable from an agent network
  except on its proxy port. Runbook "egress proxy compromised": rotate every value fetched since its start.
* Preconditions for the development host: the key is held by the worker (agent socket forwarded into that
  run only, or the worker executes) and never disclosed; a fixed wrapper as forced command; egress
  firewalled to the workspace allow-list; owner-only workspaces; no gateway channel.
* Preconditions for Coder as a backend: OIDC login, reviewed templates (no privileged containers, no
  Docker-in-Docker), per-user Coder accounts, a plugin token limited to template-scoped workspace creation,
  a named owner (D-12).
* Preconditions for Kubernetes jobs: runner role in the cluster; a separate provisioning controller with its
  own service account; target namespace with restricted pod security, resource quota, default-deny network
  policy (egress only to the proxy), no service-account token mounted.

## Revisit triggers

* The runner role moves into the cluster → Kubernetes-native jobs as second backend (contract row and conformance
  suite).
* A workspace manager is in active use and meets the preconditions → third backend.
* The development-host preconditions are met and the operator profile moves (later increment I10b, D-20).
* A Docker host's capacity is not enough for concurrent runs.
* A proxy-contract row fails its I3c verification.

## Links

* [assistant-platform.md, sections 4.3–4.6 and 8.4](../assistant-platform.md) · [ADR-0007](0007-assistant-placement.md)
  · [ADR-0006](0006-secret-references-and-broker.md) · [ADR-0013](0013-voice-on-the-phone.md) (direct runtime)
* [security-model.md](../security-model.md) (sections 1, 3, 10, 11)
* Agent SDK documentation: "Work with sessions", "Persist sessions to external storage", "Handle approvals
  and user input", "Configure permissions". Claude Code documentation: "Connect Claude Code to an LLM
  gateway", "Data usage", "Environment variables".
* Security review C5, H10, W9; architecture review A-B1, owner question 4. Review 2: S2-H2, S2-H7, S2-H8,
  S2-M8, S2-H4 (proxy part); A2-B2, A2-M10, A2-M12, A2-m14.
