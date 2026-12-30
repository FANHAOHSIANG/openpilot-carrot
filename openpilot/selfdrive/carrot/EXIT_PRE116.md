# Exit-only PRE on the HUD test branch

The service now uses ExitSchedule. It checks a current exit first and considers the next step only when the current cue is absent. Ordinary turns, shared turn proposals and map previews cannot authorize PRE. A fresh native Amap Auto advisory, a valid road limit above 85 km/h and a confirmed approach within 800 m are required. The speed-gap check withdraws PRE above the configured threshold (10–20%, default 20%, sampled when CarrotServ starts). Only the guided exit can retry after three consecutive qualifying pairs of fresh approach and native speed observations. A through instruction cancels pending votes. Later confirmed exits are independent. Slew applies only to the live PRE advisory. Lower independent speed caps and withdrawal take effect immediately.

Three different, approaching observations must agree on a named exit, off-ramp type, session and route length. The step and route distances must decrease together at a rate consistent with measured speed. An explicit motorway class, active guidance, physical forward gear, valid vehicle data and fresh synchronized records are required. The speed must have a valid native policy with an unexpired deadline. Withdrawal takes effect immediately. A route without exit evidence, an unnamed fork or an offline estimate cannot authorize this fallback.

The display independently reports a confirmed approach within 800 m in `meters.exitM`. This is informational even when control is disabled. Only a recent `carrotMan.desiredSource` of `pre` indicates that the speed arbitration selected PRE. This does not measure braking or verify the lane taken.

Run the isolated tests in `tests/test_exit_pre.py` alongside the native PRE, shared PRE and advisory guard suites. The publication test uses an in-memory publisher and isolated inputs. Device and closed-loop behavior are unverified.

## Local ramp comparison in SR116

This comparison has no control output. An active native policy without a lower target may qualify for review when ExitPre verifies the name and next step. The SR scene reader dispatches a bounded, low-priority local Valhalla lookup. Only the measured fix, heading, side, name and next-step distance enter the query. No destination or future samples are used. The distance may identify the entry or a same-name downstream fork with the matching side. Both are checked separately. Conflicting approaches, missing posted limits and incompatible road classes drop the result.

Three fresh position checks are required before reporting. The independent 10 m cross-track and 15 degree heading bounds apply to this comparison only. They do not modify the N16 or control gates. The on-screen preview uses the posted entry limit at the entry and the native route curvature table at each downstream apex. It uses the configured ATC deceleration and end time plus the existing two-second allowance. A tighter apex can lower the envelope. The gap label compares this instant with the existing PRE threshold. It cannot assert control eligibility or override the live exit checks.

In offline-only mode a paired route supplies the ramp profile directly. An external route without a verified exit cannot borrow an offline route inferred from a trip endpoint. No speed suggestion, turn, parameter change or location is sent to another device by the lookup. The paired display receives only the summary. Test with `test_ramp116.py`, `test_shadow116.py` and the existing PRE and scene suites.

## N16 desktop reference

Use `NavigationFeatures(path, reference=True).run(tensors)` with the pinned N16 file and a paired frame from the navigation observer. This opt-in path imports ONNX ReferenceEvaluator and NumPy. It promotes half-precision weights and casts to FP32 for CPU reference accumulation. It checks both 64-element navigation features independently of the vision and recurrent branches. It cannot verify the complete driving model, controller, device timing or bitwise equivalence to native execution.
