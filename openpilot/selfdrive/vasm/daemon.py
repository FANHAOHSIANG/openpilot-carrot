"""Optional low-priority observer. Never writes CAN, params, or driver state."""
import json
import os
import tempfile
import time
from openpilot.selfdrive.vasm import ROOT, STATE, MAX_AGE, requested


def publish(ts, active, path=STATE, stamps=None):
  with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
    json.dump([ts, *active] if stamps is None else [ts,*active,*stamps], f)
  try:
    os.replace(f.name, path)
  finally:
    if os.path.exists(f.name):
      os.unlink(f.name)


def allowed(sm, drive):
  return (sm.all_checks() and sm['carState'].canValid and sm['carState'].gearShifter == drive
          and sm['carState'].vEgo > 0.5 and int(sm['deviceState'].thermalStatus) < 2)


class Metrics:
  def __init__(self):
    self.start = time.monotonic()
    self.cpu = time.process_time()
    self.mode = ''
    self.clear()

  def clear(self):
    self.samples = [0,0]
    self.cost = []
    self.remote = []
    self.drops = 0

  def report(self, mode, reason, indices=(), ms=None, mac_ms=None, dropped=False):
    from .link import STATS, write
    now = time.monotonic()
    changed = mode != self.mode
    if changed:
      self.clear()
      self.start,self.cpu,self.mode = now,time.process_time(),mode
    if ms is not None:
      self.cost.append(ms)
      self.drops += int(dropped)
      if mac_ms is not None:
        self.remote.append(mac_ms)
      if not dropped:
        for i in indices:
          self.samples[i] += 1
    elapsed = now-self.start
    if not changed and elapsed < 1:
      return
    try:
      from pathlib import Path
      rss = int(Path('/proc/self/status').read_text().split('VmRSS:')[1].split()[0])/1024
      write(STATS,[now,dict(mode=mode,reason=reason,
        fps=[round(n/max(.001,elapsed),1) for n in self.samples] if not changed else None,
        cpu=round(100*(time.process_time()-self.cpu)/elapsed,1) if not changed else None,
        rss=round(rss,1),latency=round(sum(self.cost)/len(self.cost),1) if self.cost else None,
        mac=round(sum(self.remote)/len(self.remote),1) if self.remote else None,dropped=self.drops)])
    except (OSError,ValueError,IndexError):
      pass
    self.start,self.cpu = now,time.process_time()
    self.clear()


def observe(client, sm, drive, detector, gate, remote=None, metrics=None):
  from .link import Remote
  remote = remote or Remote()
  metrics = metrics or Metrics()
  last,deadline,side = -1,0.,0
  mode = ''
  interval = .10
  burst, next_burst = 0.,0.
  visible = False
  try:
    while requested():
      if not client.is_connected() and not client.connect(False):
        gate.reset()
        remote.close()
        metrics.report('idle','camera')
        time.sleep(.5)
        continue
      frame = client.recv(timeout_ms=100)
      sm.update(0)
      ts = int(client.timestamp_eof) if frame is not None else 0
      if frame is None or not allowed(sm,drive) or not 0 <= time.monotonic_ns()-ts <= 150_000_000:
        gate.reset()
        remote.close()
        if visible:
          publish(0,(False,False))
          visible = False
        metrics.report('idle','paused')
        time.sleep(.04)
        continue
      if ts <= last or time.monotonic() < deadline:
        continue
      last = ts
      start,cpu = time.monotonic(),time.process_time()
      mac = remote.ready()
      if mac:
        try:
          raw = detector.pair(frame)
          scores = remote.predict(raw,ts)
          del raw
          indices = (0,1)
          interval = .145
        except Exception:
          remote.reset()
          gate.reset()
          publish(0,(False,False))
          metrics.report('C4','timeout',(),1000*(time.monotonic()-start),dropped=True)
          continue
      else:
        value = detector.single(frame,side)
        scores = (None,value) if side else (value,None)
        indices = (side,)
        side = 1-side
        if value >= .85 and start >= next_burst:
          burst,next_burst = start+.85,start+3.
        # Budget a fraction of one core. Do not queue extra work on a slow device.
        tracking = value >= .85 or any(gate.active)
        budget = .55 if start < burst else (.40 if tracking else .32)
        interval = max(.098 if tracking else .123, (time.process_time()-cpu)/budget)
      current = 'Mac' if mac else 'C4'
      if current != mode:
        gate.reset()
        mode = current
      deadline = start+interval
      sm.update(0)
      age = time.monotonic_ns()-ts
      dropped = not 0 <= age < MAX_AGE or not allowed(sm,drive)
      metrics.report(mode,remote.reason,indices,1000*(time.monotonic()-start),remote.infer_ms if mac else None,dropped)
      if dropped:
        gate.reset()
        publish(0,(False,False))
        visible = False
        continue
      # Include camera cadence jitter and one missed alternating slot, capped at 800 ms.
      horizon = int((.15 + (2 if mac else 3)*interval)*1e9)
      gate.update(ts,scores,horizon)
      stamps = [p if 0 <= time.monotonic_ns()-p < MAX_AGE else 0 for p in gate.positive]
      publish(ts,tuple(bool(p) for p in stamps),stamps=stamps)
      visible = any(stamps)
  finally:
    remote.close()
    publish(0,(False,False))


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
    from .link import OFFER
    OFFER.unlink(missing_ok=True)
    print('V-ASM disabled until restart:', type(err).__name__, str(err)[:180], flush=True)
    STATE.unlink(missing_ok=True)
    while requested():
      time.sleep(1)
  finally:
    STATE.unlink(missing_ok=True)


if __name__ == '__main__':
  main()
