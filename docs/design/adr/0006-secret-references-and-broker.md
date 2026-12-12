# ADR-0006: Secret references and the secrets broker

> Design proposal, revision 2. Reviewed, not implemented.

**Status:** accepted (supervisor decision within design revision 2)
**Date:** 2026-12-12

## Context

* The AI-Assistant plugin's "Vault spaces" return plaintext values of admin-listed Vault paths to the agent
  (`GET /vault/spaces/{space}`, plugin `app/api/router.py`); access is recorded as a log line only
  (`app/logic/service.py`, `ACCESS: …`). The setting's own description says every chat user can read the
  values through the agent.
* The runner puts `LYNDRIX_API_URL`/`LYNDRIX_API_KEY` into the agent's environment
  (`app/logic/service.py`, `_agent_access_env`); the runner README states the Claude credential and the
  Lyndrix key are readable by every session (`runner/README.md`, "Not covered").
* Plugins run in the core process. The plugin imports `core.components.vault.logic.kv_helper` directly
  (`app/logic/access.py`, `app/logic/service.py`, marked `TODO(agent): core.api surface`). There are no
  per-plugin Vault policies, so the core cannot be a boundary against plugins.
* `ctx.get_secret`/`ctx.set_secret` exist for one KV document per plugin (core
  `app/core/components/plugins/logic/context.py`); KV v2 `delete` is soft, old versions remain.
* Revision 1 proposed references resolved by a core "scoped resolver", injection of values into sandbox
  environments and output scrubbing. The security review (C2, W2, W11) showed that this leaks by design and
  that a reference without a destination binding can be sent anywhere.

## Options considered

1. **Env/file injection + output scrubbing (revision 1).** Values are injected into the environment or a
   file of the agent's process; output is scrubbed for exact matches.
   *Consequences:* simple. Not a boundary: the agent can read its own environment (`env | base64`,
   `/proc/self/environ`), split values across outputs or commit them; exact-match scrubbing misses all of
   these. A reference can be resolved into any tool argument or any destination host.
2. **Core-enforced scoped resolver with policy.** The core resolves references against a policy per
   plugin/user/workspace.
   *Consequences:* the policy is assistant product logic in the core; it binds nothing in a shared process,
   because plugins can import Vault helpers directly. Adds core surface without adding security.
3. **Plugin broker with destination-bound references, values only outside agent-controlled processes
   (chosen).** References are resolved by the AI-Assistant plugin's broker at tool-call time into tool
   arguments, or by the egress proxy into HTTP headers, only for uses the human provider allowed.
   Env/file injection only for values explicitly flagged as disclosed.
   *Consequences:* a real boundary for non-disclosed secrets; needs `allowed_uses` at fulfilment time and an
   egress proxy outside the agent container.

## Decision

Option 3.

* **Boundary statement** (normative): a value is secret from the agent only if no process the agent can read
  or instruct ever holds it. Injection into the environment or files of a process the agent controls counts
  as disclosure to the agent, to the model provider and to any prompt injector; scrubbing there is
  best-effort hygiene only.
* References `secret://<agent|workspace>/<name>`, resolved relative to the run.
* Every secret carries `allowed_uses` (`tool_arg`: tool + JSON pointer; `http_header`: host + header +
  format), set by the human provider; default = header use for exactly one host. Anything else is refused
  with the audited error `secret_use_denied`.
* `disclose_to_agent` permits env/file injection and is shown to the provider as "the agent will be able
  to read this value"; it is never granted implicitly.
* Model and git credentials are added by the egress proxy outside the agent container.
* Storage via `ctx.secrets` (core bump B) under `plugins/<assistant id>/agents/<agent-id>/…` and
  `…/workspaces/<id>/…`; CAS writes; delete destroys all versions. The core is convenience and audit, not
  the boundary.
* Vault spaces are removed in I3. Delivery flows (popup, key-value editor) are part 3.

## Consequences

* Positive: "the model never sees the value" becomes true for every non-disclosed secret, and a leaked
  reference is useless outside its allowed use. One audit envelope for resolve/deny/disclose.
* Positive: removes the plugin's internal Vault imports.
* Negative: a provider must state the use when storing a value; tools that need a secret must declare
  where it goes. Between I3 and I5 only proxy-configured model/git credentials are available to runs.
* Negative: the egress proxy is a new component per runner host that must be operated.

## Security notes

* Scrubbing of results (exact, base64, hex, URL-encoded forms) stays as hygiene and is tested as such.
* Vault unreachable or metadata missing → resolution fails closed; errors never contain reference values.
* Plugins are trusted code: a malicious plugin can read Vault directly. This ADR protects against agents,
  prompt injection and other users, not against installed plugins.

## Revisit triggers

* The core issues per-plugin Vault tokens (then real Vault policies per agent become defence in depth).
* Agent-to-agent grants (flow C) are taken up.
* A tool class needs a secret in a place neither a tool argument nor an HTTP header can carry.

## Links

* [assistant-platform.md, section 6](../assistant-platform.md) · [assistant-agents.md](../assistant-agents.md)
  (delivery flows) · [security-model.md](../security-model.md) (sections 1, 5, 7, 8)
* [ADR-0008](0008-execution-backend.md) (egress proxy) · [ADR-0011](0011-tool-registry.md) (broker sequence)
* Security review findings C2, W2, W11, M9; architecture review A-M9.
* "Other LLM gateways" (Claude Code documentation): provider key kept server-side while the client is
  pointed at a gateway base URL; basis for the model route of the egress proxy (product choice settled in I3).
