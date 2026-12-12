# ADR-0013: Voice on the phone – user principal, direct runtime, on-device speech

> Revision 3 — owner decisions of the first decision round applied; under review. Not implemented.

**Status:** Proposed (revision 3; amends [ADR-0010](0010-voice-home.md))
**Date:** 2026-12-12

## Context

* Revision 2.2 (ADR-0010, owner decision D-28 default) made an enrolled phone one more client of the existing voice
  pipeline **at house level, like a wall tablet**, until the voice channel switched to the plugin endpoint (I11 /
  H4). The stated risk was that a phone had the rights of a wall tablet; the independent security review had
  recommended running phone voice as the phone's user instead.
* That path needed a voice ticket, an audio WebSocket to the voice server and one server-side voice client
  instance per phone (or a multi-client voice server): deployment work outside these repositories as an external
  gate of I6.
* The owner decided (D-28): the phone app runs in the rights context of the signed-in user, with a sub-profile that
  uses a small fast model for quick answers. D-24: use the phone's own speech recognition and synthesis where it
  can, a voice selector in the app, and a connector to the operator's own speech services. D-19: the user can let
  the assistant work without unlocking, configurable on the device.
* A container run (ADR-0008) per utterance costs a container start (warm start target ≤ 3 s plus model latency)
  before the first token, too slow for a spoken answer.
* Phones already hold a device-tagged web session of their user (part 1), and the broker, approvals and audit run
  on every instance from I3b (ADR-0007).

## Options considered

1. **Phone at house level through the existing pipeline (revision 2.2).**
   *Consequences:* no plugin work for the brain; but the phone has the rights of a wall tablet, voice turns do not
   belong to the user, and the external gate (ticket verification, per-phone voice instances) blocks I6. Rejected:
   the wrong principal is a security defect, not a convenience trade-off.
2. **A voice server instance per phone, brain in the plugin.**
   *Consequences:* the user principal is possible through the voice-session handle, but every phone needs a
   server-side audio client, an audio WebSocket and server speech for every utterance; operating effort grows with
   the number of phones; latency includes server speech both ways. Rejected.
3. **A container run per utterance on the user's profile.**
   *Consequences:* correct principal and the full tool platform, but a container start before every answer and a
   runner dependency for voice; the sandbox protects nothing here because voice profiles run no code. Rejected.
4. **User principal, direct runtime, on-device speech, turn API (chosen).**
   *Consequences:* the phone recognises speech locally (or through the speech connector), sends text to a turn API
   with its user's session, and the plugin answers with a model loop in its own process on any instance; no
   ticket, no voice server instance, no audio WebSocket for phones.

## Decision

Option 4.

* **Principal.** A phone voice turn runs on behalf of the signed-in user (`on_behalf_of` = the user of the
  device-tagged web session), as that user's **voice sub-profile** (`ai_profiles.kind = voice`,
  `parent_profile_id` = the user's default profile, own agent account `agent-<profile-id>`, own model, tool groups a
  subset of the owner's, own spend cap; nothing inherited implicitly, secrets only through shares, ADR-0006).
* **Direct runtime** (`ai_profiles.runtime = direct`). The model loop runs inside the plugin worker of the instance
  that received the turn: tools only through the broker (registry tools, same policy, approvals and audit as
  container runs); no built-in tools, no shell, no files, no stdio MCP, no container; the model credential is read
  from the vault by the worker for each call (a secret with the sink `model_provider`, directly or through a share)
  and held only for that call; spend reserved by the same counters as the egress proxy; served by any instance (no
  runner); limits per turn (`max_turns` model round trips, `direct_max_tool_calls`, turn and tool timeouts,
  concurrency per instance and per user). It is **not an execution backend** (ADR-0008). Both model call sites use
  the `ModelProvider` interface.
* **Turn API.** `POST /api/plugins/lyndrix.plugin.ai_assistant/voice/turns {conversation_id?, text, locked?}` →
  SSE text stream; device-tagged web session only; profile = the user's voice sub-profile; push-to-talk in the
  foreground. The turn is an `ai_runs` row with `runtime = direct`, inserted already claimed, fenced by its claim
  token and swept by the orphan sweep like every run.
* **Speech.** Per device in the app: `stt` and `tts` each `device` or `server`, and `voice_id`; default on-device
  when the phone reports the language as available (`devices.features`: `stt_on_device`, `tts_on_device`), else
  server. Server speech is a **speech connector** in the assistant plugin (interface `SpeechProvider`, configured by
  the operator; the first provider is a client of the operator's existing speech services, which are not changed):
  `POST …/voice/stt`, `POST …/voice/tts` (`voice`), `GET …/voice/voices`; device-tagged web session; per-user
  quotas. The house voice is one entry of the voice list.
* **Risk on voice.** `read` tools run; a `write` or `destructive` call creates an approval that the same phone shows
  (native device-confirmed screen once I6b exists, [ADR-0014](0014-user-presence-confirmation.md); before that the
  app's approval view). No approval can be given by voice. The deciding instance executes the approved call and
  posts the outcome into the conversation.
* **Locked phone.** Device-local switch `voice_when_locked`, default off, switched on natively. Locked turns carry
  `locked: true` (asserted by the app; app versions that support the switch always send the flag), are capped at
  `read`, refuse tools with `sensitivity ≠ none` and device capabilities of medium and high risk, create no approvals
  and no secret requests, and the transcript is not shown on the lock screen. "Full access while locked" is later
  (owner decision D-33).
* **ADR-0010 is amended, not replaced.** The ticket broker stays as designed but moves to I11 and serves only
  streaming-audio clients (wall tablets at the switch, H4); the brain endpoint stays for house clients. Wall tablets
  and home-automation clients are unchanged until H4.
* Until the external tool connector exists (I4b), phone voice has Lyndrix tools and conversation only.

## Consequences

* Positive: phone voice belongs to the user from the first version; the revision 2.2 residual "a phone has the
  rights of a wall tablet" disappears.
* Positive: no external gate for I6 besides the operator's configuration of the speech connector; no per-phone
  voice instances; I6 depends on I1, I2 and I3b only.
* Positive: latency is bounded by on-device speech and one model loop in process; target first token below 1.5 s.
* Negative: a second model loop exists next to the agent SDK in containers; both must honour the same broker,
  spend and audit rules (one `ModelProvider` interface, one spend counter, one broker).
* Negative: speech quality depends on the phone's on-device engines for the language (G0-12); the server path costs
  operator capacity and quota.
* Negative: the model loop runs in the core process; a defect there is a core-process defect.

## Security notes

* The direct runtime holds the model credential in a trusted process only for the duration of a call; no
  agent-controlled process exists in it, so the secrets boundary holds without a sandbox. What remains is prompt
  injection through tool results, conversation text and attachments; it is bounded by the broker's policy, the risk
  floor, the `allows` intersection, approvals bound to the arguments and result scrubbing, exactly as for container
  runs.
* Only a device-tagged web session of an enabled human reaches the turn and speech routes; device keys, API keys,
  HTTP Basic, agent and device accounts are refused; unmet required grants of part 1 lock the routes.
* No approval by voice; locked turns are capped server-side from the run row, so a dishonest `locked` flag can at
  most obtain `read`-level, non-personal answers (stated residual).
* Audio is never stored or logged; recognised text enters a conversation only as a turn the app sends.
* Location values reach the model provider only per the user's `location_to_model` setting; transcripts keep the
  placeholder.

## Verification items

Each is settled in I6 unless stated.

1. Latency: `first_token_ms` (turn received → first text chunk written) p50 below 1.5 s over at least 50 turns on
   the reference setup (a current flagship phone on a current Android release, on-device recognition, the private
   network); p95 and the device-side end-of-speech → first chunk / first audio figures reported.
2. On-device recognition and synthesis in the target language: availability, quality, latency, offline behaviour,
   audio focus (G0-12, part 1).
3. The model provider's streaming and tool-call format as used by the `ModelProvider` implementation (structured
   tool calls only; behaviour on cancellation and on a broken stream) and its usage reporting for settlement.
4. The speech connector against the operator's speech services: formats, limits, streaming of synthesis.
5. Cancellation: closing the stream aborts the model request and starts no further tool call; an executing tool
   call is never retried.
6. Cluster: a direct turn whose instance dies becomes `interrupted` and is not resumed; an approval decided on
   another instance executes there exactly once.
7. The assist entry over the keyguard with the locked-phone switch (G0-14, part 1; I7).

## Revisit triggers

* A streaming-audio client for humans is wanted (the not-built ticket branch of ADR-0010).
* The latency target is missed with on-device speech (then a different model class or a streaming speech path).
* Full access while locked is decided (D-33).
* A second model provider is attached (I12).

## Links

* [assistant-platform.md, sections 4.7, 4.8, 5.6, 9.1, 10.5, 10.6](../assistant-platform.md) ·
  [device-bridge.md](../device-bridge.md) (device side: speech settings, `voice_when_locked`, presence key)
* [ADR-0010](0010-voice-home.md) (amended) · [ADR-0008](0008-execution-backend.md) (the direct runtime is not a
  backend) · [ADR-0006](0006-secret-references-and-broker.md) (model access, shares) ·
  [ADR-0011](0011-tool-registry.md) (broker) · [ADR-0014](0014-user-presence-confirmation.md) (device-confirmed
  approvals)
* [security-model.md](../security-model.md) (sections 2, 3, 5, 6, 9, 11)
* Owner decisions D-19, D-24, D-28, D-33.
