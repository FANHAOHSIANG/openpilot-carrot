# PRE with a missing current turn

The normal current-turn and shared-turn paths retain their existing requirements. When no current turn exists, ExitPre can admit a lower native Amap Auto advisory through the existing PRE arbitration. It does not create a turn, a ramp speed or a route. The external navigation and speed-control gates, speed-gap rejection, session latch, and independent lower caps still apply.

Three different, approaching next-step observations must agree on a named exit, off-ramp type, session and route length. The step and route distances must decrease together at a rate consistent with measured speed. An explicit motorway class, active guidance, physical forward gear, valid vehicle data and fresh synchronized records are required. The speed must have a valid native policy with an unexpired deadline. Withdrawal takes effect immediately. A route without next-step evidence, an unnamed fork or an offline estimate cannot authorize this fallback.

The display independently reports a confirmed approach within 800 m in `meters.exitM`. This is informational even when control is disabled. Only a recent `carrotMan.desiredSource` of `pre` indicates that the speed arbitration selected PRE. This does not measure braking or verify the lane taken.

Run the isolated tests in `tests/test_exit_pre.py` alongside the native PRE, shared PRE and advisory guard suites. The publication test uses an in-memory publisher and isolated inputs. Device and closed-loop behavior are unverified.

## N16 desktop reference

Use `NavigationFeatures(path, reference=True).run(tensors)` with the pinned N16 file and a paired frame from the navigation observer. This opt-in path imports ONNX ReferenceEvaluator and NumPy. It promotes half-precision weights and casts to FP32 for CPU reference accumulation. It checks both 64-element navigation features independently of the vision and recurrent branches. It cannot verify the complete driving model, controller, device timing or bitwise equivalence to native execution.
