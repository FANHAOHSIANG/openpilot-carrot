"""One low-priority, read-only observer while authenticated progress is fresh."""
import asyncio
import contextlib
import json
import os
from pathlib import Path
import time


class AutoCheck:
  def __init__(self, feed):
    self.feed = feed
    self.task = None
    self.latest = {}
    self.retry = 0.
    self.instance = None

  def active(self):
    snap = self.feed.snapshot()
    return (snap.get('state') == 'active' and self.feed.plan is not None and
            self.feed.plan.token == self.instance and snap.get('paired') is True)

  def status(self, plan):
    now = time.monotonic()
    if self.task is None or self.task.done():
      if now < self.retry:
        return {'status': 'unavailable'}
      self.instance = plan.token
      self.latest = {}
      self.task = asyncio.create_task(self.run())
    sample = self.latest
    if (self.instance != plan.token or not self.active() or not 0 <= now-sample.get('at', -1e9) < 1.2
        or sample.get('generation') != self.feed.latest or sample.get('deadline', 0) <= now
        or sample.get('sequence', 0) not in (self.feed.sequence, self.feed.sequence-1, self.feed.sequence-2)):
      return {'status': 'checking'}
    if sample.get('v2_turn') is not None:
      guide = self.feed.data['naviV2']['guidanceCurrent']
      if guide.get('turnType') != sample['v2_turn']:
        return {'status': 'checking'}
    return {k: sample[k] for k in ('status', 'gap_m', 'lateral_m', 'accuracy_m', 'speed_kph', 'n16_command', 'shadow') if k in sample}

  async def run(self):
    proc = None
    try:
      script = Path(__file__).with_name('run_noo.sh')
      proc = await asyncio.create_subprocess_exec('bash', str(script), '--live',
        env=dict(os.environ, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', SR_AUTOCHECK='1'),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
      while self.active():
        try:
          line = await asyncio.wait_for(proc.stdout.readline(), .6)
        except asyncio.TimeoutError:
          continue
        if not line:
          self.retry = time.monotonic()+15
          break
        report = json.loads(line)
        if report.get('publishes') is False and report.get('status'):
          self.latest = report
    except (RuntimeError, OSError, ValueError, AttributeError):
      self.retry = time.monotonic()+15
    finally:
      self.latest = {}
      if proc is not None and proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
          proc.terminate()
        try:
          await asyncio.wait_for(proc.wait(), 1.)
        except asyncio.TimeoutError:
          with contextlib.suppress(ProcessLookupError):
            proc.kill()
          await proc.wait()

  async def stop(self):
    if self.task and not self.task.done():
      self.task.cancel()
      with contextlib.suppress(asyncio.CancelledError):
        await self.task
