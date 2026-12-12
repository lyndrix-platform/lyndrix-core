# ADR-0006: Secret references and the secrets broker

> Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.

**Status:** accepted (supervisor decision within design revision 2); amended in revision 3 (shares, model access, intake grant; owner decisions D-8, D-11, D-26)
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
* References `secret://<agent|workspace>/<name>`, resolved relative to the run. `agent` and `workspace` are
  the only scopes; a short-lived secret uses `expires_utc`.
* Every secret carries `allowed_uses`, set by the human provider:
  * `tool_arg`: tool + JSON pointer, valid only for arguments the descriptor marks `secret_sink: true`;
    results of such calls are scrubbed and by contract not written to a readable store.
  * `http_header`: host + header + format + `methods[]` + `path_prefixes[]`. The default is the preset of the
    chosen provider (presets per known API), never `*`. The popup states: "the agent can do anything this
    credential can do on these paths".

  Anything else is refused with the audited error `secret_use_denied`. A value in the platform's own API-key
  format is refused for any use.
* `disclose_to_agent` permits env/file injection and is shown to the provider as "the agent will be able
  to read this value"; it is never granted implicitly.
* Model and git credentials are added by the egress proxy outside the agent container. The proxy fetches a
  value per request over an admin channel off the agent network and keeps it no longer than the request;
  host, redirect and resolution rules: [ADR-0008](0008-execution-backend.md) and
  [assistant-platform.md, section 4.3](../assistant-platform.md).
* Only the profile owner fulfils an `agent`-scope request; a workspace member with
  `plugin:lyndrix.plugin.ai_assistant:secrets:provide` fulfils a `workspace`-scope request.
* Storage via `ctx.secrets` (core release B) under `plugins/<assistant id>/agents/<agent-id>/…` and
  `…/workspaces/<id>/…`; CAS writes; delete destroys all versions. The core is convenience and audit, not
  the boundary.
* Vault spaces are removed in I3a. Delivery flows (popup, key-value editor) are part 3.

### Amendment (revision 3): shares, model access, intake

* **Shares** (owner decisions D-9, D-11, D-26). A share is a reference grant, never a copy:
  `ai_secret_shares (id, secret_id, grantee_profile_id, granted_by, allowed_uses, expires_utc, state, created_utc)`,
  at most one active share per secret and profile. The secret's `share_policy` (`none` default, `own_profiles`,
  `on_request`) is set only by its human owner. The broker resolves a share **at call time** (own secret first, then
  an active, unexpired share of the run's profile; principal = the grantee profile's owner; use within the
  intersection of the share's and the secret's current `allowed_uses`); a share never permits env/file disclosure;
  no share of a share; deleting or expiring the secret revokes its shares in the same transaction, a replaced value
  is what the share resolves from then on; revoke wins; audit names secret owner, share and user. Same-owner shares
  in I5, other users' profiles and agent-requested shares (`assistant_secret_share_request`, an approval of kind
  `builtin` decided only by the secret's owner) in I8. The constraints recorded for flow C (part 3) are implemented
  by this model: the share id is bound to the receiving profile, cascade on revoke, no grants of grants, policy set
  only by the human. Details: [assistant-platform.md §6.1–6.2](../assistant-platform.md#61-shares).
* **Model access** (owner decision D-11) is a secret per profile with a `model_provider` use (`provider`,
  `models[]`) and an optional `spend_cap_month`; it is resolved only by the egress proxy and by the direct runtime
  ([ADR-0013](0013-voice-on-the-phone.md)), shareable like any other secret; spend counts against the using
  profile's cap and the owning secret's cap. A second new use kind, `git` (`host`, `repository`, `ref_pattern`),
  limits a git credential, for example to `proposal/*` branches of the connector catalog
  ([ADR-0011](0011-tool-registry.md)).
* **Intake grant** (owner decision D-8, no rotation at the move). The owner creates in the UI a one-time intake for
  a target profile (expected names, each with its `allowed_uses`, and an expiry in hours); the plugin issues an
  endpoint key (kind `endpoint`, exact prefix `/api/plugins/lyndrix.plugin.ai_assistant/secrets/intake`, scope
  `plugin:lyndrix.plugin.ai_assistant:secrets:intake`, expiry = the intake's); the migrating side posts
  `POST …/secrets/intake {name, value}` once per name; write-only; each name accepted once (conditional insert into
  `ai_secret_intake_items`); audited by name; values never pass through a chat, a model context or a run.
  Details: [assistant-platform.md §6.4](../assistant-platform.md#64-intake-grant-moving-credentials-without-rotation).

## Consequences

* Positive: "the model never sees the value" becomes true for every non-disclosed secret. A leaked
  reference is useless outside its allowed use, and within it limited to the stated methods and paths. One
  audit envelope for resolve/deny/disclose.
* Residual: within its methods and paths a header credential has its full authority. A credential that can
  create credentials (access tokens, deploy keys, webhooks) can be laundered by the agent into a new
  credential that survives rotation of the original. Presets for such APIs exclude the credential-creating
  paths; a provider who widens them accepts this.
* Positive: removes the plugin's internal Vault imports.
* Negative: a provider must state the use when storing a value; tools that need a secret must declare
  where it goes, and a header use must name its methods and paths. From I3c until I5 only
  proxy-configured model/git credentials are available to runs.
* Negative: the egress proxy is a new component per runner host that must be operated (owner: D-12).
* Residual (revision 3, shares across users): a share lets another user's agent act with the owner's credential
  within the shared uses; bounded by the owner's choice of uses, the principal rule, the grantee's own rights,
  approvals and audit, not by the credential's own system.
* Residual (revision 3, no rotation at the move, D-8): moved values keep their validity; plaintext copies that
  existed before the move stay working credentials until they are removed at H6 on the owner's order.

## Security notes

* Scrubbing of results (exact, base64, hex, URL-encoded forms) stays as hygiene and is tested as such.
* Vault unreachable or metadata missing → resolution fails closed; errors never contain reference values.
* Share row missing, revoked, expired or unreadable → no use matches (fail closed). The red-team set gains the share,
  share-request, intake and model-access cases of [assistant-platform.md §6.5](../assistant-platform.md).
* An egress proxy compromise exposes every value it fetched since its start: runbook in
  [security-model.md, section 10](../security-model.md) (rotate them all).
* Plugins are trusted code: a malicious plugin can read Vault directly. This ADR protects against agents,
  prompt injection and other users, not against installed plugins.

## Revisit triggers

* The core issues per-plugin Vault tokens (then real Vault policies per agent become defence in depth).
* Sharing of workspace secrets or of per-profile MCP servers is asked for (not in v1).
* A second model provider is attached (I12): the `model_provider` use gains provider-specific fields.
* A tool class needs a secret in a place neither a tool argument nor an HTTP header can carry.

## Links

* [assistant-platform.md, section 6](../assistant-platform.md) · [assistant-agents.md](../assistant-agents.md)
  (delivery flows) · [security-model.md](../security-model.md) (sections 1, 5, 7, 8)
* [ADR-0008](0008-execution-backend.md) (egress proxy) · [ADR-0011](0011-tool-registry.md) (broker sequence)
* [ADR-0013](0013-voice-on-the-phone.md) (direct runtime as a model-access consumer)
* Security review findings C2, W2, W11, M9; architecture review A-M9. Review 2: S2-H4, S2-H7, S2-M12,
  S2-M13, R2-W3; A2-M12, A2-m3.
* "Connect Claude Code to an LLM gateway" (Claude Code documentation): the client is pointed at a gateway
  base URL while the provider credential is added server-side; placeholder pass-through is an I3c
  verification item (ADR-0008 proxy contract).
