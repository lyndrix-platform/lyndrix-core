# ADR-0010: Voice home – session broker and brain in the AI-Assistant plugin

> Design proposal, revision 2.2 — three review rounds applied; no open critical finding or blocker; implementation starts after the owner's approval. Not implemented.

**Status:** accepted (supervisor decision within design revision 2; revised in 2.2)
**Date:** 2026-12-12

## Context

* The voice pipeline used with Lyndrix may be a voice satellite service outside Lyndrix: clients connect over a
  WebSocket, wake word and VAD run server side, speech-to-text and text-to-speech use Wyoming services, and the
  pipeline calls an OpenAI-compatible chat endpoint for the answer. The plugin router carries no WebSockets.
* A session broker already exists in the wall-dashboard plugin: `POST /jarvis/session` (permission
  `api:write`, `Cache-Control: no-store`) returns the WebSocket address and a static per-tablet token from
  the settings `jarvis_url` and `jarvis_tokens` (wall-dashboard `app/api/router.py`, `app/logic/jarvis.py`,
  README; verified at `origin/main` 0.4.0).
* Revision 1 proposed a new `voice-bridge` plugin, then the AI-Assistant plugin "through the same contract",
  and an OpenAI endpoint in front of upstream workers: three homes (architecture review A-M8).
* Two different things were blurred: (a) the **voice session broker** (who may connect a microphone to the
  pipeline, with which ticket) and (b) the **brain** (the chat endpoint the pipeline calls).
* The assignment: "if the AI-Assistant plugin is installed, one can talk to the assistant through the app".
* PIN elevation is not relied on by this design (part 1); static per-client tokens give anyone holding one the
  profile (security review H11).
* The voice side runs one server-side client instance per client id with one connection each; a phone
  needs its own instance, or the voice server must become multi-client. Tablets call the wall-dashboard
  endpoint with a kiosk identity, not a human session.

## Options considered

1. **Separate voice plugin.**
   *Consequences:* a third place for voice configuration and a dependency triangle (voice plugin ↔
   assistant ↔ wall dashboard); no gain in isolation, because all run in the core process.
2. **Wall-dashboard plugin as voice home.**
   *Consequences:* reuses the existing endpoint; ties phone voice to a kiosk plugin a household may not
   install; the brain would still live in the assistant, so voice remains split.
3. **AI-Assistant plugin as voice home (chosen).**
   *Consequences:* broker and brain in the plugin that is the assistant's home (north star); the wall
   dashboard becomes a client; the endpoint target of the pipeline switches from the external agent to the
   plugin without a client change.

## Decision

Option 3.

* **Session broker.** `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/tickets` → `{url, ticket,
  expires_in}`, for a human web session with `plugin:lyndrix.plugin.ai_assistant:voice` (a phone ticket only if
  the session carries a `device_id` tag) or a kiosk identity: an endpoint key mapped to exactly one tablet
  `client_id` (house level; the mapping is owned by the assistant plugin). Ticket: own Ed25519 signing key (not
  the PIN key) stored via `ctx.secrets`, `aud: "voice-session"`, `typ`, `device_id` or tablet client id, `user`,
  `exp ≤ 60 s` to connect, `jti`, sent in the first `wss` message only. The claims come from the presenting
  session or key: `user` is the session's user, `device_id` the session's tag, `client_id` the kiosk key's
  mapping; request bodies never set them. The WebSocket goes directly to the
  voice server.
* **Single use by the issuer.** The voice server presents the ticket to
  `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/sessions {ticket}` with its one endpoint key (path
  prefixes `…/voice/sessions` and `…/v1/chat/completions`; scopes `plugin:lyndrix.plugin.ai_assistant:voice_server`
  and `plugin:lyndrix.plugin.ai_assistant:openai_client`). The plugin verifies signature, `aud`, `typ`, `exp`,
  consumes the `jti` with a conditional insert into `ai_voice_ticket_jti` (cluster-safe) and returns a
  voice-session handle (`ai_voice_sessions`), accepted only together with the voice server's `key_id`, valid
  until the idle timeout and at most an absolute lifetime (default 30 min), revoked with its device, its user and
  the voice server's key. The voice instance additionally accepts only tickets whose
  `device_id` equals its own client id.
* **Key distribution.** Public `GET /api/plugins/lyndrix.plugin.ai_assistant/voice/jwks` with key ids;
  rotation with overlap (a new key is listed before it signs, the old one until its last ticket expired).
* **Phones in I6 (owner decision D-28).** In I6 an enrolled phone is one more client of the existing voice
  pipeline, at house level like a wall tablet; the existing brain answers. The handle is issued from I6 on and
  used by the plugin's brain only from I11 / H4, when the voice channel switches to the plugin endpoint. Stated
  risk until then: a phone has the rights of a wall tablet (mitigations: ticket only for a tagged session of an
  enrolled device, device unlocked, push-to-talk, no PIN elevation on phones).
* **Principal of a voice session (from the switch).** Enrolled phone: `on_behalf_of = <ticket user>`, the
  user's own conversation and transcripts, tool risk capped at `read`; a write call creates **no approval**, the
  voice answer says "open the app" (D-18). Tablets and home-automation clients: `on_behalf_of = none` on a
  `house_level` profile, transcripts with short retention (default 7 days).
* **Brain**: the OpenAI-compatible endpoint under the plugin API (`…/v1/chat/completions` only),
  per-client endpoint keys (path-fenced to that route) mapped to exactly one profile, rate and cost limits; the voice server
  adds the voice-session handle (`X-Voice-Session`) so the run takes the handle's principal; approval,
  steer and stop are never exposed there.
* The audio pipeline stays where it is. The wall-dashboard UI asks the broker (with its kiosk identity)
  when the assistant plugin is active and falls back to its own endpoint otherwise, until the voice server
  accepts tickets only.
* Phones: no PIN elevation in v1; approvals never by voice; voice over the lock screen off in v1 (D-19).
* Home Assistant is an HTTP client of the brain endpoint.
* **External gate (I6):** (1) a push-to-talk message in the voice protocol; (2) ticket verification in the
  voice server: the consumption call and the JWKS fetch; (3) one server-side voice client instance per
  device or a multi-client voice server (D-24, default one instance per phone for the first phones). Item 3
  is deployment work outside these repositories with its own owner (D-12).
* I6 depends on I1, I2 (capability flag table) and I3b (`ctx.secrets` comes with core release B in I3a), not
  on all of I3.

## Consequences

* Positive: one home for voice; per-session, short-lived tickets, single use enforced by the issuer across
  every voice instance, replace static tokens.
* Positive: from the switch to the plugin endpoint, a phone user's voice turns belong to that user, not to the
  house profile's owner.
* Negative: from I6 until the switch a phone has the rights of a wall tablet (stated risk, D-28).
* Positive: no plugin needs another plugin: without the assistant, the wall dashboard keeps its legacy path;
  without the PIN plugin, voice works at house level.
* Negative: the external gate has three items, one of them deployment work (one voice instance per phone,
  or a multi-client voice server); coordinated with the voice stack's owners (I6, D-12, D-24).
* Negative: until cut-over, the brain endpoint and the external agent's endpoint coexist (part 3 handles
  the switch per channel).

## Security notes

* A missing ticket key disables voice (fail closed). Ticket and PIN grant cannot be swapped (different keys,
  different `aud`/`typ`).
* The brain endpoint's `model` and `user` fields never change the profile or the principal; runs from a
  client key alone are `on_behalf_of = none` on a `house_level` profile; only a voice-session handle
  carries a human principal, and then at `read` level.
* Trust statement 1 applies: the ticket signing key in Vault is readable by installed plugins.
* A replayed ticket fails at the issuer, on any voice instance.

## Revisit triggers

* PIN elevation becomes available on phones (separate decision D-6, part 1).
* The voice pipeline moves into Lyndrix-managed execution.

## Links

* [assistant-platform.md, sections 10.3 and 10.4](../assistant-platform.md) · [device-bridge.md](../device-bridge.md)
  (voice client side) · [assistant-agents.md](../assistant-agents.md) (cut-over)
* [ADR-0009](0009-hermes-integration.md) · [security-model.md](../security-model.md) (sections 5, 9)
* Architecture review A-M8, A-m9, A-m11; security review H5, H11. Review 2: S2-M14, S2-L3, R2-W6;
  A2-M7. Review 3: S3-H3, S3-M6, S3-L10, A3-M6, A3-m12.
