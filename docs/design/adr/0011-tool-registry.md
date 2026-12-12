# ADR-0011: Tool registry – plugin descriptors, core index, broker as the only path

> Design proposal, revision 2. Reviewed, not implemented.

**Status:** accepted (supervisor decision within design revision 2)
**Date:** 2026-12-12

## Context

* The AI-Assistant plugin's MCP endpoint has a hard-coded catalog of 17 read and 3 write tools; write tools
  default to `dry_run: true`; each tool calls one REST route in process with the caller's own credential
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

## Options considered

1. **Keep the central catalog in the assistant.**
   *Consequences:* no core change; every tool needs an assistant release; no plugin can declare risk.
2. **Generate tools from OpenAPI.**
   *Consequences:* no per-plugin work, but no risk, dry-run or elevation semantics; huge catalogs; OpenAPI is
   behind `admin:read`; route summaries become model-visible text nobody reviewed for that purpose.
3. **Plugin descriptors at `ai_tools_route` + core index + plugin broker (chosen).**
   *Consequences:* one small manifest field and one index route in the core, same pattern as
   `ai_instructions_route`; each plugin owns its tools; the broker enforces policy centrally.

## Decision

Option 3.

* Manifest field `ai_tools_route` (core bump B); `GET /api/ai/tools` lists `{id, version, status,
  tools_url}`; the core stores no descriptor and knows no plugin.
* Descriptor fields: `name`, `description` (≤ 500 chars, plain text, shown as untrusted documentation),
  `input_schema` (closed JSON Schema subset), `route.method`, `route.path` (relative, confined to the
  declaring plugin's prefix), `permission`, `risk`, `dry_run`, `elevation`, `sensitivity`,
  `result_max_bytes`.
* Risk floor by method (`GET` = read, `POST`/`PUT`/`PATCH` ≥ write, `DELETE` ≥ destructive); plugin and
  operator may only raise. Dry run counts only if echoed.
* **Approval binding** `approval_hash = SHA-256(canonical {tool, plugin version, args, secret ref names,
  on_behalf_of})`, single use, 10 min, first decision wins. Approvers: authenticated Lyndrix users holding
  the right; mapped gateway identities; push approvals need device unlock; never voice, never agents.
* The broker calls the route in process with a delegated token `{actor: agent:<profile>, on_behalf_of,
  scopes, exp ≤ 15 min}` minted by the core; error `detail` scrubbed, none on 5xx.
* The agent reaches Lyndrix only through the broker: the in-container bridge exposes the registered tools
  as an in-process SDK MCP server whose handlers forward to the runner worker. The bridge holds no Lyndrix
  credential; calling it from the agent's shell equals a tool call.
* **Plugins without descriptors are not callable.** The MCP endpoint is generated from the registry with
  stable names.

## Consequences

* Positive: tools scale with plugins; one policy point; risk metadata per tool; MCP clients and the
  plugin's own runs share one broker.
* Negative: every plugin that wants to be usable by the assistant must publish descriptors; the I4 adopters
  (orchestrator, monitoring, ITSM, docker manager) carry the existing 20 names.
* Negative: one more core API field (bump B).

## Security notes

* Index fetch or descriptor validation failure → the tools are not offered (fail closed).
* Route permission checks stay the real gate; the broker adds the user-right check, approval, elevation,
  secret substitution, scrubbing and audit.
* Elevation `pin` tools are not offered while PIN elevation is not in use.

## Revisit triggers

* A second consumer of the index outside the assistant (then the descriptor schema gets a version field in
  the core docs).
* Tool counts per profile exceed what the model context handles (tool search on demand).

## Links

* [assistant-platform.md, section 5](../assistant-platform.md) · [ADR-0006](0006-secret-references-and-broker.md)
  · [ADR-0004](0004-principal-model.md) · [ADR-0005](0005-agent-identity.md)
* [security-model.md](../security-model.md) (sections 2, 3, 5, 7, 11)
* "Give Claude custom tools" (Claude Agent SDK documentation): in-process SDK MCP server
  (`create_sdk_mcp_server`), tool naming `mcp__{server}__{tool}`, `tools`/`allowed_tools`/`disallowed_tools`.
* Security review C1, H6, L2, M4; architecture review T2.3, A-M11.
