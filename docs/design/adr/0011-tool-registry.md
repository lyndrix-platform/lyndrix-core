# ADR-0011: Tool registry – plugin descriptors, core index, broker as the only path

> Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.

**Status:** accepted (supervisor decision within design revision 2; revised in 2.2); amended in revision 3 (gateway
approvals removed, device-confirmed approvals, catalog repository, per-profile MCP servers, existing MCP clients
unchanged until the PoC; owner decisions D-21, D-27, D-29, D-34)
**Date:** 2026-12-12

## Context

* The AI-Assistant plugin's MCP endpoint has a hard-coded catalog of 17 read and 3 write tools; write tools
  default to `dry_run: true`; the tools call REST routes in process with the caller's own credential
  (plugin `app/logic/mcp/catalog.py`, `app/logic/mcp/backend.py`, `docs/mcp.md`). Up to 500 characters of a
  route's `detail` are handed to the caller (`_DETAIL_MAX_CHARS`). Every new plugin tool is a change in the
  assistant repository.
* The agent in the runner reaches Lyndrix with `curl` and a bot key in its environment
  (`app/logic/service.py`, `_agent_access_env`), bypassing approvals and audit (security review C1).
* The core already has a zero-knowledge index for AI guides: manifest `ai_instructions_route` (validated
  path below the plugin prefix, core `app/core/components/plugins/logic/models.py`, `_AI_ROUTE_RE` and the
  `..` check) and `GET /api/ai/plugins` built purely from the module registry (core
  `app/core/components/plugins/api/ai_api.py`, `build_plugin_index`).
* The Claude Agent SDK lets a host define tools whose handler runs in the host process (in-process SDK MCP
  server, names `mcp__<server>__<tool>`), and lets the host restrict built-in tools.
* Plugins are trusted code, but their descriptions are text the model reads (untrusted input), and a
  descriptor could point at another plugin's or a core route (security review H6).
* Of today's 20 tools, 8 call core routes and 3 the entity registry; `lyndrix_plugin_upgrade` with
  `dry_run` computes its plan without a request, `lyndrix_plugins` and `iac_job_logs` reshape results in the
  catalog (`app/logic/mcp/catalog.py`). The names already follow `<prefix>_<name>`.
* Many plugin routes check only authentication, not a permission. External MCP clients use API keys today,
  often a human's unscoped key (`docs/mcp.md`).

## Options considered

1. **Keep the central catalog in the assistant.**
   *Consequences:* no core change; every tool needs an assistant release; no plugin can declare risk.
2. **Generate tools from OpenAPI.**
   *Consequences:* no per-plugin work, but no risk, dry-run or elevation semantics; huge catalogs; OpenAPI is
   behind `admin:read`; route summaries become model-visible text nobody reviewed for that purpose.
3. **Plugin descriptors at `ai_tools_route` + core index + plugin broker (chosen).**
   *Consequences:* two small manifest fields and one index route in the core, same pattern as
   `ai_instructions_route`; each plugin owns its tools; the broker enforces policy centrally.

## Decision

Option 3.

* Manifest fields `ai_tools_route` and `tool_prefix` (core release B); `GET /api/ai/tools` lists `{id,
  version, status, tool_prefix, tools_url}`; the core stores no descriptor and knows no plugin. **The core
  publishes its own descriptor list** through the same index (entry `core`, prefix `lyndrix`): readiness,
  health, cluster, plugin list, AI plugin index and guide, plugin operations, plugin upgrade,
  `device_request`, `device_request_status`. The surface ships in release B and stays unused until I4. The
  per-tool decision for the four core-owned tools (plugin list, plugin operations, plugin guide, plugin upgrade) is
  made in I3a, and B ships every core route they need (a route serving a plugin's guide, the upgrade preview in the
  owning route); the three plugin-owned tools are decided in I4, so I4 needs no further core release. The two device tools are published by the first core release that contains A2 and
  this surface. The plugin upgrade descriptor, and any write route of plugin operations, is `destructive`; the read-only
  operations-status tool keeps risk `read`; none of them is offered to `none`, voice or gateway profiles.
* **Global tool name** = `<tool_prefix>_<name>`. Prefixes are reserved (`lyndrix` for the core, `assistant` for
  the AI-Assistant plugin, which publishes `assistant_secret_request`, `assistant_secret_status` and
  `assistant_approval_status`) and unique: on a conflict the broker refuses both publishers and alerts.
* **Validation by the broker.** The index validates only the manifest fields; the broker validates every
  descriptor and refuses invalid ones (fail closed).
* Descriptor fields: `name`, `description` (≤ 500 chars, plain text, shown as untrusted documentation),
  `input_schema` (closed JSON Schema subset; arguments may be marked `secret_sink`), `route.method`,
  `route.path` (relative; under the publisher's own prefix; for the core an explicit allow-list in code),
  `permission` (**mandatory**, a non-empty list of permissions; the broker checks every entry for user and
  agent, and the act-as scopes equal the list), `subject` (`agent` default, or `on_behalf_of`), `risk`, `dry_run`,
  `elevation`, `sensitivity`, `result_max_bytes`. (`gateway_approvable` is removed in revision 3, name reserved.)
* **A tool is one route.** Preview logic and result shaping live in the owning route (`?dry_run=true`
  echoing `dry_run: true`; an agent-facing route where the normal response is too large). The broker has no
  local dry-run mode. Seven of today's 20 tools are not one route (`lyndrix_plugins`, `iac_jobs`,
  `iac_job_logs`, `monitoring_status`, `lyndrix_plugin_operations`, `lyndrix_plugin_guide`,
  `lyndrix_plugin_upgrade`); the four core-owned ones are decided in I3a, before release B,
  the three plugin-owned ones per tool in I4. Until I4 (I3a, I3b) the broker runs today's
  catalog `Tool` classes as code, with permissions from a mapping table reviewed in I3a; a tool without a
  mapping is not offered, and write tools are forced to `dry_run: true` until `ai_approvals` exists (I3b).
* Risk floor by method (`GET` = read, `POST`/`PUT`/`PATCH` ≥ write, `DELETE` ≥ destructive); plugin and
  operator may only raise.
* **Approval binding** `approval_hash = SHA-256(JCS(RFC 8785){run_id | caller_key_id, actor, on_behalf_of, workspace_id,
  plugin_id, tool, plugin_version, method, path_template, args, secret_ref_names})`, computed over the
  schema-validated arguments, which are the bytes the route receives. States `pending → approved | denied |
  expired`, `approved → consumed`. Decision `UPDATE … WHERE id=? AND state='pending' AND approval_hash=? AND
  expires_utc > now`; consumption `UPDATE … SET state='consumed' WHERE id=? AND run_id=? AND
  approval_hash=? AND state='approved'` (`caller_key_id=?` instead of `run_id=?` for an MCP caller; exactly one
  of the two columns is set) (definitions in security-model.md section 6). 10 min expiry, first
  decision wins. Kind `builtin` for built-in SDK tools (tool name + canonical input, no plugin version).
* Approvers (amended in revision 3): authenticated Lyndrix users holding the right who are the run's human
  principal or listed approvers of the profile; decided only in the web UI or the app; never chat gateways (they may
  post a deep link), never by voice, never agents or device accounts.
* "Allow always" is not part of I4; it comes with I10, bound to (deciding user = `on_behalf_of`, profile,
  workspace), never for `none`, expiring after ≤ 30 days, listed and revocable.
* The broker calls the route in process, in the same process as the route, with an **act-as handle**
  minted by the core (`ctx.service_accounts.act_as(agent, on_behalf_of, scopes)`, process-local, single
  use per HTTP request, accepted only from the in-process client, TTL ≤ call timeout; no token rows). The route sees `username` = the agent account, `on_behalf_of`,
  `via_agent`; `identity.subject` only where the descriptor says `subject: on_behalf_of`. A 503 `remote`
  answer → tool unavailable on this instance, fail closed. Error `detail` scrubbed, none on 5xx.
* The agent reaches Lyndrix only through the broker: the in-container bridge exposes the registered tools
  as an in-process SDK MCP server whose handlers forward to the runner worker, which takes the run id from
  its channel to the container. The bridge holds no Lyndrix credential; calling it from the agent's shell
  equals a tool call of the same run.
* **Plugins without descriptors are not callable.** External systems are reached through an external tool
  connector plugin (I4b), whose tools default to risk `write`.
* **Generated MCP endpoint, two caller classes.** Existing clients are the keys created before the I4
  deployment and registered once at the I4 migration; no key can be added later. **Amended in revision 3 (owner
  decision D-29):** until the owner accepts the proof of concept their contract and behaviour stay
  byte-compatible with today (the 20 names, arguments, `dry_run` defaults, immediate answers, error text), no
  preview is forced and no expiry is set; contract tests replay recorded calls in CI; the broker adds only its audit
  row. After acceptance, once a cut-over date exists, the revision 2.2 mechanism applies: broker confinement and
  scrubbed errors, `dry_run: true` forced on plugin upgrade unless H0 shows real use, each listed key expiring at the
  cut-over date with audited extension. New clients **must** use an endpoint key (reserved kind `endpoint`, path prefix of the MCP endpoint) of an
  agent account with a fixed owner, scoped to `plugin:lyndrix.plugin.ai_assistant:mcp` only, with
  `expires_at`; a human's key is refused. Their write tools return `approval_pending {approval_id}`; the
  approval carries `caller_key_id`; the broker executes the call on the instance that records the decision;
  the client polls `assistant_approval_status` and never re-issues the call. Device tools are not offered to
  external MCP clients in v1. An MCP client is an agent-controlled process.

### Amendment (revision 3)

* **Approvals only in Lyndrix** (owner decision D-27). `gateway_approvable` is removed from the descriptor and from
  `ai_approvals`; the name is reserved and a descriptor that sets it is refused. A new decision channel **app,
  device-confirmed** (I6b) uses the user-presence key of [ADR-0014](0014-user-presence-confirmation.md): a
  presence challenge with `payload_hash = SHA-256(JCS{approval_id, approval_hash})` whose `display` carries the
  server preview bound to `approval_hash`, rendered by a native screen; the device signs
  `JCS{purpose, challenge_id, nonce, payload_hash, decision}` after a per-use user authentication; accepted only with
  the approver's device-tagged web session and `verify_presence(challenge_id, signature, decision)` returning the
  same user and decision. `ai_approvals` gains `presence_policy`, `decided_device_id` and `presence_challenge_id` (in the I3b
  DDL). Per profile `destructive_requires_presence` (default true). The decision and consumption predicates stay
  single conditional statements ([assistant-platform.md §5.5–5.6](../assistant-platform.md#55-approval-binding)).
* **Connector catalog repository** (owner decisions D-21, D-34). Connector definitions live in a git repository
  (`connectors/<name>/connector.yaml`, version tags); the connector plugin syncs it read-only under a lease; a
  version becomes active only by an admin action bound to its content hash; classifications are bound to the hash.
  An agent extends a connector only by pushing a `proposal/*` branch with a credential limited to that and opening
  a merge request; a human merges; an admin activates; no self-activation.
* **MCP servers per profile** (owner decision D-21). `ai_profile_mcp_servers` in the assistant plugin: remote HTTP
  transport only (stdio servers only inside run containers), tools picked by the owner, risk floor `write` until
  classified `read` (bound to a hash), results untrusted, admin policy (feature switch, host allow-list, maximum per
  profile), review required for `house_level` profiles. The broker is the MCP client; names `pm_<server>_<tool>`
  are visible only within the profile.
* **New tools:** `assistant_secret_share_request`, `assistant_agent_message`, `assistant_skill_edit`,
  `assistant_schedule_followup` (plugin), `lyndrix_device_latest` (core, risk `read`, device-owner predicate).
* Direct-runtime turns ([ADR-0013](0013-voice-on-the-phone.md)) use the broker with the same policy; a call that
  needs a decision ends the turn, and the deciding instance executes it after approval.

## Consequences

* Positive: tools scale with plugins; one policy point; risk metadata per tool; MCP clients and the
  plugin's own runs share one broker.
* Negative: every plugin that wants to be usable by the assistant must publish descriptors; the I4 adopters
  (core, orchestrator, monitoring, ITSM, entity registry) carry the existing 20 names. The docker manager
  has none of them and adopts later with new tools.
* Negative: up to seven existing tools move preview, branching or shaping logic into their owning routes.
* Negative: two more core manifest fields and a core descriptor list (release B).
* Negative: existing MCP clients keep today's rights, without preview or expiry, until the owner accepts the
  proof of concept (stated residual, owner decision D-29); then until the cut-over date.

## Security notes

* Index fetch or descriptor validation failure → the tools are not offered (fail closed).
* The broker refuses descriptors without `permission`, checks the user right and the agent right up front,
  and adds approval, elevation, secret substitution, scrubbing and audit. Because many routes check only
  authentication, the adopter review tests per descriptor that a delegated identity without the permission
  gets 403 **from the route itself**; a tool is offered only after that test passed (from I4; in I3a the
  mapping table of assistant-platform.md §5.1 and the broker's up-front check apply).
* An approval binds run (or, for an MCP caller, the caller's key), principal, workspace, plugin version and route; it cannot be consumed by another
  run.
* Elevation `pin` tools are not offered while PIN elevation is not in use.
* Per-profile MCP servers are third parties that see the arguments sent to them (stated residual); the `write`
  floor, the host allow-list and approvals bound what they can trigger inside Lyndrix.
* A merged connector change is inert until an admin activates it; a changed tool is `write` and unlisted.

## Revisit triggers

* A second consumer of the index outside the assistant (then the descriptor schema gets a version field in
  the core docs).
* Tool counts per profile exceed what the model context handles (tool search on demand).

## Links

* [assistant-platform.md, section 5](../assistant-platform.md) · [ADR-0006](0006-secret-references-and-broker.md)
  · [ADR-0004](0004-principal-model.md) · [ADR-0005](0005-agent-identity.md)
* [security-model.md](../security-model.md) (sections 2, 3, 5, 6, 7, 11)
* RFC 8785, JSON Canonicalization Scheme (JCS).
* "Give Claude custom tools" (Claude Agent SDK documentation): in-process SDK MCP server
  (`create_sdk_mcp_server`), tool naming `mcp__{server}__{tool}`, `tools`/`allowed_tools`/`disallowed_tools`.
* Security review C1, H6, L2, M4; architecture review T2.3, A-M11. Review 2: S2-H1, S2-H6, S2-M7, S2-M9,
  R2-W5; A2-B1, A2-M8, A2-M13, A2-m1, A2-m2, A2-m12, A2-m13, wrong claims 2 and 3.
