"""Optional low-priority observer. Never writes CAN, params, or driver state."""
import json
import os
import tempfile
import time
from openpilot.selfdrive.vasm import ROOT, STATE, MAX_AGE, requested


def publish(ts, active, path=STATE):
  with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
    json.dump([ts, *active], f)
  try:
    os.replace(f.name, path)
  finally:
    if os.path.exists(f.name):
      os.unlink(f.name)


def allowed(sm, drive):
  return (sm.all_checks() and sm['carState'].canValid and sm['carState'].gearShifter == drive
          and sm['carState'].vEgo > 0.5 and int(sm['deviceState'].thermalStatus) < 2)


class Sampling:
  """Permit a short confirmation burst. Expiry stays tied to the camera clock."""
  def __init__(self):
    self.next_burst = self.until = self.limit = 0.

  def interval(self, now, cpu, scores):
    if max(scores) >= .85:
      if now >= self.next_burst:
        self.limit, self.next_burst = now + 2.5, now + 10.
      self.until = min(self.limit, now + .40)
    return max(.099, cpu / (.70 if now < self.until else .40))


def observe(client, sm, drive, detector, gate):
  sampling = Sampling()
  last = -1
  visible = False
  deadline = 0.
  while requested():
    if not client.is_connected() and not client.connect(False):
      gate.reset()
      time.sleep(.5)
      continue
    frame = client.recv(timeout_ms=100)
    sm.update(0)
    ts = int(client.timestamp_eof) if frame is not None else 0
    if frame is None or not allowed(sm, drive) or not 0 <= time.monotonic_ns()-ts <= 150_000_000:
      gate.reset()
      if visible:
        publish(0, (False, False))
        visible = False
      time.sleep(.04)
      continue
    if ts <= last or time.monotonic() < deadline:
      continue
    last = ts
    start, cpu = time.monotonic(), time.process_time()
    scores = detector.scores(frame.data, frame.width, frame.height, frame.stride, frame.uv_offset)
    deadline = start + sampling.interval(start, time.process_time()-cpu, scores)
    sm.update(0)
    if time.monotonic_ns()-ts >= MAX_AGE or not allowed(sm, drive):
      gate.reset()
      publish(0, (False, False))
      visible = False
      time.sleep(.1)
      continue
    active = gate.update(ts, scores)
    publish(ts, active)
    visible = any(active)


def main():
  if not requested():
    return
  os.nice(10)
  os.environ['OPENBLAS_NUM_THREADS'] = '1'
  os.environ['OMP_NUM_THREADS'] = '1'
  from openpilot.cereal import messaging, car
  from msgq.visionipc import VisionIpcClient, VisionStreamType
  try:
    from openpilot.selfdrive.vasm.engine import Detector, Gate
    detector = Detector(ROOT/'v_asm_model.onnx', json.loads((ROOT/'windows.json').read_text()))
    print('V-ASM shadow only', detector.backend, detector.shape, flush=True)
    client = VisionIpcClient('camerad', VisionStreamType.VISION_STREAM_DRIVER, True)
    sm = messaging.SubMaster(['carState', 'deviceState', 'driverStateV2'])
    observe(client, sm, car.CarState.GearShifter.drive, detector, Gate())
  except Exception as err:
    print('V-ASM disabled until restart:', type(err).__name__, str(err)[:180], flush=True)
    STATE.unlink(missing_ok=True)
    while requested():
      time.sleep(1)
  finally:
    STATE.unlink(missing_ok=True)


if __name__ == '__main__':
  main()
