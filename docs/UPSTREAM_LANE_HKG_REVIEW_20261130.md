# Independent Test integration review — 2026-11-30

Pinned base: ef5e0ce38f593d62424033a0b7b90d85e3ee4bbf
Lane/telemetry source: e133fe7b396a008de126e559fc523d0fc211553b
Fusion review source: 3dfa49a8d2047fac830d1c81334ce4f7d4bbd1b9

## Scope and status
- AMap candidate decoding, visual geometry co-observation, local numbering/continuity, Web HUD and browser-local default-off switch: candidate integrated, regression pending. No absolute lane assignment or verified recommendation.
- Native PRE: observations only, no new speed command. Existing 17% guard remains.
- Native HUD and Jetlink: display-only candidate with bounded expiry.
- ATC fork opt-out: pure helper and tests only. No runtime caller or new live switch in this branch until offline review of all request paths, including separate right-turn distance add-on.
- Stock traffic signs: fusion uses HyundaiShowStockSigns in carcontroller and CCNC transmit assembly. Base differs in CCNC signatures and OEM/radar handling; do not overwrite these files or change live CAN until frame-preservation tests are reviewed. No new setting wired yet.
- Lane change notices: display-only state classifier and upstream tests copied. Native/Web rendering integration and producer of completion metadata remain pending; never infer completed from phase off.
- HKG: base already has HkgPhase1Assist and LowSpeedSteerObserveOnly. Retain both, default off. Full reserve source is tested/reviewed in a separate pinned fusion checkout only. No reserve registration, CAN authority or safety changes on this candidate.
- Compare NNFF, custom torque, curve centering, steering observations and HKG using offline harness. Do not infer real vehicle handling from synthetic results.
- Existing steering observer and status Params are retained; bounded fresh read-only HKG Web diagnostics added; no new write path. No extra authority or modified safety controls.

## Gates
All modified files must be reviewed against pinned base. Existing Panda, steering controller, longitudinal planner and steering gains must remain unchanged. Lane and PRE fixtures are not evidence of absolute mapping or road readiness. Offline CI is necessary but not sufficient for installation. No device operation.
