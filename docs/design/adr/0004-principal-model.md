# ADR-0004: Principal model – core-derived actor and delegated tokens

* **Status:** accepted (supervisor decision within the design; implemented in core bump A for the actor and
  session marker, bump B for delegated tokens)
* **Date:** 2026-12-12

## Context

* Three parts of the design need to know *who* asks for something and *for whom*: device requests (part 1),
  tool calls of the assistant (part 2), secret and identity handling (part 3).
* Revision 1 used a requester string passed by the caller (`requester=ctx.requester()`). That method does not
  exist in `ModuleContext` (`app/core/components/plugins/logic/context.py`), and any plugin could pass any
  string.
* `ApiIdentity` (`app/core/api/security.py`) knows `method`, `username`, roles, `key_scopes`, `key_id`. It has
  no acting-user concept. `allows()` applies key scopes, then the superadmin bypass, then the owner's
  permissions.
* Per-user API keys (`app/core/components/auth/logic/api_key_service.py`) are random tokens stored as SHA-256
  hashes; non-session keys have no expiry; empty scopes inherit the owner's full rights; scoped keys cannot mint
  keys (`_require_unscoped` in `users_api.py`).
* The AI-Assistant plugin's agent reaches Lyndrix with a shared bot account key placed in the runner
  environment (`app/logic/service.py` `_agent_access_env`). Any route then checks the *bot's* rights, not the
  rights of the person chatting (security review C1).
* The installed-plugin trust model ([security-model.md §1](../security-model.md#1-trust-model)) means in-process
  callers cannot be authenticated against each other; the core can only stamp *which plugin* calls through a
  ctx-bound facade.

## Options considered

1. **Caller-passed requester strings (rev 1).** `plugin:`, `user:`, `agent:` strings in the call.
   * \+ No core change.
   * − Spoofable by any plugin; rate limits per requester can be evaded by rotating strings.
   * − Says nothing about authorization: a route still checks the credential's owner.
2. **Hand the human's credential to tools.** The agent calls routes with the chatting user's key or session.
   * \+ The route's check is the user's check.
   * − A human credential sits in an agent-controlled process (trust model statement 2); prompt injection gets
     the user's full power, including key minting.
   * − Schedules and gateway messages have no human credential at all.
3. **Core-derived actor plus delegated tokens (chosen).** The actor is stamped by the core (ctx facade or HTTP
   identity). For agents the core issues short-lived delegated tokens carrying `actor`, `on_behalf_of` and
   `scopes`, and `allows()` evaluates the intersection.
   * \+ An agent can never exceed the human it acts for; no human credential reaches tools.
   * \+ Works for `on_behalf_of = none` (schedules, unmapped gateway senders) with approval gating.
   * − Core change: new token table, `ApiIdentity` fields, mint API; one extra indexed lookup per agent request.

## Decision

Option 3, exactly as normative in [security-model.md §2](../security-model.md#2-principal-model):

* Principals `user:<name>`, `agent:<id>`, `plugin:<id>`, `device:<id>` (the last only on
  `/api/devices/self/*`).
* The actor is derived by the core: ctx-bound facades (`ctx.devices`, `ctx.secrets`, `ctx.service_accounts`)
  stamp `plugin:<own id>`; HTTP uses the authenticated `ApiIdentity`. No module-level facades for these surfaces.
* `ApiIdentity` gains `actor`, `on_behalf_of`, `jti`, `is_session`, `issued_at`.
* Delegated token `{actor: agent:<id>, on_behalf_of: user:<name> | none, scopes[], exp ≤ 15 min, jti}`, opaque,
  stored hashed in `delegated_tokens`; minted only in process by the plugin owning the agent account
  (`ctx.service_accounts.mint_delegated`). No root secret; nothing is derived.
* `allows(p)` = `p ∈ scopes ∧ agent has p ∧ (on_behalf_of = none ∨ user has p)`; no superadmin bypass for
  delegated tokens; accounts of kind `agent` cannot carry the superadmin flag.
* `on_behalf_of = none`: agent rights ∩ scopes; every tool of risk ≥ `write` needs an approval by an
  authenticated user holding the right.
* One audit envelope `{ts, actor, on_behalf_of, channel, workspace, action, target, outcome, request_id}` for
  device, tool, secret, approval and sandbox audit.
* From I3, the AI-Assistant plugin's own sessions run as `agent:<profile>` on behalf of the logged-in user, and
  the shared bot credential leaves the runner in I3.

## Consequences

* Positive: one model for all three parts; consent allow-lists name real actors; audit answers "who did what
  for whom"; rate limits per actor are meaningful.
* Positive: removing the runner's key closes the `curl` bypass of the broker.
* Negative: every plugin route that wants to show "on behalf of" must read the new fields; routes that only
  check authentication (`require_api_auth` without `allows`) gain nothing from scopes, so tool-callable routes
  must check permissions (enforced by the tool registry review, [ADR-0011](0011-tool-registry.md)).
* Negative: an extra DB lookup per delegated request; acceptable (same as API keys today).

## Security notes

* Tokens exist only in the control plane's memory for one tool call; they are never written to the runner,
  logs, transcripts or the bus.
* Revocation is immediate on all instances (DB lookup, no cache). Disabling a user invalidates every token that
  names them, because `allows` re-checks the user's rights.
* Plugins remain trusted code: a malicious plugin could write the token table directly. The model protects
  against agents, users and over-asking plugins, not against malicious plugins.

## Revisit triggers

* A second plugin needs to own agent accounts (then review ownership and mint rights).
* Out-of-process plugins or per-plugin Vault/DB credentials appear (then the actor could be authenticated, not
  only stamped).
* Token verification shows up as a measurable latency cost.

## Links

* [security-model.md](../security-model.md) §2, §3, §6, §7
* [ADR-0005 agent identity](0005-agent-identity.md), [ADR-0011 tool registry](0011-tool-registry.md),
  [ADR-0002 device credential](0002-device-credential.md)
* Security review findings C1, H3, H8, W3, W4, W10; architecture review B3, M10
