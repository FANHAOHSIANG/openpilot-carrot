"""Standard Springbock PX 4.4.6 USB bench. No camera, IPC, command publisher or persistent settings."""
import time

import numpy as np

from jetlink import parallax_wire as px
from openpilot.common.jetlink_peer import is_mac_peer, standard_px_only


def check_parked(params, connected):
  if not params.get_bool('IsOffroad') or params.get_bool('IsOnroad') or not connected():
    raise RuntimeError('Isolated Mac PX bench requires offroad state and continuous USB')


def check_peer(peer, mode):
  if (mode != 'usb' or not is_mac_peer(peer) or not standard_px_only(peer, px)
      or peer.get('protocol') != 2 or peer.get('carrot_host') != 'mac'
      or peer.get('stateful_v2') is not True or peer.get('loaded') != px.MODEL_SHA
      or peer.get('carrot_mac_px_v1') != px.WEIGHTS_SHA):
    raise ValueError('This PX branch only accepts the paired standard V4.4.6 Mac USB bench')


def measure(client, params, connected, *, clock=time.monotonic_ns, sleep=time.sleep):
  """One paced synthetic sequence. Keep only exchange durations, never model predictions."""
  spec = client.spec
  px.validate(spec)
  if px.V8 or spec.wire_packed_nelem != spec.packed_nelem + px.MOTION:
    raise ValueError('Standard Springbock PX is required')
  check_parked(params, connected)
  rng = np.random.default_rng(446)
  image = rng.integers(0, 256, spec.warped_shape, np.uint8)
  packed = np.zeros(spec.wire_packed_nelem, np.float32)
  views = np.split(packed[:spec.packed_nelem], np.cumsum(spec.packed_sizes[:-1]))
  fields = dict(zip(spec.packed_shapes, views, strict=True))
  fields['traffic_convention'][:] = (1., 0.)
  times = []
  period = 50_000_000
  due = clock()
  for frame in range(81):
    mode = 1 if 39 <= frame < 59 else 2 if 59 <= frame < 79 else 0
    sample = px.motion(mode, 15., 0., False, False, frame, 10_000_000_000 + period * frame)
    px.add_sensors(sample, rng.integers(0, 256, (2, 80, 80), np.uint8), None)
    packed[spec.packed_nelem:] = sample
    image[0, 0] = frame
    wait = due - clock()
    if wait > 0:
      sleep(wait / 1e9)
    check_parked(params, connected)
    start = clock()
    reply = client.infer(image, packed, frame, reset=frame in (0, 80), want_state=frame % 20 == 0)
    duration = clock() - start
    check_parked(params, connected)
    due = start + period
    if reply.shape != (px.REPLY,) or not np.isfinite(reply).all() or reply[px.PREFIX] != mode:
      raise ValueError('Invalid PX bench response')
    if not mode and reply[px.PREFIX:].any():
      raise ValueError('Stale PX output during history, disengagement or reset')
    if mode == 1 and reply[px.PREFIX + 2] != 0:
      raise ValueError('Unexpected lateral output in longitudinal test')
    if mode:
      times.append(duration)
  late = sum(t >= period for t in times)
  return dict(profile=px.STANDARD_CAPABILITY, weights=px.WEIGHTS_SHA, frames=81, measured=len(times),
              late_frames=late, max_ms=max(times) / 1e6, timing_pass=len(times) == 40 and not late,
              ready_for_driving=False)
