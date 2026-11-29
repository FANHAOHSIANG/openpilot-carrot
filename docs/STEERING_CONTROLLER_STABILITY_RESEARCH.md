# Steering stability research -- NOT FOR VEHICLE INSTALLATION

Base: C4 Vision AR HUD e133fe7b. This branch is isolated. Do not merge or install.
The restore bug is a source-confirmed custom-to-default condition (>1 instead of >0)
and missing restoration of PID gains. The candidate snapshots original configured gain
tables, restores all four on an inactive transition, resets PID state, restores original
torque model parameters, and defers custom-mode removal while lateral is active.
Existing gain selection, torque limits, CAN and Panda are otherwise unchanged.
The new tests execute only the tuning block from the actual controller source with fake
inputs; this does not validate the full control loop or the behavior of a real EPS.

The component audit reads previously decoded CSV, bins samples by speed, and checks
recorded P/I/D/F reconstruction. This is not a gain recommendation, plant identification,
or evidence of improved physical stability. No active anti-oscillation law is added.

Before any production merge: standard decoder verification, full controller regression,
closed-loop plant validation with held-out routes, native C4/HIL, inactive transition and
takeover validation, and controlled-course tests. No driving deployment approved.
