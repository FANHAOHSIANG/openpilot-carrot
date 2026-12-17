"""Use openpilot 1.0's lead forecast with Carrot's asynchronously selected radar track."""
from collections import deque

import numpy as np

from openpilot.selfdrive.carrot.radar_motion.primary import RADAR_TO_CAMERA_M
from openpilot.selfdrive.modeld.constants import ModelConstants


class LeadForecastHistory:
  def __init__(self):
    self.frames = deque(maxlen=5)

  def update(self, model, model_time, radar, now, enabled):
    if not enabled or not 0 < model_time <= now or now - model_time > 200_000_000:
      self.frames.clear()
      return None
    if self.frames and model_time < self.frames[-1][0]:
      self.frames.clear()
    if not self.frames or model_time != self.frames[-1][0]:
      # RadarD matches vision slot zero. Its dPath leadTwo is selected independently.
      lead = model.leadsV3[0] if len(model.leadsV3) else None
      self.frames.append((model_time, lead))
    track = radar.leadOne
    if not (track.status and track.radar and track.modelProb > .5 and
            0 <= now - radar.mdMonoTime <= 200_000_000):
      return None
    lead = next((lead for stamp, lead in reversed(self.frames) if stamp == radar.mdMonoTime), None)
    if (lead is None or not lead.prob > .5 or not len(lead.x) or not len(lead.y) or not len(lead.v) or
        list(lead.t) != ModelConstants.LEAD_T_IDXS or len(lead.a) != len(lead.t)):
      return None
    # Current radar snapshots can outlive a camera frame or change target on cut-in.
    if not (abs(lead.x[0] - RADAR_TO_CAMERA_M - track.dRel) <= np.clip(.15 * track.dRel, 2.5, 10.) and
            abs(-lead.y[0] - track.yRel) <= 1.5 and abs(lead.v[0] - track.vLead) <= 5.):
      return None
    accel = np.asarray(lead.a, dtype=float)
    return accel if np.isfinite(accel).all() else None


def fuse_lead_trajectory(radar, prediction, a_lead, tau, v_ego, times, steps, accel_min, comfort_brake, stop_distance):
  """Port of commaai/openpilot v1.0 process_lead, including its hard-braking fallback."""
  x0, v0 = radar[0]
  a_model = np.interp(times, ModelConstants.LEAD_T_IDXS, np.clip(prediction, -10., 2.))
  a_radar = a_lead * np.exp(-tau * times**2 / 2.)
  accel = np.clip(a_model + (a_lead - a_model[0]) * np.exp(-times / 2.), -10., np.maximum(a_radar, 2.))
  speed = np.clip(v0 + np.cumsum(steps * accel), 0., 1e8)
  fused = np.column_stack((x0 + np.cumsum(steps * speed), speed))
  obstacle = x0 + v0**2 / (2. * max(-accel_min, -a_lead))
  lo = stop_distance + v_ego**2 / (2. * 3.5)
  hi = stop_distance + v_ego**2 / (2. * 2.5) + .5
  weight = np.interp(obstacle, [lo, hi], [1., 0.])
  radar_closer = radar[:, 0] + radar[:, 1]**2 / (2. * comfort_brake) < fused[:, 0] + fused[:, 1]**2 / (2. * comfort_brake)
  return (1. - weight) * fused + weight * np.where(radar_closer[:, None], radar, fused)
