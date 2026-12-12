# Assistant platform and device bridge: design overview

> **Status: Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.**
> Revision 1 went through an independent security review and an independent architecture review; both returned
> "not ready". Revision 2 applied every finding and recorded the large decisions as ADRs. Revisions 2.1 and 2.2
> applied the second and third review rounds (no open critical finding or blocker). Revision 3 applies the owner's
> answers to the open decisions of revision 2.2 (section 7, cited as "owner decision D-n") and the result of the
> read-only inventory H0. Each document ends with a "review finding → where addressed" table; the maps for the
> second and third reviews are [security-model.md, Appendix B](security-model.md#appendix-b-review-2-finding-map)
> and [Appendix C](security-model.md#appendix-c-review-3-finding-map), the map from each owner decision to the
> sections that apply it is [Appendix D](security-model.md#appendix-d-owner-decision-map). Nothing described here
> exists in code unless a section says "current state".

## 1. What this program delivers

Three connected parts, built in small increments:

| Part | Outcome | Document |
|---|---|---|
| 1. Device bridge | Push notifications on the phone through the Lyndrix app; device sensors on request or as periodic reports, each under a grant switched on on the device (required grants with hard enforcement, guardians for children); voice with the assistant on the phone as the signed-in user; approvals confirmed on the phone with fingerprint or screen lock; the app listed as Android digital assistant only while a plugin uses that feature | [device-bridge.md](device-bridge.md) |
| 2. Assistant platform | The AI-Assistant plugin becomes a chat platform: conversations for several users, workspaces and tasks, a tool registry fed by plugins and the core, an external tool connector with a versioned catalog and MCP servers per profile, a secrets broker with shares and intake grants, one execution backend behind a backend contract, a direct runtime for fast voice turns, a speech connector, gateways, the voice home | [assistant-platform.md](assistant-platform.md) |
| 3. Agents | Secrets delivered by a popup, a key-value editor or an intake grant straight into the vault; one service account per profile and sub-profile, device accounts for shared devices; the move of the external agent now running beside Lyndrix into the plugin, in stages, with a cut-over plan | [assistant-agents.md](assistant-agents.md) |
| Cross-cutting | Trust model, principal model, enforcement points, data classification, fail-closed rules, cluster-safe transitions, audit, retention, quotas, runbooks, security test set, owner decision map | [security-model.md](security-model.md) |

### 1.1 What revision 3 changed

* **Devices (part 1).** `auto` (background answer) is allowed for every capability; periodic reports with an
  interval set on the device (floor 15 minutes, operator switch off by default; one latest sealed report per
  subscription, no history); admins may **require** a grant, with hard enforcement ("app locked" or "sign-in
  blocked"), but still switch nothing on; values of an adult reach anyone, admins included, only through a grant
  that person confirmed on the device; guardians and delegations for children; a user-presence key in the hardware
  keystore for approvals on the phone ([ADR-0014](adr/0014-user-presence-confirmation.md)).
* **Voice.** A phone voice turn runs as the signed-in user from the first version, through the user's voice
  sub-profile on a direct runtime inside the plugin, with on-device speech where the phone can and a speech
  connector otherwise ([ADR-0013](adr/0013-voice-on-the-phone.md)). Phones need no voice ticket and no voice server
  instance; the ticket broker moves to I11 for streaming-audio clients (wall tablets at the switch). A
  locked-phone switch allows read-level, non-personal turns over the keyguard.
* **Assistant (part 2).** Approvals are decided only in Lyndrix (`gateway_approvable` removed); approvers per
  profile; sub-profiles; secret shares between profiles and users (never a copy) and intake grants for moving
  credentials without rotation; model access as a shareable secret; a `ModelProvider` interface; a backend contract
  for later Kubernetes or workspace-manager backends; a connector catalog in a git repository and MCP servers per
  profile; agent-to-agent messages inside Lyndrix; profile-scoped skills; bounded follow-up schedules; conversation
  content visible to admins only when the user shares it.
* **Identity.** Account kind `device` for shared devices, with a human owner; owner routing of notifications
  addressed to non-human accounts (core release B).
* **The external agent (part 3).** It moves completely into the plugin and stays the brain there, also for voice
  (D-7). The inventory H0 has run; the recommended option is a staged rebuild on the plugin runtime
  ([ADR-0009](adr/0009-hermes-integration.md), owner confirmation D-7b). Nothing changes for the external agent or
  its tool clients until the owner accepts a proof of concept (D-29, milestone PoC).
* **Plan.** New steps I2c, I6 (rewritten), I6b, I10b and the PoC milestone; the tool registry I4 no longer waits
  for I3c; storage of transcripts, memory and skills is proposed separately
  ([ADR-0012](adr/0012-storage-of-transcripts-memory-skills-files.md), owner decision D-14).

## 2. Principles

1. **The core stays thin.** It gets generic building blocks only: a device registry with consent, required grants,
   subscriptions and presence keys, an account state (`disabled_at`), service and device accounts with expiring
   keys, owner routing, in-process act-as handles, a vault API confined to the calling plugin, and two
   zero-knowledge indexes (device capabilities, AI tools). Product logic lives in plugins.
2. **API first, agent neutral.** Every capability is a backend API. The React UI, the app and an agent are
   clients of the same API; the caller's identity is derived by the core, never asserted by the caller.
3. **An agent never exceeds the human it acts for**, and no credential that authorizes Lyndrix calls is placed in a
   process the agent controls, except a path-fenced endpoint key of an agent account for an external client and,
   until the owner accepts the proof of concept and the cut-over date has passed, the keys of existing MCP clients
   ([security-model.md](security-model.md), sections 1–3).
4. **Privacy by construction.** Sensors are off until the person switches them on *on the device*, per backend
   origin and enrollment; the server can only switch off. Sensor values are not logged, not put on the event bus,
   and not kept beyond one sealed latest report per subscription.
5. **No plugin needs another plugin.** Cross-plugin features degrade: without a push transport notifications stay
   in the bell, without the PIN plugin there is no elevation, without the assistant plugin there is no voice.
6. **One agent runtime for code, one execution backend, one plan.** Code runs in one agent runtime on one execution
   backend; the direct runtime runs no code. Further backends are added only when a named precondition is met and
   the conformance suite passes.
7. **Verify before building.** Device behaviour that documentation cannot settle is tested on a real phone first
   (G0); vendor behaviour that documentation does not state is a verification item of the increment that needs it.

## 3. Decision records

| ADR | Decision | Status |
|---|---|---|
| [0001](adr/0001-device-registry-and-consent-in-core.md) | Device registry, consent and request queue in the core, minimal; runtime capability flags in one core table; required grants, guardians, subscriptions and presence keys as consent and registry state (revision 3) | accepted; amended in revision 3 |
| [0002](adr/0002-device-credential.md) | A device credential is a scoped user API key of a reserved kind with an expiry, accepted only on the device's own routes; grants are keyed by origin and enrollment; a second, presence key per device; device accounts | accepted; amended in revision 3 |
| [0003](adr/0003-push-transport.md) | UnifiedPush with a self-hosted server; every message RFC 8291-encrypted (sensor wakes carry no request content); FCM deferred; private network in the proof of concept | accepted; amended in revision 3 |
| [0004](adr/0004-principal-model.md) | The actor is derived by the core; agents act through in-process act-as handles (agent ∩ user ∩ scopes, `username` = agent); one audit envelope; voice turns, device accounts, agent-to-agent and shares in the same model | accepted; amended in revision 3 |
| [0005](adr/0005-agent-identity.md) | Agent identity is a core service account of kind `agent` with expiring scoped keys and act-as handles; one account per profile and sub-profile; account kinds `human`, `agent`, `device`, owner routing | accepted; amended in revision 3 |
| [0006](adr/0006-secret-references-and-broker.md) | Secrets are references bound to allowed uses (host, method, path); values are substituted by the broker outside the agent's process; shares, model access, intake grants | accepted; amended in revision 3 |
| [0007](adr/0007-assistant-placement.md) | Assistant control plane on every instance; execution claimed from a database run queue by runner instances; direct-runtime turns on any instance | accepted; amended in revision 3 |
| [0008](adr/0008-execution-backend.md) | One execution backend interface; per-run containers on the runner host first, with an egress proxy contract; backend contract and conformance suite for later backends | accepted; amended in revision 3 |
| [0009](adr/0009-hermes-integration.md) | The external agent moves into the plugin (D-7); recommended option after the inventory: staged rebuild on the plugin runtime, managed upstream worker only as a time-boxed fallback for the operator profile | proposed, owner confirmation D-7b |
| [0010](adr/0010-voice-home.md) | The voice session broker and the chat endpoint for the voice pipeline live in the AI-Assistant plugin; the ticket broker serves streaming-audio clients from I11 | accepted; amended in revision 3 by ADR-0013 |
| [0011](adr/0011-tool-registry.md) | Plugins and the core publish tool descriptors; the core only indexes; the broker validates descriptors and enforces policy, approval, elevation and audit; approvals only in Lyndrix; connector catalog and MCP servers per profile | accepted; amended in revision 3 |
| [0012](adr/0012-storage-of-transcripts-memory-skills-files.md) | Storage of transcripts, memory, skills and agent files: one source of truth per data class | proposed, owner decision D-14 |
| [0013](adr/0013-voice-on-the-phone.md) | Voice on the phone: user principal, direct runtime, on-device speech | proposed |
| [0014](adr/0014-user-presence-confirmation.md) | User-presence confirmation for approvals (device key with per-use user authentication) | proposed |

"Accepted" means: decided within this design by the program's supervisor after the reviews. "Proposed" ADRs of
revision 3 go through the next review round. The design as a whole still needs the owner's approval before
implementation starts (section 7). The I3a entry gate requires ADR-0004 to 0008 accepted in their revision 2.2
form and core release A1 released; the revision 3 amendments do not gate I3a.

## 4. Integrated plan

One dependency graph. Arrows are hard dependencies; everything else can run in parallel. The list of edges
below the graph is the normative form.

```
 Owner track             Device track                          Assistant track

 H0 inventory (done)     core release A1 ─────────────────────► I3a core B + broker on today's catalog
   │                     (own release, released when merged)      (also needs ADR-0004..0008 accepted)
   ▼                       │    G0 spikes + app PR CI              │
 ADR-0009 decided          │    (parallel to A1)                   ▼
 (D-7b)                    ▼      │                              I3b placement any, run queue, approvals
   │                     I1 push ◄┘                                │
   │                       │                     ┌─────────────────┼──────────────────┬─────────────┐
   │                       ▼                     ▼                 ▼                  ▼             │
   │                     I2 consent, required  I3c containers    I4 tool registry   I9 chat         │
   │                        grants, presence     + egress proxy    (read cap on       product v1    │
   │                        key (A2)             + transcripts     shared runner        │           │
   │                       ├─► I2b sensors        │                until I3c)           │           │
   │                       ├─► I2c periodic       │                 ├─► I4b connector    │           │
   │                       │   reports            └──► I5 secrets ◄─┘                    │           │
   │                       │                           ├─► I8 identity, shares ──────────┤           │
   │                       │                           └─► I10 workspaces ─► I10b        │           │
   │                       ├─► I6 phone voice  ◄─────────────────────────────────────────┼───────────┤
   │                       ├─► I6b approvals on the phone ◄──────────────────────────────┼───────────┘
   │                       └─► I7 assistant role, locked switch (also I6, G0-4, G0-14)   ▼
   └───────────────────────────────────────────────────────────────────────────────► I11 memory, skills,
                                                                                       schedules, gateways,
                                                                                       brain endpoint
 PoC milestone (owner acceptance, D-32): I1 + I9 + I6 + I6b + I4b
   │
   ▼
 H1–H3 (PoC accepted, I11 blocks in use; operator profile also I10b) ─► H4–H6
```

**Edges.** A1 → I1; A1 → I3a; G0 push items (G0-1, G0-3, G0-8, G0-9 passed; G0-10 decided) → I1; I1 → I2 →
I2b (also G0-6; background answers also G0-11); I2 → I2c (also G0-11); ADR-0004…0008 accepted → I3a → I3b;
I3b → I3c; **I3b → I4**; I4 → I4b; I3c and I4 → I5; I5 → I8, I10; I10 → I10b; I3b → I9; I1, I2, I3b → I6;
I1, I2, I3b (and G0-13 for the device side) → I6b; I2, I6, G0-4 and G0-14 → I7; I8, I9 and ADR-0009 decided → I11;
H0 → ADR-0009 decided; I1, I9, I6, I6b, I4b → PoC; **PoC accepted** and the I11 blocks in use → H1–H3 → H4–H6;
I10b → the operator profile's switch in H4.

**Why I4 no longer waits for I3c.** The registry adds descriptors, validation and the generated MCP endpoint; it
needs the persisted approvals of I3b, not per-run containers. What I3c closes is the shared-runner residual
([security-model.md §2](security-model.md#2-principal-model)): until I3c, an agent that replaces the shared bridge can
act for another session active at the same moment. So that this residual does not grow, **tools newly offered
through the registry to runs on the shared runner are capped at `read` until I3c is deployed**; the 20 existing
names keep their I3a/I3b treatment, and direct-runtime turns and new MCP clients (neither uses the shared runner)
get registry tools in full.

| Step | Content | Repositories | Core release | Entry gate | Exit criterion |
|---|---|---|---|---|---|
| **G0** | Real-device tests on the reference phone: push wake and encrypted payload in Doze (G0-1, G0-3); tap-to-share and background location (G0-2); assistant listing with runtime-enabled components (G0-4a–f); microphone from the remote-loaded UI (G0-5); Wi-Fi name, activity and step permissions (G0-6); crypto with the declared dependencies, also for sealed reports and presence signatures (G0-7); credential backup and restore (G0-8); who can publish to push topics (G0-9; a throwaway test server, never the production server); app framework line (G0-10); background answer and periodic report per capability (G0-11); on-device speech recognition and synthesis (G0-12); keystore key with per-use user authentication, prompt from a notification, attestation (G0-13); the assist entry over the keyguard with the locked-phone switch (G0-14). Pull-request CI for the app. App release tag after a single-sign-on test on a phone | app (spike app and encryption harness in a `test/` branch), operations | none | reference phone named (D-15, decided) | written test report; every G0 item marked pass, fail or changed; ADR-0001 to 0003 and ADR-0014 confirmed against the results |
| **H0** | Read-only inventory of the external agent's actual use | none | none | owner order (D-16, D-25; decided) | **done**: inventory report; ADR-0009 recommended option (owner confirmation D-7b) |
| **I1** | Push to the phone: device registry, device key kind with fence and expiry, enrollment with pairing, native confirmation for origin switch and enrollment, static capability `push`, router audience metadata with resolved recipients, per-endpoint mute; `device-bridge` plugin with one transport; app native bridge with key storage and receiver; UI device list | core (A1, released on its own), device-bridge (new), app, UI | **A1** (released when merged; does not wait for G0) | for the device-bridge plugin, the app and turning on enrollment: G0 push items (G0-1, G0-3, G0-8, G0-9) passed and G0-10 decided; push-server hardening done before the production rollout (private network only, D-2) | a real encrypted notification on the reference phone, read state synchronised across clients, enrollment and revoke work, device keys expire; mixed-version test: enrollment refused until every instance runs A1 |
| **I2** | Grants keyed by `(origin, device_id)` with off/`ask`/`auto` for every capability; asynchronous request queue with sealed responses; audit (one chain per device, anchors, `device_admin_audit`); `ctx.devices`; `device_capability_flags`; required grants with both enforcement levels, grace and exemptions; guardians and delegations; presence key registration and challenges; per-device preferences and quiet hours; app: status list and native grant, requirement, guardian and presence-key screens | core, device-bridge, app, UI | **A2** | I1 | revoke, offline, denied, rate-limit matrix green; an `ask` request answered after 2 min succeeds; origin switch + re-enroll carries no grant and no presence key; `none` requests for medium/high refused; an admin without a grant gets `no_consent` for an adult's location; guardian only after confirmation on the child's device, delegation only after it was shown; requirement matrix green; presence challenge single use, expiry, wrong device refused; mixed-version test: requirement creation refused until every instance runs A2; no value in logs, bus table or backups |
| **I2b** | Battery, network, Wi-Fi name, activity, steps, each with `ask` and `auto` including background answers | device-bridge, app | none (A2) | I2, G0-6 (G0-11 for background) | each sensor with its permission flow; `auto` offered only where G0-11 passed |
| **I2c** | Periodic reports and subscriptions: report worker and interval field in the app, daily summary, subscriptions in the status list, typed latest-report facade; operator switch `DEVICE_PERIODIC_REPORTS_ENABLED` | core (A2 subscription part), device-bridge, app, UI | none (A2) | I2, G0-11 | sequence P1–P10 green on the simulator (overwrite, no history, expiry, cancel on grant off, report refused below the interval, 404 for other identities, replayed older ciphertext detected); one capability reports at its interval over a night on the reference phone; daily summary shows the count |
| **I3a** | Core release B (service accounts of kind `agent` with `users.kind`/`owner`/`owning_plugin`, endpoint keys with path fence, act-as handle, `ctx.secrets`, the tool surface unused until I4); the broker running today's catalog `Tool` classes with a reviewed permission mapping table, write tools forced to `dry_run: true` until I3b; HMAC bridge challenge and per-turn session binding; default profile account; delegated identity in every tool call; `LYNDRIX_API_KEY` and the vault spaces removed; `identity.username` consumer audit | core, ai-assistant (audit also in orchestrator, monitoring, ITSM, entity registry) | **B** | ADR-0004 to 0008 accepted in their revision 2.2 form (not G0); core release A1 released | no Lyndrix credential in the runner; every tool call audited with actor and `on_behalf_of`; consumer audit done |
| **I3b** | Placement `any`, run queue, orphan sweep, persisted approvals (kinds `tool` and `builtin`; the DDL already carries `presence_policy`, `decided_channel`, `decided_device_id`, `presence_challenge_id`), DB streaming | ai-assistant | none (B) | I3a | kill the instance that serves a stream → the client continues on another instance; an approval survives a restart of every instance |
| **I3c** | Per-run containers, egress proxy with host rules, model route through `ModelProvider` and spend reservation, transcript store (`ai_run_transcripts`, [assistant-platform.md §4.5](assistant-platform.md#45-transcript-store)), bridge channel over attach/exec or a per-run Unix socket | ai-assistant (worker, proxy image), operations (runner host) | none (B); a core release if the socket-provider extension is chosen | I3b; operators of runtime, proxy and backups per D-12 (decided) | no model or git credential in any container; cross-run tests green; cold-start figure measured; placeholder pass-through and session-store adapter verified (fallbacks: API keys required; host affinity for runs); the container-host backend passes the conformance suite |
| **I4** | Tool registry: descriptors from the core (prefix `lyndrix`), orchestrator, monitoring, ITSM, entity registry; validation by the broker; mandatory `permission`; reserved and unique `tool_prefix`; the seven tools that are not one route decided per tool (the four core-owned ones in I3a); generated MCP endpoint: existing clients byte-compatible until the PoC is accepted, new clients on endpoint keys of agent accounts (`caller_key_id` approvals); device tools not offered to external MCP clients; **until I3c is deployed, tools newly offered to runs on the shared runner are capped at `read`** | core (descriptor list and its routes, shipped in B), ai-assistant, orchestrator, monitoring, ITSM, entity registry | none | **I3b** | catalog generated; contract tests replay recorded calls of existing clients byte for byte; a plugin without descriptors is not callable; adopter review passed (403 from the route); the shared-runner `read` cap tested; I4 security tests green |
| **I4b** | External tool connector (operator allow-list, operator-set descriptor fields, hash-bound `read` classification, per-tool permission, host rules); connector catalog repository (sync under a lease, admin activation bound to the content hash, agent proposals through `proposal/*` branches); MCP servers per profile (`ai_profile_mcp_servers`, admin policy, review for `house_level`) | connector plugin (new), ai-assistant | none | I4; D-21 (decided) | one home-automation tool used through the broker with approval (PoC item); credential never in a container; default risk `write`; a moved tag is not adopted; an agent proposal cannot activate itself; a per-profile server outside the host allow-list is refused |
| **I5** | Secrets broker and delivery: `ai_secrets`, references, `allowed_uses` (incl. `model_provider` and `git`), substitution, disclosure, audit, destroying delete; popup and key-value editor (part 3); shares between profiles of the same owner; model access as a secret per profile; intake grants | ai-assistant, UI, app (popup) | none (B) | I3c and I4; D-10 | leak tests green; a request fulfilled from the app ends in the vault and the agent sees only the reference; a sub-profile uses its owner's secret through a share and loses it at revoke on every instance; an intake accepts each expected name once and never echoes a value |
| **I6** | Phone voice v1: turn API with server-side locked-turn caps, voice sub-profile, direct runtime, `ModelProvider` and the spend counter if I3c has not built them, speech settings in the app, on-device speech through the bridge, speech connector; no ticket, no voice server instance, no audio WebSocket for phones | ai-assistant, app, UI | none (uses A2 and B) | I1, I2, I3b; for server speech the operator's configuration of the speech connector (no other external gate) | a voice turn on an enrolled, unlocked phone runs as the user's voice sub-profile in the user's own conversation; a `write` call creates an approval shown in the app and cannot be approved by voice; `first_token_ms` p50 below 1.5 s over ≥ 50 turns on the reference setup; an untagged session or one with unmet required grants is refused; the voice entry is not reachable over the keyguard until I7 |
| **I6b** | Approvals on the phone: presence challenges with the preview in `display`, native approval screen from the push, `confirmPresence`, decision with `app_presence`, `destructive_requires_presence` | ai-assistant, app | none (A2 presence facades) | I1, I2 (A2), I3b; G0-13 passed | one destructive approval confirmed with fingerprint or screen lock on the reference phone (PoC item); a replayed, foreign-device, other-user or expired signature and a decision for a changed hash are refused; an approver with a presence key cannot decide a destructive approval through the plain web channel; the approval stays `pending` on every failure |
| **I7** | Android assistant role driven by the runtime capability (opt-out switch, hysteresis); native keyguard screen; native locked-voice screen and the `voice_when_locked` switch | app | none | I2, I6; G0-4 and G0-14 results | listing appears and disappears with the capability, or fallback B documented; switch off: native unlock screen over the keyguard, no WebView; switch on: a locked turn runs with `locked: true`, a read tool works, a `personal` tool and a medium/high device capability are refused, no approval is created, no text on the lock screen |
| **I8** | Every profile as its own service account with lifecycle and its own vault subtree; sub-profiles API; identity API; `ai_profile_approvers`; shares to other users' profiles and share requests | ai-assistant | none (B) | I5 | one profile runs end to end as `agent:` with expiring credentials; a share request is decidable only by the secret's owner; a cross-user share is unusable in runs on behalf of anyone but the grantee profile's owner |
| **I9** | Chat product v1: renderer/composer package, attachments in the DB, roles, sharing, admin metadata view, usage view; conversation privacy setting and `ai_admin_access_audit`; approval popups and notifications in web and app; identity editor UI for what exists | ai-assistant, UI, app | none | I3b | attachments work across instances; an admin cannot read others' content while the setting is off, every read while it is on is audited and listed for the user; chat works in web and app (PoC item) |
| **I10** | Workspaces and tasks on the per-run container backend (workspace volumes host-bound); "allow always" rules; agent-to-agent messages (`ai_profile_peers`, `assistant_agent_message`) | ai-assistant, UI | none | I5 | a task runs end to end in its own container with a branch result; an "allow always" rule never applies to another user or to `none`; an agent message beyond depth 2, in a cycle, to a non-peer or over the pair rate is refused and audited on both sides |
| **I10b** (later) | Engineering environment on a remote development host reached with a brokered SSH key the agent never sees; approvals on | ai-assistant, operations | none | I10; owner order; preconditions of [assistant-platform.md §8.4](assistant-platform.md#84-environments-and-coding-agents) and ADR-0008 | no key material in any run; commands only through the fixed wrapper; prerequisite only of moving the operator profile |
| **I11** | Memory with confirmation and the `MemoryProvider` interface; skills review and profile-scoped skills (D-35); schedules on behalf of their owner and bounded follow-up schedules created by agents; inbound gateway contract with identity mapping, one bot connection under a lease (no WhatsApp); OpenAI-compatible endpoint for house clients; ticket broker for streaming-audio clients | ai-assistant, UI, wall-dashboard | none | I8, I9, ADR-0009 decided | one schedule fires exactly once with 2 instances; a follow-up schedule stops after K rounds; an external memory provider receives only what the user allowed; the endpoint passes the house-client contract test; a replayed ticket is refused on any voice instance |
| **PoC** milestone | Push on the phone (I1); chat in web and app (I9); phone voice as the user with the voice sub-profile (I6); one approval confirmed on the phone (I6b); one home-automation tool through the connector (I4b) | — | — | I1, I9, I6, I6b, I4b | the owner accepts (D-32); only then the D-29 mechanism for existing MCP clients and H1 start |
| **H1–H3** | Shadow profile, secrets moved by intake grants, shadow traffic; per profile class in the order of [assistant-agents.md §6](assistant-agents.md#6-migration-and-cut-over) | ai-assistant, operations | none | PoC accepted; ADR-0009 option confirmed (D-7b); the I11 blocks the profile class uses in use; I4b for external tools | test set equivalent to the live profile; for voice the latency gate (p95 not above the baseline measured in H0 by more than 0.5 s) |
| **H4–H6** | Per-channel switch with rollback, soak, decommission | ai-assistant, operations | none | owner sign-off per step; prerequisites per channel class ([assistant-agents.md §6](assistant-agents.md#6-migration-and-cut-over)); for the operator profile I10b | each switch reversible within minutes; H5: every tool client on its own endpoint key; H6: old definition and plaintext copies removed on the owner's order (D-8) |

Critical paths: **push** = G0 → I1 (with A1 released). **Proof of concept** = A1 → I3a → I3b → I4 → I4b, with I1,
I2, I6, I6b and I9 in parallel. **North star** = A1 → I3a → I3b → I3c → I5 → I8 → I11 → PoC accepted → H1. A1 is
released as soon as it is merged; I3a starts when A1 is released and ADR-0004 to 0008 are accepted, in parallel with
G0 and I1.

**Three core releases (A1, A2, B).**

| Release | Ships with | Contains |
|---|---|---|
| A1 | its own release, released when merged (does not wait for G0), with enrollment switched off by a core setting until the I1 step turns it on; used by I1, required by I3a | device registry, pairing, `UserApiKey.kind` + fence, `user_api_keys.expires_at` + its check in `verify()`, account state `users.disabled_at` (disable/enable API; refused on every login path), session marker on the API identity (`is_session`, `issued_at`), push endpoint record, router audience metadata incl. the resolved recipients, sensitive-topic prefix matching incl. `notification:routed`, the bus noise list wired into `emit`, the notification visibility predicate extracted into one function, cluster version gate; device keys hidden from the users API key list |
| A2 | I2 (subscriptions first used by I2c; presence facades by I6b) | grants with `ask`/`auto` for every capability, asynchronous request queue, `device_audit` + anchors, `device_admin_audit`, `ctx.devices`, `device_capability_flags`; **required grants** (`device_grant_requirements`, `device_requirement_states`, `device_requirement_exemptions`) and their check in `authenticate_request`; **guardians** (`device_guardians`, `device_guardian_delegations`); **subscriptions** (`device_subscriptions`, `device_reports`, `devices.report_intervals`, the confined vault helper for subscriber keys); **presence** (`devices.presence_*`, `device_presence_challenges`, the presence facades); settings `DEVICE_PERIODIC_REPORTS_ENABLED`, `DEVICE_REPORT_MIN_INTERVAL_MINUTES`, `DEVICE_MAX_SUBSCRIPTIONS_PER_DEVICE`, `DEVICE_PRESENCE_CHALLENGE_TTL_SECONDS`, `DEVICE_MAX_OPEN_PRESENCE_CHALLENGES`; the version gate also for requirements, exemptions, guardians, subscriptions and presence keys |
| B | I3a | service accounts of kind `agent` (`users.kind`, `users.owner`, `users.owning_plugin`; username `agent-<profile-id>`), endpoint keys (reserved kind `endpoint`, one or two exact route prefixes), act-as handle, `ctx.secrets`, `ApiIdentity` fields `on_behalf_of`, `via_agent`, `subject`, the tool surface (unused until I4); **revision 3:** account kind `device` (`users.kind = device`, every non-human account with `users.owner`) and **owner routing** in the notification router. If B is already cut when revision 3 is accepted, the two revision 3 additions ship in the next core release before I6b and H4. The device tools are published by the first core release that contains A2 and B's tool surface |

Thin-core check, one sentence each: required grants gate device-tagged sessions in `authenticate_request`, which
only the core controls; guardians and delegations feed the device-owner predicate, one of the core's request checks;
subscriptions are the periodic form of the request channel and hold only ciphertext the core cannot read; presence
keys are key material of an enrolled device and plugins consume only a verdict; the device account kind and owner
routing are identity (who an account is and who answers for it). None carries assistant policy.

The `device-bridge` plugin declares `min_core_version` = A1 for I1 and A2 for I2, I2b and I2c; the assistant
plugin declares A2 for I6b (details: [device-bridge.md §5.7](device-bridge.md#57-core-releases-and-the-version-gate)).
**Cluster version gate:** enrollment, `kind=device` keys, agent-account creation, device-account creation and
`kind=endpoint` key issuance, and from A2 requirements, exemptions, guardians, subscriptions and presence keys, are
refused until every live instance (state not `dead`) reports a core version ≥ the release that carries the
feature; a NULL core version counts as below every release.

Rules for every increment: its own branch and pull request per repository; tests and CI green; code scanning
checked before the pull request; review by an independent reviewer; release by tag; one merge is one deployment
followed by a check; core changes reach production only after sign-off.

## 5. Verification and operations

**G0 definition.**

* **Device:** a current flagship phone on a current Android release, named by the owner, who runs the tests
  (D-15). A second device from another vendor is added before I2 ships, because background behaviour differs
  between vendors.
* **Trial counts:** percentiles need at least 30 wakes over two nights per condition; periodic reports are observed
  over at least one night per capability (G0-11).
* **Who builds what:** the spike app and the encryption harness are built in a `test/` branch of the app
  repository by the implementation team, and installed and run by the owner.
* **Failure:** if the push spike fails and FCM is unacceptable, the owner decides through D-2 and the ADR-0003
  revisit. A failed G0-11, G0-12, G0-13 or G0-14 removes only the feature on that phone (no `auto`/interval for that
  capability, server speech, web approval flow, no locked voice).
* **Push-server hardening** is deployment work (D-12: the owner and the operator); it is outside G0's exit but must
  be done before the I1 production rollout.

**Test layers.**

| Layer | What | Where it runs |
|---|---|---|
| Server protocol | A device simulator drives enrollment, heartbeat, push registration, requests, answers, subscriptions and reports, requirement states, presence challenges, revocation, races | core and plugin test suites, CI |
| Native code | Unit tests with Robolectric for the push receiver, the grant store, key storage, the report worker, requirement screen state, the presence-key store, component enabling and the locked flag | app pull-request CI (delivered in G0) |
| Bridge contract | The TypeScript interface of the native bridge is checked against the Java plugin's method list; the UI gates on `bridge_api` | UI and app CI |
| Contract tests | Recorded calls of existing MCP clients replayed against the generated endpoint, byte for byte (until the PoC is accepted); the turn client against the turn API | ai-assistant CI |
| Security test set | The red-team cases of [security-model.md](security-model.md), section 11 | suites of the increment that ships the control |
| Device checklist | Written steps per increment on the reference device, result recorded with app and core versions | manual, before the release tag |
| Cluster behaviour | Two-instance test bench: request on one instance, answer on the other; runner loss during a run; concurrent approvals; a direct turn whose instance dies; an approval with presence decided on another instance | HA test bench |
| Mixed-version rollout | For every core schema change: one instance on the previous release, one on the new; the version gate holds; a downgrade follows the rollback procedure of [device-bridge.md §5.7](device-bridge.md#57-core-releases-and-the-version-gate) | HA test bench, before A1, A2 and B |
| Load | Run events and streaming with N concurrent runs; event-table growth and polling cost | HA test bench, before I3b ships |
| Latency | `first_token_ms` of direct turns (I6); the brain endpoint against the baseline measured in H0 on a fixed replay set (H3) | reference setup |

**Migration and rollback per increment.** Each increment states its data migration and its rollback before it
ships. Known cases: sessions → conversations (I9), the bot account → default profile account (I3a; rollback: re-enable
the bot account and re-issue its key, the previous plugin version restores the key variable), approvals in
flight at the I3b deploy (expire and are re-requested), schedules getting an owner before they are enabled (I11),
credentials moved by intake grants (H2; the old copies stay valid until H6, D-8).

**Kill switches.** Settings that switch off, without a release: enrollment, device requests,
`DEVICE_PERIODIC_REPORTS_ENABLED`, agent tools, the egress proxy's model route, per-profile MCP servers
(`profile_mcp_enabled`), the speech connector.

**Targets** (confirmed or corrected with G0, I3c and I6 measurements; they are budgets for design, not promises):

| Path | Target |
|---|---|
| Notification, server to phone, phone awake | ≤ 5 s (p95) |
| Notification, phone in Doze | best effort; measured in G0 and stated in the app's help text |
| Sensor request, `auto` | wake ≤ 15 s, read ≤ 20 s; request TTL 60 s (setting) |
| Sensor request, `ask` | request TTL 5 min (setting); the caller gets `pending` first |
| Periodic report | at the set interval (≥ 15 min) or later; within 2 × the interval over a night (G0-11) |
| Phone voice turn | first text chunk below 1.5 s (p50 of `first_token_ms`, I6) on the reference setup |
| Brain endpoint for house clients (voice move, H3) | p95 not above the baseline measured in H0 by more than 0.5 s on a fixed replay set |
| Chat: first token after send | warm: ≤ 3 s plus model latency; cold: ≤ N s, N measured in I3c |

**Operations.** The owner and the operator run every service the design relies on (owner decision D-12); one line
per service:

| Service | Needed from | Notes |
|---|---|---|
| Push server | I1 production rollout | authentication and access rules, version pin, private network in the proof of concept (D-2) |
| Speech services (through the speech connector) | I6, for server speech | used as clients, not changed; endpoint and credential as plugin settings |
| Voice pipeline (ticket verification, handle on brain calls) | I11, for the tablet switch at H4 | no per-phone instances (D-24) |
| Agent runtime and egress proxy | before the I3c rollout | image updates by digest, spend caps |
| Encrypted DB backups | before the I3c rollout | 30-day retention ([security-model.md §8](security-model.md#8-deletion-retention-and-backups)); sized for run transcripts and attachment blobs |
| Runner capacity | before the I3c rollout | containers per host, image cache and disk use |
| Git server for the connector catalog | I4b | branch protection for `proposal/*` credentials |
| External memory service (optional) | I11, per user | isolation per security domain before personal profiles use it |
| Development host | I10b | brokered SSH key, fixed wrapper, firewalled egress |
| Workspace service in the cluster | when it becomes a backend | single sign-on, reviewed templates, conformance suite |

**Cost.** Usage is recorded per run with the acting user and the profile; caps per profile, per user and per
model-access secret are enforced at both model call sites (egress proxy and direct runtime) with spend
reservation; reaching a cap stops the profile and notifies its owner ([security-model.md](security-model.md),
section 9).

## 6. What is deliberately not designed yet

* report intervals below 15 minutes and continuous sensor streams (would need a permanently visible foreground
  service);
* requirement enforcement for browser sessions on other machines; enforcing key attestation for presence keys;
  WebAuthn or passkeys for approvals in a browser on another machine;
* PIN elevation on phones (prepared through the presence verdict, D-31); "full access while locked" (D-33);
* FCM, including the embedded FCM distributor; iOS; a public push path or Matrix as a notification provider
  (D-2, D-2b);
* subscriptions created by a model tool (v1: only on the user's action);
* code environments beyond the per-run container: Kubernetes-native and workspace-manager backends (D-20), each
  after the conformance suite; the development host is I10b;
* other model providers (I12, D-23) behind the `ModelProvider` interface;
* a streaming-audio voice client for humans through the ticket broker (only by a separate decision);
* sharing per-profile MCP servers; sharing workspace secrets through shares;
* `ai_findings` and `ai_workspace_links` (beyond I10); OpenAI-style routes beyond `chat/completions`;
* embeddings.

Each is listed in its part's "later" section with the constraints already known. They must not grow the scope of
an increment.

## 7. Decisions for the owner

Numbers are stable (no renumbering). Each row states the owner's answer in neutral words ("decided: …") or the
default that applies until the owner decides ("open, default: …"). The decision tables of the part documents agree
with this table; the map from each decision to the sections that apply it is
[security-model.md, Appendix D](security-model.md#appendix-d-owner-decision-map).

| # | Decision | Status | Part |
|---|---|---|---|
| D-1 | May an administrator or a parent see another adult's or a child's sensor values? | decided: an adult's values reach anyone, administrators included, only through a grant that person confirmed on the device; administrators see metadata and revoke; a child's values reach the assigned guardian (confirmed once on the child's device, visible to the child) and an administrator who is not the guardian only through the guardian's delegation | 1 |
| D-2 | Must push work outside the private network? | decided: the proof of concept pushes only inside the private network; later a public push endpoint or Matrix | 1 |
| D-2b | Is Matrix meant as a push path to the phone (transport of device requests)? | open, default: no; Matrix is a notification-provider or chat-gateway candidate (I11 or later) | 1, 2 |
| D-3 | Device-side consent; may the server require grants? | decided: device-local consent stays and the server switches nothing on; it may request and require a grant, which the person confirms in the app; hard enforcement per requirement ("app locked" or "sign-in blocked") | 1 |
| D-4 | Periodic sensor reports | decided: configurable, opt-in per sensor, interval in minutes set in the app (floor 15 minutes); operator switch, default off | 1 |
| D-5 | Answer in the background (`auto`) or after a tap (`ask`) | decided: every capability may answer in the background when the person picks `auto`; `ask` stays preselected for medium and high capabilities | 1 |
| D-6 | PIN or approval on phones | decided: confirmation through the hardware keystore with screen lock or fingerprint, bound to the account signed in on the device (presence key) | 1 |
| D-7 | Target for the external agent | decided: it moves completely into the plugin and stays the brain there, also for voice; an API bridge is not an end state | 3 |
| D-7b | Which option of ADR-0009 gets there | open, default: rebuild on the plugin runtime in stages by profile class (voice house profile and API consumers, then the elevated voice profile, the chat operator profile last); the managed upstream worker only as a time-boxed fallback for the operator profile | 3 |
| D-8 | Moving credentials out of the external agent's files | decided: step by step through the API into the vault (intake grants), no rotation unless the owner orders it; old copies removed at H6 on the owner's order | 2, 3 |
| D-9 | Bot and service tokens | decided: one token per profile; the assistant's conversational bot gets its own token, the notifier keeps its own; one consumer per token | 2 |
| D-10 | Disable HTTP Basic on the API | decided: yes (token authentication exists); until then excluded from enrollment, fulfilment and approval routes | 2, 3 |
| D-11 | Model credentials | decided: model access per profile as a secret with the sink `model_provider`, shareable, with caps on the profile and on the secret; the I3c pass-through check for the subscription kind stays | 2 |
| D-12 | Who runs the operated services | decided: the owner and the operator run every service (push server, speech services, optional external memory service, runner and egress proxy, encrypted backups) | all |
| D-13 | Location data to the external model provider | decided: only after the user's explicit opt-in, per-user setting `location_to_model` (`off` default, `coarse`, `precise`) | 1, 2 |
| D-14 | Where transcripts, memory and skills live | open, see [ADR-0012](adr/0012-storage-of-transcripts-memory-skills-files.md) (proposed); until decided the database, with `ai_run_transcripts` as designed for I3c | 2, 3 |
| D-15 | Reference phone and who runs the device checklists | decided: a current flagship phone on a current Android release, named by the owner; the owner tests | 1 |
| D-16 | How the inventory H0 may read the external agent's use | decided: read access granted for a read-only inventory; H0 has run | 3 |
| D-17 | Administrator access to conversation content | decided: metadata only, unless the user switches on `share_content_with_admins`; every read audited and listed for the user | 2 |
| D-18 | Device identity for shared devices; agent identities | decided: shared devices (wall tablets, kiosks) get their own device account with a human owner, in which the house assistant runs from the switch; phones run as the signed-in user (D-28); agent-to-agent inside Lyndrix; identity details editable in the UI | 1, 2, 3 |
| D-19 | Voice over the lock screen | decided: configurable per user on the device (`voice_when_locked`, default off); locked turns capped (D-33) | 1, 2 |
| D-20 | Code environments | decided: container host in v1; the backend contract keeps Kubernetes-native and a workspace manager switchable; development host as I10b (later) | 2 |
| D-21 | External tools | decided: connector catalog in a git repository, extendable by agents through proposals; MCP servers per user profile, restrictable by the admin | 2, 3 |
| D-22 | WhatsApp gateway | decided: dropped, not planned | 2, 3 |
| D-23 | Other model providers | decided: everything on the supported model family first; a `ModelProvider` interface now; other providers later (I12) | 2, 3 |
| D-24 | Speech on the phone | decided: on-device speech where the phone can, a voice selector in the app, a speech connector to the operator's speech services; no per-phone voice server instances | 1, 2 |
| D-25 | Run the read-only inventory H0 now | decided: yes; H0 has run | 3 |
| D-26 | Credential hand-over between profiles and users | decided: shares (a reference grant, never a copy), set per secret through `share_policy`; same owner in I5, other users and agent-requested shares in I8 | 2, 3 |
| D-27 | Where approvals are decided | decided: only in Lyndrix (web UI or app, device-confirmed with the presence key on the phone); never in chat gateways; approvers per profile; notifications of non-human accounts reach their owner | 1, 2 |
| D-28 | Phone voice principal | decided: the app runs in the rights context of the signed-in user, as a voice sub-profile with a small fast model on the direct runtime | 1, 2 |
| D-29 | Existing MCP clients and the external agent before the cut-over | decided: nothing changes for them until the owner accepts the proof of concept; then the revision 2.2 mechanism (key expiry at the cut-over date, audited extension) | 2, 3 |
| D-30 | Notification content in pushes | decided: content may be shown; secret values never; the `sensitive` flag stays for operators | 1, 2 |
| D-31 | Critical actions on phones in v1 | decided: approvals (device-confirmed where a presence key exists); PIN prepared, not wired | 1, 2 |
| D-32 | Scope of the proof of concept | open, default: push on the phone (I1), chat in web and app (I9), phone voice as the user (I6), one approval confirmed on the phone (I6b), one home-automation tool through the connector (I4b) | all |
| D-33 | Locked phone | open, default: yes, capped at `read` without personal data; "full access while locked" later | 1, 2 |
| D-34 | Connector changes proposed by an agent | open, default: yes, merged by a human and activated by an admin | 2 |
| D-35 | Profile-scoped skills editable by the profile's own agent | open, default: yes, versioned, pending after untrusted input, daily edit cap | 2, 3 |
| D-36 | What is not moved at the cut-over | open, default: retire dormant per-person profiles on another provider, a helper profile used on two days, a home-automation conversation adapter without traffic, the unused messenger and the unused board feature | 3 |
