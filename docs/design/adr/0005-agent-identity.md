# ADR-0005: Agent identity – service accounts, expiring scoped keys, act-as handles

* **Status:** accepted (supervisor decision within the design, revision 2.2; account state and key expiry in
  core release A1, which is released first, as a release of its own; service accounts and act-as handles in core
  release B, used from I3a, completed in I8); amended in revision 3 (account kinds `human` · `agent` · `device`,
  owner routing, sub-profile accounts; owner decisions D-18, D-27, D-28)
* **Date:** 2026-12-12

## Context

* The assignment (part 3) asks for one Lyndrix identity per assistant (sub-)profile with its own rights and its
  own credential path in Vault; a new sub-profile means a new account.
* Today the AI-Assistant plugin creates one bot account `ai-assistant` (system flag `bot`) by importing core
  internals (`core.components.auth.logic.models.User`, `hashing`, `db_instance` in `app/logic/access.py`), gives
  it a random unknown password, and issues an unscoped, non-expiring API key through
  `core.components.auth.logic.api_key_service` (`issue_api_key`). The key is stored in the plugin's Vault space
  and placed in the runner environment as `LYNDRIX_API_KEY` (`app/logic/service.py` `_agent_access_env`).
* API keys have no `expires_at`; empty scopes inherit everything; scoped keys cannot mint keys; an
  `admin:write` holder can mint a key for any non-superadmin account (`users_api.py` `create_api_key`).
  An account with a password can use HTTP Basic, which is on by default (`LYNDRIX_API_BASIC_AUTH`).
* There is no service-account kind in core; `bot` is only a system flag.
* **No user-disable state exists today**: the `User` model has no disabled column, and `verify()` only checks
  that the key's owner exists. Revision 2 relied on "disabled" accounts without a mechanism.
* Device keys ship in I1 and must expire; revision 2 scheduled `expires_at` only with the assistant surfaces.
* During a rolling update an instance on the previous core does not know new account or key kinds.

## Options considered

1. **Shared bot account as today.**
   * \+ Exists.
   * − One identity for every profile and every user: no per-profile audit, no per-profile rights, and the key
     sits in an agent-controlled process (security review C1, H8).
2. **One long-lived unscoped key per agent, stored in Vault, minted on demand into the runner.**
   * \+ Per-profile audit.
   * − Unscoped keys inherit the account's full rights and never expire; a key that reaches the runner is a
     standing credential; "minting short-lived keys from it" is impossible because scoped keys cannot mint and
     nothing is derivable from a random key (review W4).
3. **Core service accounts (`kind = agent`) + expiring scoped keys + in-process act-as handles (chosen).**
   * \+ Real identity per profile; rights per profile; the plugin acts per tool call through an act-as handle
     ([ADR-0004](0004-principal-model.md)); expiring keys for the rare out-of-process client (for example a
     voice client of the OpenAI-compatible endpoint, or a new MCP client).
   * − Core additions (account kind, account state, key expiry, act-as API) and a migration of the plugin away
     from internals.

## Decision

Option 3.

**Release A1** (a core release of its own, released when merged; first used by I1, required by I3a; generic,
used by humans, devices and agents):

| Surface | Behaviour |
|---|---|
| `users.disabled_at` + disable/enable API | a disabled account is refused at `verify()`, HTTP Basic, LDAP/OIDC and the UI storage session; `act_as` refuses a disabled agent or `on_behalf_of`; below A1 (rollback, late join) see [device-bridge.md §5.7](../device-bridge.md#57-core-releases-and-the-version-gate) |
| `user_api_keys.expires_at` | new column, checked in `verify()`; used by device keys ([ADR-0002](0002-device-credential.md)) and agent keys |
| cluster version gate | agent-account creation and endpoint-key issuance (and enrollment, device keys) refused until every live instance reports a core version ≥ the release that carries the feature |

**Release B** (with I3a), all ctx-bound, available to the plugin that owns the account:

| API | Behaviour |
|---|---|
| columns `users.kind` (`human` · `agent`), `users.owner`, `users.owning_plugin` | the account kind, its human owner (username) and its owning plugin; from B human usernames may not contain `:` or start with `agent-` (existing accounts checked at the migration) |
| `ctx.service_accounts.ensure(name, roles, owner)` | create or update an account of kind `agent`, owned by the calling plugin and by the human `owner`; idempotent; DDL-safe under concurrent boot |
| `ctx.service_accounts.act_as(agent, on_behalf_of, scopes)` | in-process act-as handle, single use per HTTP request, accepted only from the in-process client, TTL ≤ the call timeout ([security-model.md §2](../security-model.md#2-principal-model)); no token row |
| `ctx.service_accounts.issue_key(account, scopes, ttl)` | expiring **endpoint key**: reserved kind `endpoint` with an allow-list of one or two exact route prefixes of the issuing plugin, never a plugin-wide prefix (the MCP endpoint; `…/v1/chat/completions`; for the voice server `…/voice/sessions` and `…/v1/chat/completions`; for a kiosk `…/voice/tickets`); `authenticate_request` refuses it on any other path, in the same code path as the device fence; empty scopes refused |
| `ctx.service_accounts.revoke_keys(account)` | revoke the account's keys |
| `ctx.service_accounts.disable(account)` / `enable` | sets/clears `users.disabled_at` (full effect once every instance runs A1) |
| `ctx.service_accounts.delete(account)` | delete keys and account; the plugin destroys the agent's Vault subtree first |

An account of kind `agent`:

* has no password, cannot log in, cannot use HTTP Basic or OIDC/LDAP linking;
* cannot mint keys, enroll devices, fulfil secret requests or answer approvals;
* cannot carry the `superadmin` flag; empty scopes are rejected for its keys and act-as handles;
* gets keys only through `ctx.service_accounts` – the users API refuses `POST /api/users/{u}/api-keys` and
  password changes for kind `agent`, also for admins;
* is visible in the Users page (read-only, owner, owning plugin, roles) and can be disabled there by admins
  (trust model statement 6).

Profiles: each assistant profile is one account with the username `agent-<profile-id>` (notation
`agent:<profile-id>` in audit rows and grant actor ids); a new sub-profile is a new account.
Rights = roles on the account ∩ act-as scopes ∩ the acting user ([ADR-0004](0004-principal-model.md)). Each
agent has its own Vault subtree `plugins/<assistant plugin id>/agents/<agent-id>/` through `ctx.secrets`
([ADR-0006](0006-secret-references-and-broker.md)).

## Consequences

* Positive: "who did what" per profile and per person; per-profile model credentials and spend caps; disabling
  a profile is one call.
* Positive: one account state (`disabled_at`) for humans and agents; device keys expire from I1 on.
* Positive: the plugin's internal imports for user/key management are replaced by `ctx.service_accounts`; its
  arbitrary Vault reads disappear with the vault spaces (I3a).
* Negative: core release A1 grows by the account state and key expiry; release B by the account kind and
  act-as; the users API needs a kind check on four routes; the Users page shows a new kind and a disabled state.
* Negative: existing bot account must be migrated (disabled and its keys revoked in I3a, deleted after I8).

### Amendment (revision 3)

* **Account kinds** `users.kind` = `human` · `agent` · `device` (release B; if B is already cut, the kind `device`
  ships in the next core release before I6b and H4). Every non-human account has a human `users.owner`; for a
  device account no owning plugin is required.
* **Device accounts** (owner decision D-18) name shared devices (wall tablets, kiosks). Like an agent account a
  device account has no password, cannot log in, mint keys, fulfil secret requests or answer approvals; in
  addition it holds no grants and is never in a requirement's audience. Its devices are enrolled by its owner with
  a fresh session (`POST /api/devices/enroll/confirm {code, for_account}`, [ADR-0002](0002-device-credential.md)).
  Phones never get a device account: they run as the signed-in user (D-28).
* **Owner routing.** A notification addressed to an `agent` or `device` account is delivered to its owner by one
  rule in the core notification router, audited as a routing decision (original addressee, resolved owner). This is
  identity (who answers for an account), not assistant policy, which is why it is in the core.
* **Sub-profile accounts.** Every sub-profile (`ai_profiles.parent_profile_id`, `kind` = `standard` or `voice`) is
  its own account of kind `agent` with its own roles and Vault subtree; it inherits neither rights nor secrets from
  its parent and uses the parent's secrets only through shares ([ADR-0006](0006-secret-references-and-broker.md)).
  The voice sub-profile is created at the user's first phone voice turn ([ADR-0013](0013-voice-on-the-phone.md)).
* The cluster version gate also covers device-account creation.

## Security notes

* No credential of an agent account other than a path-fenced endpoint key is placed in an agent-controlled
  process; the control plane holds an act-as handle per HTTP request of a tool call, in process.
* Expiring keys for out-of-process clients are per client, mapped to one profile, rate- and cost-limited. New MCP
  clients must use an endpoint key of an agent account with a fixed owner, scoped to
  `plugin:lyndrix.plugin.ai_assistant:mcp` only; a human's key is refused by the MCP endpoint ([security-model.md §3](../security-model.md#3-enforcement-points)).
* Account deletion destroys the Vault subtree (all versions) before the account row is removed; audit rows stay.

## Revisit triggers

* Another plugin needs agent accounts (generalise ownership rules).
* Per-plugin Vault policies become possible (defence in depth for agent subtrees).
* Out-of-process agent runtimes need standing credentials (re-open: they must not get them by default).

## Links

* [security-model.md](../security-model.md) §2, §5, §8, §10
* [assistant-agents.md](../assistant-agents.md) (agent identity)
* [ADR-0004](0004-principal-model.md), [ADR-0006](0006-secret-references-and-broker.md)
* Security review 1 H8, W4; architecture review 1 M10, B3
* Security review 2 S2-M1; architecture review 2 A2-M2, A2-M3, A2-M4
