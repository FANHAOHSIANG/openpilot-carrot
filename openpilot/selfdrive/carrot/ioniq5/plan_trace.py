"""Copy the active IONIQ 5 plan for observation only. No model or planner mutation."""
import math
import time


def publish_trace(plan, planner, sm, carrot):
  try:
    cruise, reset, force, upper = planner._i5_inputs
    cs, cc = sm['carState'], sm['carControl']
    probs = sm['modelV2'].meta.disengagePredictions.gasPressProbs
    trace = plan.init('i5Trace')
    trace.hkg = bool(planner.hkg_phase1_enabled)
    trace.reset, trace.forced = bool(reset), bool(force)
    trace.accMode = planner.mpc.mode == 'acc'
    trace.engaged = bool(planner.CP.openpilotLongitudinalControl and cc.longActive and sm['selfdriveState'].enabled)
    trace.override = bool(cs.gasPressed or cs.brakePressed or cs.steeringPressed or
                          cs.steerFaultTemporary or cs.steerFaultPermanent or cs.standstill or cs.gearShifter != 'drive')
    trace.cruise, trace.carrot = float(cruise), float(carrot.v_cruise)
    trace.ceiling = float(planner.hkg_curve_ceiling or 0.)
    trace.reason = str(planner.hkg_curve.reason) if trace.hkg else 'disabled'
    trace.upper, trace.speed = float(upper), float(cs.vEgo)
    if len(probs) > 1 and 0 <= probs[1] <= 1:
      trace.gasProbability = float(probs[1])
    trace.modelValid = (sm.all_checks(['carState','carControl','selfdriveState','controlsState','modelV2'])
                        and 0 <= time.monotonic()-sm.recv_time['modelV2'] <= .2)
    if sm.seen.get('carrotMan') and sm.valid['carrotMan'] and sm.alive['carrotMan']:
      trace.carrotMonoTime = int(sm.logMonoTime['carrotMan'])
    trace.valid = bool(cs.canValid and not cs.canTimeout and all(math.isfinite(v) for v in
                       (trace.cruise,trace.carrot,trace.ceiling,trace.upper,trace.speed)))
  except Exception:
    # Missing inputs, old schemas and replay fixtures retain the default invalid trace.
    return
