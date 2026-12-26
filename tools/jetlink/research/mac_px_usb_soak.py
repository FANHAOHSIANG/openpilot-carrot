"""Synthetic C4 bench only. Use the existing JetLink daemon and its negotiated App, never open another USB owner."""
import argparse
import json
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'third_party/jetlink'), str(ROOT)]
from jetlink import parallax_wire as px
from openpilot.selfdrive.modeld.jetlink import link
from openpilot.selfdrive.modeld.jetlink.mac_px_app import CAP


def parked(params):
  if (not params.get_bool('IsOffroad') or params.get_bool('IsOnroad') or
      params.get_int('ClusterMacPxApp') != 1):
    raise RuntimeError('Requires parked PX App bench, disconnected from the vehicle')


def summary(values):
  if not values:
    return {}
  median, p95, p99 = np.percentile(values, [50, 95, 99])
  return dict(median_ms=float(median), p95_ms=float(p95), p99_ms=float(p99),
              max_ms=max(values), late_frames=sum(ms >= 50. for ms in values))


class Coverage:
  """Require actual, increasing worker counters. Settings and a cached HUD file are insufficient."""
  def __init__(self):
    self.previous = None
    self.session = None
    self.windows = self.combined = self.wide = 0
    self.usb = {}

  def update(self, status, now):
    usb = status.get('px_usb') or {}
    if (not usb.get('samples') or not 0 <= now - status['updated'] < 2.5 or
        usb['session'] == self.session and usb['frames'] <= self.usb['frames']):
      return
    if self.session is not None and usb['session'] != self.session:
      raise RuntimeError('USB session changed during bench')
    self.usb, self.session = usb, usb['session']
    state = status.get('telemetry') or {}
    work = state.get('px_vision')
    active = (state.get('carrot_hud_connected') is True and
              0 <= now - status.get('telemetry_updated', 0) < 2.5)
    before = self.previous
    self.previous = work if active else None
    self.windows += 1
    if active and before and work and work['pid'] == before['pid']:
      if all(work[k] > before[k] for k in ('objects', 'occupancy')):
        self.combined += 1
        self.wide += int(work['dual'] > before['dual'])


def run(client, params, seconds, report):
  parked(params)
  px.validate(client.spec)
  if (px.V8 or client.peer.get(CAP) is not True or client.peer.get('carrot_host') != 'mac' or
      client.peer.get('carrot_mac_px_v1') != px.WEIGHTS_SHA or client.peer.get('carrot_hud_v1') is not True):
    raise RuntimeError('Expected shared USB PX App with HUD')
  rng = np.random.default_rng(1221)
  spec = client.spec
  images = rng.integers(0, 256, spec.warped_shape, np.uint8)
  strips = rng.integers(0, 256, (2, 80, 80), np.uint8)
  packed = np.zeros(spec.wire_packed_nelem, np.float32)
  start = 0
  for name, size in zip(spec.packed_shapes, spec.packed_sizes, strict=True):
    if name == 'traffic_convention':
      packed[start] = 1.
    start += size
  coverage = Coverage()
  elapsed, graph, server = [], [], []
  begin = due = time.monotonic()
  frames = seconds * 20
  gaps = 0
  try:
    for i in range(frames):
      time.sleep(max(0., due - time.monotonic()))
      parked(params)
      now = time.monotonic()
      gaps += int(now - due >= .05)
      due = max(due + .05, now + .025)
      images[0, 0] = i % 256
      mode = 1 if i % 200 < 100 else 2
      sample = px.motion(mode, 15., 0., False, False, i, time.monotonic_ns())
      px.add_sensors(sample, strips, None)
      packed[spec.packed_nelem:] = sample
      sent = time.monotonic()
      row = client.infer(images, packed, i, reset=i == 0)
      elapsed.append((time.monotonic()-sent)*1000)
      graph.append(client.timings[0]/1000.)
      server.append(client.timings[2]/1000.)
      if (row.shape != (px.REPLY,) or not np.isfinite(row).all() or
          (i == 0 and row[px.PREFIX:].any()) or (i >= 40 and row[px.PREFIX] != mode) or
          (mode == 1 and row[px.PREFIX+2] != 0.)):
        raise RuntimeError(f'Invalid response at frame {i}')
      if i % 10 == 9:
        status = json.loads(link.STATUS.read_text())
        coverage.update(status, time.monotonic())
    report['complete'] = True
  finally:
    report.update(frames=len(elapsed), target_frames=frames, seconds=time.monotonic()-begin,
                  missed_periods=gaps, c4_ipc_usb_roundtrip=summary(elapsed), host=summary(server), graph=summary(graph),
                  usb_last_snapshot=coverage.usb, telemetry_windows=coverage.windows,
                  hud_objects_occupancy_windows=coverage.combined, with_wide_windows=coverage.wide,
                  timing_pass=bool(report.get('complete') and not gaps and max(elapsed, default=50.) < 50.),
                  concurrent_load_observed=coverage.combined > 0)


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--isolated-bench', required=True, action='store_true')
  parser.add_argument('--seconds', type=int, default=600)
  args = parser.parse_args()
  if not 10 <= args.seconds <= 3600:
    parser.error('Use 10–3600 seconds')
  from openpilot.common.params import Params
  params = Params()
  parked(params)
  report = dict(complete=False, synthetic=True, ready_for_driving=False)
  path = Path('/data') / f'px-usb-{time.time_ns()}.json'
  try:
    client = link.Client()
    try:
      run(client, params, args.seconds, report)
    finally:
      client.close()
  except (Exception, KeyboardInterrupt) as exc:
    report['error'] = type(exc).__name__ + ' ' + str(exc)[:180]
    raise
  finally:
    data = json.dumps(report, indent=2, allow_nan=False)
    print(data, path, flush=True)
    with path.open('x') as out:
      out.write(data + '\n')
  return 0 if report['timing_pass'] and report['concurrent_load_observed'] else 1


if __name__ == '__main__':
  sys.exit(main())
