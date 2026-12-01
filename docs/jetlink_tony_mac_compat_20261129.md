# Tony + Mac JetLink connection compatibility candidate

Base: Tony mirror f6e7cc56f6cba5eda34bf1d142c90dd1bf04434e. Source: the user's test/c4-vision-ar-hud at 34074037462c7ecb225598267db209aa2715078d.
The upstream head observed during comparison was 75bde019e6a3afecdb086abff84002d0a14cf489; its JetLink-named files are identical to the pinned mirror base. Other upstream changes are not included.

## Scope
- Recognize the existing Mac ORT ANE-both device identity over USB while retaining peer protocol, host and backend checks. No iOS/Android allowlist expansion.
- Read diagnostic timestamps after atomic reports; explain setup stages and bounded 22-second USB/network initialization display lease. Active model freshness and faults retain the original short lease. This changes status presentation, not USB transfer deadlines.
- Log connection stages and model identifiers with real failure severity. Preserve Tony's transport negotiation, USB ownership, inference contract, safety gates, local model fallback, Alpamayo/Chestnut paths and controller code.
- Regression tests for peer recognition, startup reporting, stale status, and diagnostic events.

This does not import the N16 compact-output protocol, model switching, Jetson preparation, or unrelated vehicle control changes. Not an Alpamayo-over-JetLink port. A physical USB role, cable, power or host-server failure is not fixed by peer recognition.

## Verification
Use a parked/offroad, disengaged setup only. Existing Mac app, same USB cable and known compatible model. Compare handshake identity, connection stage, readiness, disconnect and reconnect diagnostics. Do not use this candidate for driving; source-level tests do not validate actual hardware or closed-loop driving. No change is made to the pure mirror or installed C4.
