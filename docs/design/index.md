# Assistant platform and device bridge: design overview

> **Status:** design proposal, **revision 2.2 — three review rounds applied; no open critical finding or blocker;
> implementation starts after the owner's approval.** Not implemented.
> Revision 1 went through an independent security review and an independent architecture review; both returned
> "not ready". Revision 2 applied every finding and recorded the large decisions as ADRs. A second pair of
> independent reviews of revision 2 followed; revision 2.1 applied their findings. A third pair verified
> revision 2.1 and found no critical finding and no blocker; revision 2.2 applies their findings and the
> supervisor's decisions on them. Each document ends with a "review finding → where addressed" table; the maps for
> the second and third reviews are [security-model.md, Appendix B](security-model.md#appendix-b-review-2-finding-map)
> and [Appendix C](security-model.md#appendix-c-review-3-finding-map). Nothing described here exists in code unless
> a section says "current state".

## 1. What this program delivers

Three connected parts, built in small increments:

| Part | Outcome | Document |
|---|---|---|
| 1. Device bridge | Push notifications on the phone through the Lyndrix app; device sensors on demand (location first) under device-side consent; the assistant by voice on the phone; the app listed as Android digital assistant only while a plugin uses that feature | [device-bridge.md](device-bridge.md) |
| 2. Assistant platform | The AI-Assistant plugin becomes a chat platform: conversations for several users, workspaces and tasks, a tool registry fed by plugins and the core, an external tool connector, a secrets broker, one execution backend, gateways, the voice home | [assistant-platform.md](assistant-platform.md) |
| 3. Agents | Secrets delivered by a popup or a key-value editor straight into the vault; one service account per agent profile; integration of the external agent now running beside Lyndrix, with a cut-over plan | [assistant-agents.md](assistant-agents.md) |
| Cross-cutting | Trust model, principal model, enforcement points, data classification, fail-closed rules, cluster-safe transitions, audit, retention, quotas, runbooks, security test set | [security-model.md](security-model.md) |

## 2. Principles

1. **The core stays thin.** It gets generic building blocks only: a device registry with consent and a request
   queue, an account state (`disabled_at`), service accounts with expiring keys and in-process act-as handles, a
   vault API confined to the calling plugin, and two zero-knowledge indexes (device capabilities, AI tools).
   Product logic lives in plugins.
2. **API first, agent neutral.** Every capability is a backend API. The React UI, the app and an agent are
   clients of the same API; the caller's identity is derived by the core, never asserted by the caller.
3. **An agent never exceeds the human it acts for**, and no credential that authorizes Lyndrix calls is placed in a
   process the agent controls, except a path-fenced endpoint key of an agent account for an external MCP client
   and, until H6, the keys of existing MCP clients ([security-model.md](security-model.md), sections 1–3).
4. **Privacy by construction.** Sensors are off until the owner switches them on *on the device*, per backend
   origin and enrollment; the server can only switch off. Sensor values are not logged, not put on the event bus,
   and not kept.
5. **No plugin needs another plugin.** Cross-plugin features degrade: without a push transport notifications stay
   in the bell, without the PIN plugin there is no elevation, without the assistant plugin there is no voice.
6. **One runtime, one execution backend, one plan.** The assistant keeps one agent runtime and starts with one
   execution backend; further backends are added only when a named precondition is met.
7. **Verify before building.** Device behaviour that documentation cannot settle is tested on a real phone first
   (G0); vendor behaviour that documentation does not state is a verification item of the increment that needs it.

## 3. Decision records

| ADR | Decision | Status |
|---|---|---|
| [0001](adr/0001-device-registry-and-consent-in-core.md) | Device registry, consent and request queue in the core, minimal; runtime capability flags in one core table; transports, sensor schemas and voice in plugins; no inbox in the core | accepted |
| [0002](adr/0002-device-credential.md) | A device credential is a scoped user API key of a reserved kind with an expiry, accepted only on the device's own routes; grants are keyed by origin and enrollment | accepted |
| [0003](adr/0003-push-transport.md) | UnifiedPush with a self-hosted server; every message RFC 8291-encrypted (sensor wakes carry no request content); FCM deferred | accepted |
| [0004](adr/0004-principal-model.md) | The actor is derived by the core; agents act through in-process act-as handles (agent ∩ user ∩ scopes, `username` = agent); one audit envelope | accepted |
| [0005](adr/0005-agent-identity.md) | Agent identity is a core service account of kind `agent` with expiring scoped keys and act-as handles; one account per assistant profile | accepted |
| [0006](adr/0006-secret-references-and-broker.md) | Secrets are references bound to allowed uses (host, method, path); values are substituted by the broker outside the agent's process | accepted |
| [0007](adr/0007-assistant-placement.md) | Assistant control plane on every instance; execution claimed from a database run queue by runner instances; transcripts in the database, workspaces host-bound in v1 | accepted |
| [0008](adr/0008-execution-backend.md) | One execution backend interface; per-run containers on the runner host first, with an egress proxy contract; cluster jobs and workspace services later, each behind a precondition | accepted |
| [0009](adr/0009-hermes-integration.md) | Integration of the external agent: decided after the inventory (H0); lean is a scoped rebuild on the plugin's runtime | proposed, owner decision |
| [0010](adr/0010-voice-home.md) | The voice session broker and the chat endpoint for the voice pipeline live in the AI-Assistant plugin | accepted |
| [0011](adr/0011-tool-registry.md) | Plugins and the core publish tool descriptors; the core only indexes; the assistant's broker validates descriptors and enforces policy, approval, elevation and audit | accepted |

"Accepted" means: decided within this design by the program's supervisor after the reviews. The design as a
whole still needs the owner's approval before implementation starts (section 7). The I3a entry gate requires
ADR-0004 to 0008 accepted in their revision 2.2 form and core release A1 released.

## 4. Integrated plan

One dependency graph. Arrows are hard dependencies; everything else can run in parallel. The list of edges
below the graph is the normative form.

```
 Owner track              Device track                          Assistant track

 H0 inventory (now)       core release A1 ─────────────────────► I3a core B + broker on today's catalog
   │                      (own release, released when merged)      (also needs ADR-0004..0008 accepted)
   │                        │    G0 spikes + app PR CI             │
   │                        │    (parallel to A1)                  ▼
   │                        │      │                             I3b placement any, run queue, approvals,
   ▼                        ▼      ▼                                 DB streaming
 ADR-0009 decided (D-7)   I1 push (device-bridge, app,             │                     │
   │ scopes I11, H1           enrollment)                          ▼                     ▼
   │                        │                                    I3c containers        I9 chat product v1
   │                        ▼                                    + egress proxy          │
   │                      I2 consent + location (A2)             + transcript store      │
   │                        │      ─► I2b sensors                  │                     │
   │                        │                                      ▼                     │
   │                        │                                    I4 tool registry        │
   │                        │                                      ─► I4b connector      │
   │                        │                                      ─► I5 secrets ─► I8   │
   │                        │                                           └─► I10   │      │
   │                        ▼                                                     │      │
   │                      I6 voice (needs I1, I2, I3b, external gate)             │      │
   │                        │                                                     │      │
   │                        ▼                                                     ▼      ▼
   │                      I7 assistant listing (needs I2, I6, G0-4)              I11 memory, skills,
   └───────────────────────────────────────────────────────────────────────────►    schedules, gateways,
                                                                                    brain endpoint
                                                                                      │
                                                                                      ▼
                                                    H1–H3 (C-scoped: need the I11 blocks in use, I4b) ─► H4–H6
```

**Edges.** A1 → I1; A1 → I3a; G0 (push items G0-1, G0-3, G0-8, G0-9; G0-10 decided) → I1; I1 → I2 → I2b
(also G0-6); ADR-0004…0008 accepted → I3a → I3b → I3c → I4 → I4b, I5; I5 → I8, I10; I3b → I9; I1, I2, I3b and
the external gate → I6; I2, I6 and G0-4 → I7; I8, I9 and ADR-0009 decided → I11; H0 → ADR-0009 decided;
I11 blocks in use and I4b (C-scoped) → H1–H3 → H4–H6.

| Step | Content | Repositories | Core release | Entry gate | Exit criterion |
|---|---|---|---|---|---|
| **G0** | Real-device tests on the reference phone: push wake and encrypted payload in Doze (G0-1, G0-3); tap-to-share and background location (G0-2); assistant listing with runtime-enabled components (G0-4a/b/c/e device checks, G0-4d confirm); which activity shows over the keyguard (G0-4f); microphone from the remote-loaded UI (G0-5); Wi-Fi name, activity and step permissions (G0-6); crypto with the declared dependencies (G0-7); credential backup and restore (G0-8); who can publish to push topics – delivery when the core publishes with its own token and anonymous publishing is denied (G0-9; test server: a throwaway push server with authentication on a development host, defined in the spike branch by the implementation team, never the production server). Decision on the app framework line: stay on 7.x, or move to a patched release and configure the trusted origin (G0-10). Pull-request CI for the app. App release tag after a single-sign-on test on a phone | app (spike app and encryption harness in a `test/` branch), operations | none | reference phone named (D-15) | written test report; every G0 item marked pass, fail or changed; ADR-0001 to 0003 confirmed against the results |
| **H0** | Read-only inventory of the external agent's actual use, by the method the owner picks | none | none | owner order (D-16 method, D-25 timing) | inventory report; ADR-0009 decided (D-7) |
| **I1** | Push to the phone: device registry, device key kind with fence and expiry, enrollment with pairing (per-source pools, 8-digit codes), native confirmation for origin switch and enrollment, static capability `push`, router audience metadata with resolved recipients, per-endpoint mute; `device-bridge` plugin with one transport; app native bridge with key storage and receiver; UI device list | core (A1, released on its own), device-bridge (new), app, UI | **A1** (released when merged; does not wait for G0) | for the device-bridge plugin, the app and turning on enrollment: G0 push items (G0-1, G0-3, G0-8, G0-9) passed and G0-10 decided; push-server owner named (D-12) and hardening done before the production rollout | a real notification on a real phone, read state synchronised across clients; mixed-version test green |
| **I2** | Grants keyed by `(origin, device_id)` with device-side authority; asynchronous request queue with sealed responses; audit; `ctx.devices`; `device_capability_flags`; status list; location (`ask` default, `auto` opt-in); per-device preferences and quiet hours | core, device-bridge, app, UI | **A2** | I1 | revoke, offline, denied, late-answer matrix green on the simulator and the phone; an `ask` request answered after 2 min succeeds; origin switch + re-enroll carries no grant |
| **I2b** | Battery, network, Wi-Fi name, activity, steps | device-bridge, app | none | I2, G0-6 | per capability: checklist green |
| **I3a** | Core release B (service accounts of kind `agent` with `users.kind`/`owner`/`owning_plugin`, endpoint keys with path fence, act-as handle, `ctx.secrets`, the tool surface unused until I4); the broker running today's catalog `Tool` classes as code with a reviewed permission mapping table, write tools forced to `dry_run: true` until I3b; HMAC bridge challenge and per-turn session binding; default profile account; delegated identity in every tool call; `LYNDRIX_API_KEY` and the vault spaces removed; audit of `identity.username` consumers in the plugins that get tools. Runs still on the existing runner | core, ai-assistant (audit also in orchestrator, monitoring, ITSM, entity registry) | **B** | ADR-0004 to 0008 accepted in their revision 2.2 form (not G0); core release A1 released | no Lyndrix credential in the runner; every tool call audited with actor and `on_behalf_of`; consumer audit done |
| **I3b** | Placement `any`, run queue, orphan sweep, persisted approvals (kinds `tool` and `builtin`), DB streaming | ai-assistant | none (B) | I3a | kill the instance that serves a stream → the client continues on another instance; an approval survives a restart of every instance |
| **I3c** | Per-run containers, egress proxy, transcript store (SDK session-store adapter → `ai_run_transcripts`, [assistant-platform.md §4.5](assistant-platform.md#45-transcript-store)), bridge channel over attach/exec or a per-run Unix socket | ai-assistant (worker, proxy image), operations (runner host) | none (B); a core release if the socket-provider extension is chosen | I3b; D-12 owners for runtime, proxy and backups named before the rollout | no model or git credential in any container; cross-run tests green; cold-start figure measured; placeholder pass-through and session-store adapter verified (fallbacks: API keys required; host affinity for runs) |
| **I4** | Tool registry: descriptors from the core (own list, prefix `lyndrix`), orchestrator, monitoring, ITSM, entity registry; validation by the broker; mandatory `permission` as a non-empty list; reserved and unique `tool_prefix`; preview and result shaping in the owning route (seven tools decided per tool: the four core-owned ones in I3a, before B); generated MCP endpoint with the frozen contract for existing clients (one definition, keys expire at the planned H6 date) and endpoint keys of agent accounts for new clients (`caller_key_id` approvals); device tools not offered to external MCP clients | core (descriptor list), ai-assistant, iac-orchestrator, monitoring, ITSM, entity registry | none (the tool surface and the core routes it needs ship in B; the core-owned tools are decided in I3a) | I3c | generated catalogue replaces the hard-coded one; the 20 names served with unchanged arguments to existing clients; I4 security tests green |
| **I4b** | External tool connector: a plugin that publishes descriptors for operator-configured external MCP servers or REST APIs; only name, description and schema come from the remote side; operator allow-list; credentials stay in the connector or go through `allowed_uses`; risk floor `write` until classified `read` (classification bound to a hash) | external tool connector (new plugin), ai-assistant | none | I4; D-21 | one external tool used through the broker with approval; remote descriptions and results handled as untrusted input |
| **I5** | Secret popup and key-value editor (scopes `agent` and `workspace`; `agent`-scope secrets usable only on behalf of the profile owner unless the owner opts in); broker substitution with allowed uses (methods, paths, `secret_sink`) | ai-assistant, UI, app (popup) | none (B) | I4; D-10 | leak tests green |
| **I6** | Voice session broker (`POST …/voice/tickets` for human web sessions with a device tag and for kiosk endpoint keys mapped to one tablet `client_id`; `POST …/voice/sessions {ticket}` consumes the `jti` in `ai_voice_ticket_jti`; `GET …/voice/jwks`) in the assistant plugin; push-to-talk on the phone. An enrolled phone is one more client of the existing voice pipeline, at house level like a wall tablet (D-28); the voice-session handle is issued now and used by the plugin's brain only from I11 / H4. External gate: (1) push-to-talk message, (2) ticket verification and JWKS fetch in the voice server, (3) one voice client instance per device or a multi-client voice server (D-24), owner per D-12 | ai-assistant, wall-dashboard, app, UI, external voice stack | none (uses B) | I1, I2, I3b, external gate | a voice turn on an enrolled, unlocked phone through the existing brain at house level; a replayed ticket is refused; a session without a device tag gets no phone ticket; the voice entry is not reachable over the keyguard (the assist components stay disabled until I7); the native unlock screen is I7 content and an I7 exit criterion |
| **I7** | Android assistant listing driven by the runtime capability (opt-out switch on the device, default offered; hysteresis); voice over the lock screen off (D-19) | app | none | I2, I6; G0-4 results | the app appears in and disappears from the system list with the capability, or the accepted fallback is documented; over the keyguard the native unlock screen shows and no WebView starts |
| **I8** | Every profile as its own service account with lifecycle and its own vault subtree; audit envelope everywhere | ai-assistant | none (B) | I5 | one profile runs end to end as `agent:` with expiring credentials |
| **I9** | Chat product v1 | ai-assistant, UI, app | none | I3b | see [assistant-platform.md](assistant-platform.md) |
| **I10** | Workspaces and tasks on the per-run container backend (workspace volumes host-bound, `ai_workspaces.runner_host`); "allow always" rules (`ai_approval_rules`) bound to deciding user, profile and workspace | ai-assistant, UI | none | I5 | see [assistant-platform.md](assistant-platform.md) |
| **I11** | Memory, skills, schedules (on behalf of their owner; each fire re-checks profile access), gateways (identity mapping from a web session), OpenAI-compatible endpoint (`chat/completions`; from the switch it serves voice-session handles: D-18 per-user behaviour, `read` cap, no approval from voice) | ai-assistant, UI | none | I8, I9, ADR-0009 decided | see [assistant-platform.md](assistant-platform.md) |
| **H1–H6** | Shadow run, switch per channel with rollback, soak, decommission | ai-assistant, operations | none | H1–H3: D-7; for C-scoped the I11 blocks in use and I4b; H4–H6: owner sign-off, D-8, D-9 | see [assistant-agents.md](assistant-agents.md) |

Critical paths: **push** = G0 → I1 (with A1 released). **North star** = A1 → I3a → I3b → I3c → I4 → I5 → I8 → I11 → H1. A1 is
released as soon as it is merged; I3a starts when A1 is released and ADR-0004 to 0008 are accepted, in parallel
with G0 and I1. H0 runs from the start.

**Three core releases (A1, A2, B).**

| Release | Ships with | Contains |
|---|---|---|
| A1 | its own release, released when merged (does not wait for G0), with enrollment switched off by a core setting until the I1 step turns it on; used by I1, required by I3a | device registry, pairing, `UserApiKey.kind` + fence, `user_api_keys.expires_at` + its check in `verify()`, account state `users.disabled_at` (disable/enable API; sessions and keys of a disabled account are refused; also used by agent accounts), session marker on the API identity (`is_session`, `issued_at`), push endpoint record, router audience metadata incl. the resolved recipients, sensitive-topic prefix matching incl. `notification:routed`, the bus noise list wired into `emit` with prefix matching (checked before the sensitive branch), the notification visibility predicate (incl. mute and recipient enumeration) extracted into one function, disabled accounts refused on every login path (HTTP Basic, LDAP/OIDC, UI session), cluster version gate; device keys hidden from the users API key list |
| A2 | I2 | grants, asynchronous request queue, audit, `ctx.devices`, `device_capability_flags` |
| B | I3a | service accounts of kind `agent` (`users.kind`, `users.owner`, `users.owning_plugin`; username `agent-<profile-id>`; human usernames without `:` and not starting with `agent-`), endpoint keys (reserved kind `endpoint`, an allow-list of one or two exact route prefixes of the issuing plugin, never a plugin-wide prefix, fenced in `authenticate_request`), act-as handle (`ctx.service_accounts.act_as`, single use per HTTP request, `ApiIdentity.method = "act_as"`, in-process only), `ctx.secrets` (confined, destroying delete), `ApiIdentity` fields `on_behalf_of` (bare username), `via_agent` and the helper `subject`, the tool surface (`ai_tools_route`, `tool_prefix`, `GET /api/ai/tools`, the core's own descriptor list), unused until I4. The device tools are published by the first core release that contains A2 and this surface |

The `device-bridge` plugin declares `min_core_version` = A1 for I1 and A2 for I2 (details: [device-bridge.md §5.7](device-bridge.md)). **Cluster version gate:**
enrollment, `kind=device` keys, agent-account creation and `kind=endpoint` key issuance are refused until every live instance (state not
`dead`) reports a core version ≥ the release that carries the feature; a NULL core version counts as below every
release.

Rules for every increment: its own branch and pull request per repository; tests and CI green; code scanning
checked before the pull request; review by an independent reviewer; release by tag; one merge is one deployment
followed by a check; core changes reach production only after sign-off.

## 5. Verification and operations

**G0 definition.**

* **Device:** the reference phone (model, Android version) is an entry item (D-15). A second device from another
  vendor is added before I2 ships, because background behaviour differs between vendors.
* **Trial counts:** percentiles need at least 30 wakes over two nights per condition.
* **Who builds what:** the spike app and the encryption harness are built in a `test/` branch of the app
  repository by the implementation team, and installed and run by the owner.
* **Failure:** if the push spike fails and FCM is unacceptable, the owner decides through D-2 and the ADR-0003
  revisit.
* **Push-server hardening** is deployment work with its own owner (D-12); it is outside G0's exit but must be done
  before the I1 production rollout.

**Test layers.**

| Layer | What | Where it runs |
|---|---|---|
| Server protocol | A device simulator drives enrollment, heartbeat, push registration, requests, answers, revocation, races | core and plugin test suites, CI |
| Native code | Unit tests with Robolectric for the push receiver, the grant store, key storage, component enabling | app pull-request CI (delivered in G0) |
| Bridge contract | The TypeScript interface of the native bridge is checked against the Java plugin's method list; the UI gates on `bridge_api` | UI and app CI |
| Security test set | The red-team cases of [security-model.md](security-model.md), section 11 | suites of the increment that ships the control |
| Device checklist | Written steps per increment on the reference device, result recorded with app and core versions | manual, before the release tag |
| Cluster behaviour | Two-instance test bench: request on one instance, answer on the other; runner loss during a run; concurrent approvals | HA test bench |
| Mixed-version rollout | For every core schema change: one instance on the previous release, one on the new; the version gate holds; a downgrade is refused by the rollback procedure of [device-bridge.md §5.7](device-bridge.md#57-core-releases-and-the-version-gate) (device keys and disabled accounts handled first) | HA test bench, before A1, A2 and B |
| Load | Run events and streaming with N concurrent runs; event-table growth and polling cost | HA test bench, before I3b ships |

**Migration and rollback per increment.** Each increment states its data migration and its rollback before it
ships. Known cases: sessions → conversations (I9), the bot account → default profile account (I3a; rollback: re-enable
the bot account and re-issue its key, the previous plugin version restores the key variable), approvals in
flight at the I3b deploy (expire and are re-requested), schedules getting an owner before they are enabled (I11).

**Kill switches.** Settings that switch off, without a release: device requests, agent tools, the egress proxy's
model route.

**Targets** (confirmed or corrected with G0 and I3c measurements; they are budgets for design, not promises):

| Path | Target |
|---|---|
| Notification, server to phone, phone awake | ≤ 5 s (p95) |
| Notification, phone in Doze | best effort; measured in G0 and stated in the app's help text |
| Sensor request, `auto` | wake ≤ 15 s, read ≤ 20 s; request TTL 60 s (setting) |
| Sensor request, `ask` | request TTL 5 min (setting); the caller gets `pending` first |
| Voice turn on the phone, end of speech to first audio | not slower than the wall tablets on the same network by more than 0.5 s (baseline measured in G0) |
| Chat: first token after send | warm: ≤ 3 s plus model latency; cold: ≤ N s, N measured in I3c |

**Operations.** Each service the design relies on needs one named owner for patching, backup and failures
before the increment that depends on it ships (D-12):

| Service | Needed from | Notes |
|---|---|---|
| Push server | I1 production rollout | authentication and access rules, version pin, reachability decision (D-2) |
| Voice pipeline and per-device voice instances | I6 | push-to-talk protocol change, ticket verification, one instance per phone or a multi-client server (D-24) |
| Agent runtime and egress proxy | before the I3c rollout | image updates by digest, spend caps |
| Encrypted DB backups | before the I3c rollout | 30-day retention ([security-model.md §8](security-model.md#8-deletion-retention-and-backups)); sized for run transcripts and attachment blobs |
| Runner capacity | before the I3c rollout | containers per host, image cache and disk use |
| External memory service | H1 | isolation per security domain before personal profiles use it |
| Workspace service in the cluster | when it becomes a backend | single sign-on, reviewed templates, an owner |

**Cost.** Usage is recorded per run with the acting user and the profile; caps per profile and per user are
enforced at the egress proxy with spend reservation; reaching a cap stops the profile and notifies its owner
([security-model.md](security-model.md), section 9).

## 6. What is deliberately not designed yet

* scheduled sensor reads (D-4);
* FCM, including the embedded FCM distributor (deferred; the provider would see ciphertext and timing);
* iOS;
* PIN elevation on phones (D-6); voice over the lock screen (D-19);
* agent-to-agent secret hand-over, flow C (D-26);
* code environments beyond the per-run container: dev host, Coder and Kubernetes sandboxes (D-20), each with its
  preconditions;
* a provider abstraction for models of other providers (D-23);
* "allow always" approval rules until I10;
* `ai_findings` and `ai_workspace_links` (beyond I10); OpenAI-style `/v1/runs` routes (only `chat/completions`);
* embeddings.

Each is listed in its part's "later" section with the constraints already known. They must not grow the scope of
an increment.

## 7. Decisions for the owner

The design uses the stated default until the owner decides otherwise. Details are in the part named.

| # | Decision | Default used | Part |
|---|---|---|---|
| D-1 | May an administrator or a parent see another adult's location? A child's? | Adults: never, administrators only revoke. Children: named parents per child, confirmed once on the child's device, visible to the child | 1 |
| D-2 | Must push work outside the home network? | Internal only at first and stated in the app; payloads are encrypted either way | 1 |
| D-3 | Device-side consent for sensitive capabilities (the phone must be in hand to switch on; the server can only switch off) | Yes | 1 |
| D-4 | Periodic (scheduled) location | Not in v1 | 1 |
| D-5 | Answer silently in the background (`auto`, needs "all the time" location and a battery exemption) or after a tap (`ask`) | `ask` by default, `auto` as explicit opt-in | 1 |
| D-6 | PIN elevation on phones | Not in v1 | 1 |
| D-7 | External agent: managed upstream worker or scoped rebuild on the plugin's runtime | Decide after H0 with the ADR-0009 criteria; lean scoped rebuild, worker only as a time-boxed bridge | 3 |
| D-8 | Rotate every credential migrated out of the external agent's plain files at cut-over | Yes, ordered per channel by the owner | 3 |
| D-9 | Chat bot: one token shared by the notification plugin and the assistant, or two bot applications | Two bot applications: the notifier keeps its own, the assistant gets the conversational one; one consumer per token | 2 |
| D-10 | Disable HTTP Basic on the API | Yes before I5; until then excluded from enrollment, fulfilment and approval routes | 2, 3 |
| D-11 | Model credentials: one API key per profile with a spend cap, or subscription logins | Recommendation: API key per profile with a monthly cap. Does not gate I3: the proxy substitutes either kind; a failed pass-through check for the subscription kind in I3c makes API keys mandatory | 2 |
| D-12 | Owners for the push server, the memory service, the agent runtime and egress proxy, the workspace service, the encrypted backups and the per-device voice instances | One named owner each, before the increment that depends on it: push server before the I1 production rollout; voice instances before I6; runtime, proxy and backups before the I3c rollout | all |
| D-13 | Location data to the external model provider | Only coarse or place-name summaries, opt-in per person | 1, 2 |
| D-14 | Where transcripts, memory and skills live | In the Lyndrix database | 2, 3 |
| D-15 | Reference phone (model, Android version) and who runs the device checklists | G0 entry item; the owner's phone, checklists run by the owner | 1 |
| D-16 | How the inventory H0 may read the external agent's actual use without changing it | The owner runs the upstream export and status commands and hands over a redacted result | 3 |
| D-17 | Administrators see only metadata of other people's conversations (today they can read all sessions) | Yes, from I9 | 2 |
| D-18 | Phone voice runs in the name of the phone's user (own conversation, read level, a write call creates no approval) instead of house level, from the switch of the voice channel to the plugin endpoint (I11 / H4) | Yes, from the switch | 1, 2 |
| D-19 | Voice over the lock screen | Off in v1 | 1 |
| D-20 | Code environments in v1: container sandbox only; dev host, Coder, Kubernetes later | Later | 2 |
| D-21 | External tools (home automation, task tracker, code hosting) through an external tool connector, increment I4b | Yes | 2, 3 |
| D-22 | Second messenger gateway at cut-over | Drop unless H0 shows use | 3 |
| D-23 | Profiles on another provider's models | Move to supported models; provider abstraction later | 3 |
| D-24 | Voice instances: one per phone for the first phones, or a multi-client voice server first | One per phone | 1 |
| D-25 | Run the read-only inventory H0 now, parallel to G0 | Yes | 3 |
| D-26 | Agent-to-agent secret hand-over (flow C) | Later | 3 |
| D-27 | Approvals through messenger gateways: only write tools flagged for it, never destructive ones | Yes | 2 |
| D-28 | Phone voice in I6: through the existing voice pipeline at house level like a wall tablet, with D-18 from the switch; or a minimal plugin brain already in I6 (read-level platform tools only, no house control until I4b); or phones wait for I11 | Existing pipeline, house level | 1, 2 |
| D-29 | Existing MCP clients until the cut-over: plugin upgrade preview-only; key end date = planned H6 date, extension only as an audited admin action | Yes, unless H0 shows real use | 2, 3 |
| D-30 | Infrastructure notifications in pushes: show content, or neutral text by default for infrastructure endpoints | Show content (`sensitive` off by default) | 1 |
| D-31 | Critical assistant actions in v1: approvals bound to the arguments; PIN elevation later, when the PIN path is in use end to end | Approvals | 2 |
