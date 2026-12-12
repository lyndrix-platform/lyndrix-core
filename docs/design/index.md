# Assistant platform and device bridge: design overview

> **Status:** design proposal, revision 2. Reviewed, not implemented. Revision 1 went through an independent
> security review and an independent architecture review; both returned "not ready". Revision 2 applies every
> finding (each document ends with a "review finding → where addressed" table) and records the large decisions as
> ADRs. Nothing described here exists in code unless a section says "current state".

## 1. What this program delivers

Three connected parts, built in small increments:

| Part | Outcome | Document |
|---|---|---|
| 1. Device bridge | Push notifications on the phone through the Lyndrix app; device sensors on demand (location first) under device-side consent; the assistant by voice on the phone; the app listed as Android digital assistant only while a plugin uses that feature | [device-bridge.md](device-bridge.md) |
| 2. Assistant platform | The AI-Assistant plugin becomes a chat platform: conversations for several users, workspaces and tasks, a tool registry fed by plugins, a secrets broker, one execution backend, gateways, the voice home | [assistant-platform.md](assistant-platform.md) |
| 3. Agents | Secrets delivered by a popup or a key-value editor straight into the vault; one service account per agent profile; integration of the external agent now running beside Lyndrix, with a cut-over plan | [assistant-agents.md](assistant-agents.md) |
| Cross-cutting | Trust model, principal model, enforcement points, data classification, fail-closed rules, audit, retention, quotas, runbooks, security test set | [security-model.md](security-model.md) |

## 2. Principles

1. **The core stays thin.** It gets generic building blocks only: a device registry with consent and a request
   queue, service accounts with expiring keys and delegated tokens, a vault API confined to the calling plugin, and
   two zero-knowledge indexes (device capabilities, AI tools). Product logic lives in plugins.
2. **API first, agent neutral.** Every capability is a backend API. The React UI, the app and an agent are
   clients of the same API; the caller's identity is derived by the core, never asserted by the caller.
3. **An agent never exceeds the human it acts for**, and no credential that authorizes Lyndrix calls is placed in a
   process the agent controls ([security-model.md](security-model.md), sections 1–3).
4. **Privacy by construction.** Sensors are off until the owner switches them on *on the device*; the server can
   only switch off. Sensor values are not logged, not put on the event bus, and not kept.
5. **No plugin needs another plugin.** Cross-plugin features degrade: without a push transport notifications stay
   in the bell, without the PIN plugin there is no elevation, without the assistant plugin there is no voice.
6. **One runtime, one execution backend, one plan.** The assistant keeps one agent runtime and starts with one
   execution backend; further backends are added only when a named precondition is met.
7. **Verify before building.** Device behaviour that documentation cannot settle is tested on a real phone first
   (G0); every claim marked as a G0 item is a hypothesis until then.

## 3. Decision records

| ADR | Decision | Status |
|---|---|---|
| [0001](adr/0001-device-registry-and-consent-in-core.md) | Device registry, consent and request queue in the core, minimal; transports, sensor schemas and voice in plugins; no inbox in the core | accepted |
| [0002](adr/0002-device-credential.md) | A device credential is a scoped user API key of a reserved kind, accepted only on the device's own routes | accepted |
| [0003](adr/0003-push-transport.md) | UnifiedPush with a self-hosted server; notifications as encrypted payloads, sensor requests as content-free wake and fetch; FCM deferred | accepted |
| [0004](adr/0004-principal-model.md) | The actor is derived by the core; agents act through short-lived delegated tokens (agent ∩ user ∩ scopes); one audit envelope | accepted |
| [0005](adr/0005-agent-identity.md) | Agent identity is a core service account of kind `agent` with expiring scoped keys; one account per assistant profile | accepted |
| [0006](adr/0006-secret-references-and-broker.md) | Secrets are references bound to allowed uses; values are substituted by the broker outside the agent's process | accepted |
| [0007](adr/0007-assistant-placement.md) | Assistant control plane on every instance; execution claimed from a database run queue by runner instances | accepted |
| [0008](adr/0008-execution-backend.md) | One execution backend interface; containers on the runner host first; cluster jobs and workspace services later, each behind a precondition | accepted |
| [0009](adr/0009-hermes-integration.md) | Integration of the external agent: decided after the inventory (H0); lean is a scoped rebuild on the plugin's runtime | proposed, owner decision |
| [0010](adr/0010-voice-home.md) | The voice session broker and the chat endpoint for the voice pipeline live in the AI-Assistant plugin | accepted |
| [0011](adr/0011-tool-registry.md) | Plugins publish tool descriptors; the core only indexes; the assistant's broker enforces policy, approval, elevation and audit | accepted |

"Accepted" means: decided within this design by the program's supervisor after the reviews. The design as a
whole still needs the owner's approval before implementation starts (section 7).

## 4. Integrated plan

One dependency graph replaces the four phase series of revision 1. Arrows are hard dependencies; everything else
can run in parallel.

```
G0 verify and decide ─┬─► I1 push to phone ─► I2 consent + location ─► I2b more sensors
                      │        │
                      │        └──────────────► I6 voice on phone ─► I7 assistant listing
                      │                              ▲
                      │                              │ voice session broker lives in the assistant plugin (needs I3)
                      └─► I3 assistant control plane ─► I4 tool platform ─► I5 secret delivery + broker
                                                              │                    │
                                                              ▼                    ▼
                                                        I8 agent identities ◄──────┘
                                                              │
                                                              ▼
                                                        H0 inventory ─► ADR-0009 decided by the owner
                                                              │
                                   ┌──────────────────────────┴───────────────────────┐
                                   ▼                                                  ▼
                        I9 chat product v1                                 H1–H3 shadow run
                                   ▼                                                  ▼
                        I10 workspaces, tasks                              H4–H6 switch per channel,
                                   ▼                                       soak, decommission
                        I11 memory, skills, schedules, gateways ─────────────────────► feeds H4
```

| Step | Content | Repositories | Core API | Exit criterion |
|---|---|---|---|---|
| **G0** | Real-device tests on the reference phone (push wake and encrypted payload in Doze; tap-to-share and background location; microphone from the remote-loaded UI; assistant listing with runtime-enabled components). Pull-request CI for the app. App release tag after a single-sign-on test on a phone. Push server hardened. ADR-0001 to 0004 confirmed against the test results | app, operations | none | written test report; every G0 item in the documents marked pass, fail or changed |
| **I1** | Push to the phone: device registry, device key kind, enrollment with pairing, capability index, router audience metadata; `device-bridge` plugin with one transport; app native bridge with key storage and receiver; UI device list and push preferences | core, device-bridge (new), app, UI | **bump A** | a real notification on a real phone, read state synchronised across clients |
| **I2** | Grants with device-side authority, request queue with sealed responses, audit, status list, location (`ask` mode first, `auto` as opt-in) | core, device-bridge, app, UI | additive to bump A | revoke, offline, denied, late-answer matrix green on the simulator and on the phone |
| **I2b** | Battery, network, activity, steps | device-bridge, app | none | per capability: checklist green |
| **I3** | Assistant control plane on every instance and run queue on runners; persisted approvals bound to arguments; a default profile account, sessions act as that agent on behalf of the user through delegated tokens; no Lyndrix key in the agent container; plaintext vault spaces removed | core, ai-assistant | **bump B** | chat works on every instance; runner loss pauses runs only; red-team set for the broker green |
| **I4** | Tool registry: descriptors from plugins, core index, generated MCP endpoint; first adopters | core (index, in bump B), ai-assistant, adopter plugins | bump B | generated catalogue replaces the hard-coded one; names stable |
| **I5** | Secret popup and key-value editor; broker substitution with allowed uses; egress proxy for model and git credentials | ai-assistant, UI, app (popup) | bump B | leak tests green |
| **I6** | Voice session broker (tickets) in the assistant plugin; push-to-talk on the phone. External gate: ticket verification and one additive push-to-talk message in the voice pipeline. The pipeline's chat endpoint stays where it is until the cut-over; the plugin's own endpoint arrives in I11 | ai-assistant, app, UI | none | one voice turn on the phone at house level |
| **I7** | Android assistant listing driven by the runtime capability | app | none | the app appears in and disappears from the system list with the capability, or the accepted fallback is documented |
| **I8** | Every profile as its own service account with lifecycle and its own vault subtree; audit envelope everywhere | core (in bump B), ai-assistant | bump B | one profile runs end to end as `agent:` with expiring credentials |
| **H0** | Read-only inventory of the external agent's actual use, on the owner's order | none | none | inventory report; ADR-0009 decided |
| **I9–I11** | Chat product v1; workspaces and tasks on the one backend; memory, skills, schedules, gateways | ai-assistant, UI | none | per step, see [assistant-platform.md](assistant-platform.md) |
| **H1–H6** | Shadow run, switch per channel with rollback, soak, decommission | ai-assistant, operations | none | per step, see [assistant-agents.md](assistant-agents.md) |

Critical paths: **push** = G0 → I1. **North star** = G0 → I3 → I4 → I8 → H0. I3 is the long pole and starts in
parallel with I1.

Core API changes are batched into two bumps:

| Bump | Contains | Needed by |
|---|---|---|
| A "devices" | `devices` component (registry, device key kind, grants, request queue, audit, capability index), `ctx.devices`, `ctx.set_device_capability`, `ctx.register_push_provider`, router audience metadata, sensitive bus topics with prefix matching, session marker on the API identity (`is_session`, `issued_at`) | I1, I2 |
| B "assistant surfaces" | `ctx.secrets` confined to the plugin's vault subtree, service accounts of kind `agent`, `expires_at` on API keys, delegated tokens, `ai_tools_route` with the tools index | I3, I4, I5, I8 |

Rules for every increment: its own branch and pull request per repository; tests and CI green; code scanning
checked before the pull request; review by an independent reviewer; release by tag; one merge is one deployment
followed by a check; core changes reach production only after sign-off.

## 5. Verification and operations

**Reference device.** One named phone model and Android version is the reference for G0 and for every device
checklist; a second device from another vendor is added before I2 ships, because background behaviour differs
between vendors. Who runs the on-device checklists is an owner decision (D-15).

**Test layers.**

| Layer | What | Where it runs |
|---|---|---|
| Server protocol | A device simulator drives enrollment, heartbeat, push registration, requests, answers, revocation, races | core and plugin test suites, CI |
| Native code | Unit tests with Robolectric for the push receiver, the grant store, key storage, component enabling | app pull-request CI (delivered in G0) |
| Bridge contract | The TypeScript interface of the native bridge is checked against the Java plugin's method list; the UI gates on `bridge_api` | UI and app CI |
| Security test set | The red-team cases of [security-model.md](security-model.md), section 11 | suites of the increment that ships the control |
| Device checklist | Written steps per increment on the reference device, result recorded with app and core versions | manual, before the release tag |
| Cluster behaviour | Two-instance test bench: request on one instance, answer on the other; runner loss during a run; concurrent approvals | HA test bench |

**Targets** (confirmed or corrected with G0 measurements; they are budgets for design, not promises):

| Path | Target |
|---|---|
| Notification, server to phone, phone awake | ≤ 5 s (p95) |
| Notification, phone in Doze | best effort; measured in G0 and stated in the app's help text |
| Sensor request, phone awake: wake ≤ 15 s, read ≤ 20 s | consumer timeout 45 s |
| Voice turn on the phone, end of speech to first audio | not slower than the wall tablets on the same network by more than 0.5 s (baseline measured in G0) |
| Chat: first token after send, runner idle | ≤ 3 s plus model latency |

**Operations.** Each service the design relies on needs one named owner for patching, backup and failures
before the increment that depends on it ships (D-12):

| Service | Needed from | Notes |
|---|---|---|
| Push server | I1 | authentication and access rules, version pin, reachability decision (D-2) |
| Voice pipeline | I6 | protocol change for push-to-talk is made by its owners |
| Agent runtime and egress proxy | I3 | image updates, spend caps |
| External memory service | H1 | isolation per security domain before personal profiles use it |
| Workspace service in the cluster | when it becomes a backend | single sign-on, reviewed templates, an owner |

**Cost.** Usage is recorded per run with the acting user and the profile; caps per profile and per user are
enforced at the egress proxy; reaching a cap stops the profile and notifies its owner
([security-model.md](security-model.md), section 9).

## 6. What is deliberately not designed yet

Scheduled sensor reads, FCM, iOS, PIN elevation on phones, secret grants between agents, a second and third
execution backend, model providers beyond the current one, embeddings. Each is listed in its part's "later"
section with the constraints already known. They must not grow the scope of an increment.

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
| D-7 | External agent: managed upstream worker or scoped rebuild on the plugin's runtime | Decide after H0; lean scoped rebuild, worker only as a time-boxed bridge | 3 |
| D-8 | Rotate every credential migrated out of the external agent's plain files at cut-over | Yes, ordered per channel by the owner | 3 |
| D-9 | Who owns the chat bot token: the notification plugin or the assistant | The assistant; notifications go through its gateway adapter | 2 |
| D-10 | Disable HTTP Basic on the API | Yes before I5; until then excluded from enrollment, fulfilment and approval routes | 2, 3 |
| D-11 | Model credentials: one API key per profile with a spend cap, or subscription logins | API key per profile with a monthly cap | 2 |
| D-12 | Owners for the push server, the memory service, the agent runtime, the workspace service | One named owner each, before the increment that depends on it | all |
| D-13 | Location data to the external model provider | Only coarse or place-name summaries, opt-in per person | 1, 2 |
| D-14 | Where transcripts, memory and skills live | In the Lyndrix database | 2, 3 |
| D-15 | Reference phone and who runs the device checklists | The owner's phone; checklists run by the owner | 1 |
| D-16 | How the inventory H0 may read the external agent's actual use without touching it | The owner runs the upstream export and status commands and hands over a redacted result | 3 |
| D-17 | Administrators see only metadata of other people's conversations (today they can read all sessions) | Yes, from I9 | 2 |
