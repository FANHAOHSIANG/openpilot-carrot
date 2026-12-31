"""Native camera warp and a guarded switch between local and Jetlink inference."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import math
import os
from pathlib import Path
import time

import numpy as np

from openpilot.common.jetlink_peer import is_mac_peer
from openpilot.selfdrive.modeld.jetlink.link import ClientConnection, SPEC, FAULT, state, peer_ready
from jetlink import parallax_wire as px
from openpilot.selfdrive.modeld.jetlink.prepare import WarpPreparation
from openpilot.selfdrive.modeld.jetlink.contracts import model_name, parse_outputs
from openpilot.selfdrive.modeld.jetlink.inputs import fill_inputs
from openpilot.selfdrive.navigation import sr_noo
from openpilot.selfdrive.modeld.model_join import may_join
from openpilot.selfdrive.modeld.parallax import PARALLAX_SHA

MODEL_STATUS = Path('/dev/shm/carrot-jetlink-model.json')
MEMORY_LIMIT = 85


class ParkedRetry:
  """Only for a Mac image preparation cancelled by transient device pressure."""
  LIMIT = 2
  COOLDOWN = 30.
  STABLE = 5.

  def __init__(self, sha, reason, now):
    self.sha = sha
    self.attempts = 0
    self.pause(reason, now)

  def pause(self, reason, now):
    self.cause = reason
    self.not_before = now + self.COOLDOWN
    self.running = False
    self.since = self.last = None
    self.remaining = 0

  def check(self, now, blocked):
    # Check each camera frame, including while the worker or handshake is pending.
    # A gap is not evidence of continuous standstill.
    gap = self.last is not None and not 0 <= now - self.last < .25
    self.last = now
    if self.running and (blocked or gap):
      self.pause(blocked or 'vehicle', now)
    if not self.running and self.attempts >= self.LIMIT:
      return 'limit'
    if blocked:
      self.since = None
      return blocked
    if self.running:
      return ''
    if self.since is None or gap:
      self.since = now
    self.remaining = math.ceil(max(self.not_before, self.since + self.STABLE) - now)
    if self.remaining > 0:
      return 'cooldown'
    self.attempts += 1
    self.running = True
    return ''


def make_warp_inputs():
  from tinygrad import Tensor
  transforms = {k: np.eye(3, dtype=np.float32) for k in ('tfm', 'big_tfm')}
  return transforms, {k: Tensor(v, device='NPY').realize() for k, v in transforms.items()}


def warm_parent_qcom(width, height, inputs):
  # An isolated policy initializes QCOM only in its child. Prime modeld's own
  # device, camera cache-flush helper and JIT dispatch before publishing frames.
  # Use the existing local camera graph, without running a policy or touching
  # live camera buffers. Jetlink still prepares and verifies its own warp later.
  from tinygrad import Device, Tensor
  from tinygrad.runtime.ops_qcom import dcache_flush
  from openpilot.common.file_chunker import open_file_chunked
  from openpilot.selfdrive.modeld.helpers import load_oob, modeld_pkl_path
  from openpilot.system.camerad.cameras.nv12_info import get_nv12_info

  if Device['QCOM'].device != 'QCOM':
    raise RuntimeError('Jetlink camera adapter requires the native QCOM device')
  dcache_flush()
  with open_file_chunked(modeld_pkl_path(False)) as stream:
    warp = load_oob(stream)[width, height]
  size = get_nv12_info(width, height)[3]
  frames = {name: Tensor(np.zeros(size, np.uint8), device='QCOM').realize() for name in ('frame', 'big_frame')}
  warp(**inputs, **frames).numpy()
  return frames


class WarpDispatch:
  """Reuse the static TinyJit input binding, never a frame or a transform value."""
  def __init__(self, jit):
    from tinygrad.helpers import JIT
    self.jit = jit
    self.bindings = {}
    self.capture = getattr(jit, 'captured', None) if JIT else None
    if self.capture is not None and (self.capture.expected_names != ['big_frame', 'big_tfm', 'frame', 'tfm']
                                     or any(variables for _, variables, _, _ in self.capture.expected_input_info)):
      self.capture = None

  def __call__(self, inputs, frames):
    from tinygrad.helpers import JIT
    jit = self.jit
    if (self.capture is None or jit.captured is not self.capture or not JIT or jit.cnt < 2
        or len(inputs) != 2 or len(frames) != 2):
      return jit(**inputs, **frames)
    # The camera ring and the two NPY matrix tensors have stable identities.
    # Let TinyJit check names, views, types, devices and aliases on each miss.
    key = (frames['big_frame'].uop, inputs['big_tfm'].uop, frames['frame'].uop, inputs['tfm'].uop)
    binding = self.bindings.get(key)
    if binding is not None and all(u.realized is not None for u in binding):
      result = self.capture(binding, {})
      jit.cnt += 1
      return result
    result = jit(**inputs, **frames)
    bases = [u.base for u in key]
    if len(set(bases)) == 4 and all(u.realized is not None for u in bases):
      if len(self.bindings) >= 64:
        self.bindings.clear()
      self.bindings[key] = bases
    return result


def _cache_warp_output(jit):
  """Replace only the dedicated, fully overwritten result before the first dispatch."""
  from tinygrad import Device
  from tinygrad.device import BufferSpec
  from tinygrad.runtime.ops_qcom import kgsl, flag
  capture = jit.captured
  ret = capture.ret
  uop = ret.uop.base
  buf = uop.buffer
  if (buf.device != 'QCOM' or buf._base is not None or buf.allocated_views or buf.options is not None or
      buf.nbytes != 393216 or tuple(ret.shape) != (2, 6, 128, 256) or uop not in capture._written_uops):
    return None
  dev = Device['QCOM']
  try:
    obj = dev._gpu_alloc(buf.nbytes, flags=flag('KGSL_CACHEMODE', kgsl.KGSL_CACHEMODE_WRITEBACK))
  except OSError:
    return None
  alloc = obj.meta[0]
  try:
    if alloc.flags & kgsl.KGSL_CACHEMODE_MASK != flag('KGSL_CACHEMODE', kgsl.KGSL_CACHEMODE_WRITEBACK):
      raise ValueError('QCOM output cache mode unavailable')
    kgsl.IOCTL_KGSL_GPUMEM_SYNC_CACHE(dev.fd, id=alloc.id, op=kgsl.KGSL_GPUMEM_CACHE_FLUSH)
  except Exception:
    dev._gpu_free(obj)
    return None
  if buf.is_initialized():
    buf.deallocate()
  buf.options = BufferSpec(nolru=True)
  buf.allocate(opaque=obj)
  return buf


def _invalidate_output(result, binding):
  from tinygrad.runtime.ops_qcom import kgsl
  from tinygrad.engine.realize import capturing
  buf, uop = binding
  dev = buf.allocator.dev
  # The GPU always writes this entire dedicated result. The CPU only reads it.
  # Invalidate after completion on *each* frame, including fallback copies.
  dev.synchronize()
  if capturing or result.uop is not uop or uop.base.buffer is not buf:
    raise ValueError('Jetlink output allocation changed')
  kgsl.IOCTL_KGSL_GPUMEM_SYNC_CACHE(dev.fd, id=buf._buf.meta[0].id, op=kgsl.KGSL_GPUMEM_CACHE_INV)
  return buf


class Warp:
  dispatch = None
  cached_output = None

  def __init__(self, width, height, prepared=None, input_buffers=None):
    started, cpu_started = time.monotonic(), time.thread_time()
    from tinygrad import Device
    from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
    # The local model already uses QCOM explicitly. DEFAULT can still be unset
    # and probe every earlier backend, blocking live inference for hundreds of ms.
    if Device['QCOM'].device != 'QCOM':
      raise RuntimeError('Jetlink camera adapter requires the native QCOM device')
    self.size = get_nv12_info(width, height)[3]
    self.transforms, self.inputs = input_buffers if input_buffers is not None else make_warp_inputs()
    self.blobs = {}
    self.timings = (0., 0., 0.)
    if prepared is not None:
      inputs_ready = time.monotonic()
      from openpilot.selfdrive.modeld.helpers import load_oob
      value = load_oob(io.BytesIO(prepared))
      if value['identity'] != (width, height, self.size, SPEC.sha256):
        raise ValueError('prepared Jetlink warp contract mismatch')
      self.run_warp = value['warp']
      if input_buffers is not None and px.V8:
        self.dispatch = WarpDispatch(self.run_warp)
      self.init_timings = (inputs_ready - started, time.monotonic() - inputs_ready, time.thread_time() - cpu_started)
      return
    from tinygrad import Tensor, TinyJit
    from openpilot.selfdrive.modeld.compile_modeld import NV12Frame, make_warp
    self.run_warp = TinyJit(make_warp(NV12Frame(width, height, *get_nv12_info(width, height)), 512, 256, SPEC.frame_skip))
    dummy = {k: Tensor(np.zeros(self.size, np.uint8), device='QCOM').realize() for k in ('frame', 'big_frame')}
    for _ in range(3):
      result = self.run_warp(**self.inputs, **dummy).numpy()
      if result.shape != SPEC.warped_shape or result.dtype != np.uint8:
        raise ValueError('unexpected camera warp contract')
    from openpilot.system.hardware import HARDWARE
    from openpilot.selfdrive.modeld.jetlink.warp import validated_warp
    self.run_warp = validated_warp(self.run_warp, NV12Frame(width, height, *get_nv12_info(width, height)),
                                   self.transforms, self.inputs, SPEC.frame_skip, HARDWARE.get_device_type())

  def prime(self, frames):
    # A different process validated the pixels. Exercise this restored JIT's
    # first dispatch and its completion fence on private QCOM allocations.
    started = time.monotonic()
    buf = _cache_warp_output(self.run_warp) if self.dispatch is not None and self.dispatch.capture is not None else None
    result = self.run_warp(**self.inputs, **frames)
    submitted = time.monotonic()
    if buf is not None:
      if result._buffer() is not buf:
        raise ValueError('Jetlink warp output binding mismatch')
      self.cached_output = buf, result.uop
    self._read_output(result, np.empty(SPEC.warped_shape, np.uint8))
    return (submitted - started) * 1000, (time.monotonic() - submitted) * 1000

  def save_prepared(self, path, width, height):
    from tinygrad import Tensor
    from openpilot.selfdrive.modeld.helpers import dump_oob
    with path.open('wb') as output:
      dump_oob({'identity': (width, height, self.size, SPEC.sha256), 'warp': self.run_warp}, output)
    # Verify serialization before handing the executable to modeld. The existing
    # 27-probe exact GPU validation has already selected the implementation.
    restored = Warp(width, height, path.read_bytes())
    rng = np.random.default_rng(7527)
    frames = {k: Tensor(rng.integers(0, 256, self.size, dtype=np.uint8), device='QCOM').realize() for k in ('frame', 'big_frame')}
    expected = self.run_warp(**self.inputs, **frames).numpy()
    for _ in range(3):
      actual = restored.run_warp(**restored.inputs, **frames).numpy()
      if actual.shape != expected.shape or actual.dtype != expected.dtype or not np.array_equal(actual, expected):
        raise ValueError('prepared Jetlink warp serialization changed pixels')

  @staticmethod
  def read_result(result, output_buffer=None):
    if output_buffer is None:
      return result.numpy()
    if (output_buffer.dtype != np.uint8 or output_buffer.shape != tuple(result.shape)
        or not output_buffer.flags.c_contiguous or not output_buffer.flags.writeable):
      # The GPU submission already exists. Preserve its completion fence even
      # when a bad destination prevents copying into the connection-owned slot.
      result.numpy()
      raise ValueError('invalid warp destination')
    # _buffer preserves tinygrad realization/JIT guards; copyout retains the
    # QCOM completion fence. The only removed step is the subsequent IPC copy.
    result._buffer().copyout(memoryview(output_buffer).cast('B'))
    return output_buffer

  def _read_output(self, result, output_buffer):
    if self.cached_output is not None:
      buf = _invalidate_output(result, self.cached_output)
      if (output_buffer is not None and output_buffer.dtype == np.uint8 and output_buffer.shape == tuple(result.shape)
          and output_buffer.flags.c_contiguous and output_buffer.flags.writeable):
        buf.copyout(memoryview(output_buffer).cast('B'))
        return output_buffer
    return self.read_result(result, output_buffer)

  def __call__(self, bufs, transforms, *, prepare=None, output_buffer=None):
    from tinygrad import Tensor
    started = time.monotonic()
    frames = {}
    for key, arg in (('img', 'frame'), ('big_img', 'big_frame')):
      source = np.frombuffer(bufs[key].data, np.uint8)
      if source.size != self.size:
        raise ValueError('camera layout changed')
      cache_key = (key, source.ctypes.data)
      if cache_key not in self.blobs:
        if len(self.blobs) >= 64:
          self.blobs.clear()
          if self.dispatch is not None:
            self.dispatch.bindings.clear()
        self.blobs[cache_key] = Tensor.from_blob(source.ctypes.data, (self.size,), dtype='uint8', device='QCOM')
      frames[arg] = self.blobs[cache_key]
    self.transforms['tfm'][:] = transforms['img']
    self.transforms['big_tfm'][:] = transforms['big_img']
    prepared = time.monotonic()
    result = self.dispatch(self.inputs, frames) if self.dispatch is not None else self.run_warp(**self.inputs, **frames)
    submitted = time.monotonic()
    if prepare is None:
      self.stage_timings = {}
      output = self._read_output(result, output_buffer)
      self.timings = (prepared - started, submitted - prepared, time.monotonic() - submitted)
      return output
    # QCOM submission is asynchronous. Only independent CPU context preparation
    # may overlap it: no second camera frame, GPU call or buffer replacement.
    # Even if preparation fails, drain this submission before local fallback
    # touches the shared QCOM device. Never suppress the preparation exception.
    try:
      if prepare is not None:
        prepare()
    finally:
      inputs_ready = time.monotonic()
      output = self._read_output(result, output_buffer)
      finished = time.monotonic()
      self.timings = (prepared - started, submitted - prepared, finished - submitted)
      self.stage_timings = {'warp_prepare_ms': (prepared - started) * 1000,
                            'warp_submit_ms': (submitted - prepared) * 1000,
                            'input_prepare_ms': (inputs_ready - submitted) * 1000,
                            'warp_read_ms': (finished - inputs_ready) * 1000}
    return output


def _prime_worker_init():
  if hasattr(os, 'sched_setscheduler'):
    os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
    os.sched_setaffinity(0, {0, 1, 2})


def _warm_sensors():
  # Exercise the native strip reader and first FFT on private arrays only.
  # No real camera, microphone, alert or inference history is consumed.
  from openpilot.selfdrive.modeld.parallax.vision.side import SideStrips
  side = SideStrips(np.array([[56., 0., 96.], [0., 56., 64.], [0., 0., 1.]]))
  side.calibrate(np.zeros(3))
  strips = side.extract(np.zeros((128, 192), np.uint8))
  features = None
  if os.getenv('CARROT_PARALLAX_AUDIO', '1') == '1':
    from openpilot.selfdrive.modeld.parallax.audio import AudioBuffer, NEED
    scratch = AudioBuffer()
    for stamp, samples in enumerate((800, 800, NEED - 1600)):
      scratch.add_audio(stamp, bytes(samples * 2))
      features = scratch.features(stamp)
  px.add_sensors(np.zeros(px.MOTION, np.float32), strips, features)


def prime_restored_warp(size, prepared, inputs, frames):
  """Only Scarab has a separate GPU process. The adapter stays private until completion."""
  warp = Warp(*size, prepared=prepared, input_buffers=inputs)
  timings = warp.prime(frames)
  navigation = None
  if px.V8:
    from openpilot.selfdrive.modeld.jetlink.noo_v8 import Navigation
    navigation = Navigation()
    try:
      _warm_sensors()
    except Exception:
      # Optional input failures must retain their existing live fallback.
      import logging
      logging.getLogger(__name__).exception('Parallax sensor warmup unavailable')
  return warp, navigation, timings


class JoiningModel:
  park_retry = None
  mac_sha = None
  memory_percent = None
  resource_wait = ''
  warp_cache_enabled = False
  refresh_warp_cache = False
  prewarm_allowed = False
  prewarming = False
  prewarm_attempted = False
  priming = None
  primed_noo = None
  camera_frame = None

  def __init__(self, small, width, height):
    from openpilot.selfdrive.modeld.parse_model_outputs import Parser
    from openpilot.system.hardware import HARDWARE
    self.warp_cache_enabled = HARDWARE.get_device_type() == 'mici' and os.getenv('JETLINK_WARP_CACHE', '1') == '1'
    self.phase_enabled = HARDWARE.get_device_type() == 'mici'
    self.source_sof = 0
    self.small = small
    self.warp = None
    self.warp_size = (width, height)
    # Keep small NPY-only inputs ready, independent of the local model's buffers.
    self.warp_inputs = make_warp_inputs()
    if getattr(small, 'isolated_runtime', False):
      frames = warm_parent_qcom(width, height, self.warp_inputs[1])
      if self.phase_enabled:
        # Reuse the dummy buffers and create the thread before the first live
        # frame. No dummy allocation or thread migration on the handoff path.
        self.prime_frames = frames
        self.prime_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='jetlink-prime')
        self.prime_pool.submit(_prime_worker_init).result()
    self.preparation = None
    self.parser = Parser()
    self.client = None
    self.connection = None
    self.active = False
    self.usbgpu = False
    self.vision_input_names = ['img', 'big_img']
    self.parallax_input = None
    self.packed = np.zeros(SPEC.packed_nelem, np.float32)
    self.spec = SPEC
    self.views = {name: a.reshape(shape) for (name, shape), a in zip(
      SPEC.packed_shapes.items(), np.split(self.packed, np.cumsum(SPEC.packed_sizes[:-1])), strict=True)}
    self.prev_desire = np.zeros(8, np.float32)
    self.frame = 0
    self.sr_input = sr_noo.open_receiver()
    self.join_allowed = False
    self.next_join = 0.
    self.next_status = 0.
    self.ready = False
    self.reset = True
    self.error = ''
    self.small_runs = 0
    self.preparation_failed = False
    self.prepare_allowed = False
    self.last_slow_log = 0.

  def update(self, sm, metadata):
    self.camera_frame = getattr(metadata, 'frame_id', None)
    self.source_sof = metadata.timestamp_sof if self.phase_enabled else 0
    now = time.monotonic()
    keys = ('carState', 'selfdriveState', 'carControl')
    valid = {k: sm.valid[k] and sm.alive[k] for k in keys}
    self.join_allowed = may_join(now, {k: sm[k] for k in keys}, valid, sm.recv_time)
    cs, cc, sd = sm['carState'], sm['carControl'], sm['selfdriveState']
    parked = self.join_allowed and str(getattr(cs, 'gearShifter', '')) == 'park' and cs.standstill and abs(cs.vEgo) < .01
    idle = parked and not (cc.enabled or cc.latActive or cc.longActive or sd.enabled or sd.active)
    self.prewarm_allowed = self.warp_cache_enabled and idle and self.park_retry is None
    report = now >= self.next_status
    # An idle host answers less often than the HUD refreshes. Reread an expiring
    # snapshot once before cancelling a retry, without extending the 3 s lease.
    expired = self.park_retry is not None and self.ready and not peer_ready(self.host_state, now)
    if report or expired:
      self.host_state = state()
      self.ready = peer_ready(self.host_state, now)
      self.mac_sha = self.host_state['sha256'] if self.ready and is_mac_peer(self.host_state['peer']) else None
      if not self.ready and self.park_retry is None:
        self.preparation_failed = False
    if report or self.park_retry is not None:
      fresh = sm.valid['deviceState'] and sm.alive['deviceState'] and 0 <= now - sm.recv_time['deviceState'] < 3
      self.memory_percent = sm['deviceState'].memoryUsagePercent if fresh else None
      self.resource_wait = 'device' if not fresh else ('memory' if not 0 <= self.memory_percent < MEMORY_LIMIT else '')
      self.prepare_allowed = not self.resource_wait
      vehicle_fresh = all(valid[k] and 0 <= now - sm.recv_time.get(k, -1e6) < .25 for k in keys)
      wait = self._update_admission(vehicle_fresh, parked, idle, now)
    sr = getattr(self, 'sr_input', None)
    if sr is not None:
      sr.update(sm, time.monotonic_ns(), self.active and self.client is not None and self.spec.sha256 == sr_noo.N16)
    if report:
      retry = self.park_retry
      record = {'active': self.active, 'ready': self.ready, 'model': model_name(self.spec), 'sha256': self.spec.sha256,
                'sr_noo': sr.status if sr is not None else 'off',
                'wait_reason': wait, 'memory_percent': self.memory_percent,
                'retry_count': retry.attempts if retry else 0, 'retry_cause': retry.cause if retry else '',
                'retry_in_s': retry.remaining if wait == 'cooldown' else 0,
                'nav_model': 'nav_map' in self.spec.input_shapes or (px.V8 and self.spec.sha256 == PARALLAX_SHA),
                'error': self.error, 'updated': now, 'warp_preparing': self.preparation is not None or self.priming is not None,
                'execution': {'cpu_overlap': os.getenv('JETLINK_CPU_OVERLAP', '1') != '0',
                              'shared_input': getattr(self.client, 'shared', None) is not None,
                              'compact_reply': self.spec.sha256 == PARALLAX_SHA or bool(getattr(self.client, 'project_output', False))}}
      tmp = MODEL_STATUS.with_suffix('.tmp')
      tmp.write_text(json.dumps(record))
      os.replace(tmp, MODEL_STATUS)
      self.next_status = now + 1

  def _update_admission(self, vehicle_fresh, parked, idle, now):
    """Restrict only a cancelled Mac preparation. The normal join gate stays authoritative."""
    if self.active:
      return ''
    pin = getattr(self, 'required_sha', None)
    host_wait = ''
    if not self.ready:
      host_wait = 'host'
    elif pin and self.host_state.get('sha256') != pin:
      host_wait = 'identity'
    retry = self.park_retry
    if retry is not None:
      if not host_wait and retry.sha != self.mac_sha:
        host_wait = 'identity'
      parked_wait = 'park' if not parked else ('controls' if not idle else '')
      reason = retry.check(now, host_wait or self.resource_wait or ('vehicle' if not vehicle_fresh else parked_wait))
      self.join_allowed = self.join_allowed and retry.running
      self.preparation_failed = not retry.running
      return reason or 'retrying'
    if host_wait:
      return host_wait
    if not vehicle_fresh:
      return 'vehicle'
    if self.warp is None and self.resource_wait:
      return self.resource_wait
    if not self.join_allowed:
      return 'standstill'
    if self.small_runs < 3:
      return 'warmup'
    if self.connection is not None:
      return 'handshake'
    return ''

  def set_nav_metadata(self, value):
    self.nav_metadata = value

  def _reset_small(self):
    if hasattr(self.small, 'reset'):
      self.small.reset()
      return
    # Captured JITs keep buffer identities: clear in place, never replace queues.
    self.small.prev_desire[:] = 0
    for array in self.small.npy.values():
      array[:] = 0
    for name, tensor in self.small.input_queues.items():
      if name.endswith('_q'):
        tensor._buffer().copyin(memoryview(bytearray(tensor.numel() * tensor.dtype.itemsize)))

  def _fill_navigation_inputs(self, inputs, prepare_only):
    # Never mutate the shared inputs. A USB failure can still fall back to the
    # internal model within this same frame. Leave its native guidance intact.
    sr = getattr(self, 'sr_input', None)
    if sr is not None and self.active and not prepare_only and self.spec.sha256 == sr_noo.N16:
      inputs, meta = sr.select(inputs, time.monotonic_ns())
      if meta is not None:
        self.set_nav_metadata(meta)
    fill_inputs(self.views, inputs, self.prev_desire)

  def run(self, bufs, transforms, inputs, prepare_only):
    from openpilot.common.swaglog import cloudlog
    if self.preparation is not None and (not self.prepare_allowed or (not self.ready and not self.prewarming)
                                         or (self.park_retry is not None and not self.join_allowed)):
      self.preparation.close()
      self.preparation = None
      self.prewarming = False
      if self.ready and not self.prepare_allowed:
        self.preparation_failed = True  # Do not oscillate between allocating and cancelling.
        if self.mac_sha and self.park_retry is None:
          self.park_retry = ParkedRetry(self.mac_sha, self.resource_wait, time.monotonic())
        cloudlog.warning('Jetlink warp cancelled: reason=%s memory=%s retry=%d', self.resource_wait,
                         self.memory_percent, self.park_retry.attempts if self.park_retry else 0)
    # The low-priority isolated worker needs the camera dimensions, not a USB
    # session. Never install its result or create a client before normal admission.
    if (self.warp is None and self.priming is None and self.preparation is None and not self.ready and self.prewarm_allowed
        and self.prepare_allowed and not self.preparation_failed and not self.prewarm_attempted and self.small_runs >= 3 and time.monotonic() >= self.next_join
        and os.getenv('JETLINK_WARP_EARLY', '1') == '1'):
      self.prewarm_attempted = True
      try:
        self.preparation = WarpPreparation(*self.warp_size, use_cache=True, refresh_cache=False)
        self.prewarming = True
        cloudlog.warning('Jetlink warp prewarm starting after %d internal outputs', self.small_runs)
      except Exception:
        cloudlog.exception('Jetlink prewarm skipped; keeping local model')
    if self.prewarming and self.preparation is not None and self.preparation.future.done():
      if self.preparation.future.cancelled() or self.preparation.future.exception() is not None:
        self.preparation.close()
        self.preparation = None
        self.prewarming = False
    if self.ready:
      self.prewarming = False
    if self.preparation is not None and not self.ready and not self.prewarming:
      self.preparation.close()
      self.preparation = None
    if self.priming is not None and self.priming.done():
      try:
        self.warp, self.primed_noo, timings = self.priming.result()
        self.prime_pool.shutdown(wait=False)
        self.prime_frames = self.prime_pool = None
        cloudlog.warning('Jetlink modeld warp primed camera=%s submit/read ms %.2f/%.2f', self.camera_frame, *timings)
      except Exception as exc:
        self.refresh_warp_cache = True
        self.error = str(exc)
        if self.park_retry is not None:
          self.park_retry.pause('prime', time.monotonic())
        self.next_join = time.monotonic() + 30
        cloudlog.exception('Jetlink warp prime failed; retaining internal model')
      self.priming = None
    if (self.warp is None and self.priming is None and self.small_runs >= 3 and self.ready and
        self.join_allowed and self.prepare_allowed and not self.preparation_failed and time.monotonic() >= self.next_join):
      try:
        if self.preparation is None:
          if self.park_retry is not None:
            cloudlog.warning('Jetlink parked retry %d: reason=%s memory=%s', self.park_retry.attempts,
                             self.park_retry.cause, self.memory_percent)
          cloudlog.warning('Jetlink warp preparation starting after %d internal outputs', self.small_runs)
          self.preparation = WarpPreparation(*self.warp_size, use_cache=self.warp_cache_enabled,
                                            refresh_cache=self.refresh_warp_cache)
        if self.preparation.future.done():
          prepared, seconds = self.preparation.future.result()
          if getattr(self.small, 'isolated_runtime', False) and self.phase_enabled:
            # No camera borrow and no worker wakeup on the warmup thread.
            # Continue normal local inference and recheck admission every frame.
            self.priming = self.prime_pool.submit(prime_restored_warp, self.warp_size, prepared, self.warp_inputs,
                                                    self.prime_frames)
            cloudlog.warning('Jetlink warp prime started camera=%s', self.camera_frame)
          else:
            self.warp = Warp(*self.warp_size, prepared=prepared, input_buffers=self.warp_inputs)
            cloudlog.warning('Jetlink warp install input/restore/cpu seconds: %s', getattr(self.warp, 'init_timings', ()))
          cache_status = self.preparation.cache_status
          self.preparation = None
          self.refresh_warp_cache = False
          cloudlog.warning('Jetlink warp prepared in %.3fs; cache=%s', seconds, cache_status)
      except Exception as exc:
        cloudlog.exception('Jetlink warp preparation failed; retaining internal model')
        if self.preparation is not None:
          if self.preparation.cache_status == 'hit':
            self.refresh_warp_cache = True
          self.preparation.close()
          self.preparation = None
        self.error = str(exc)
        self.park_retry = None  # Compiler/install errors keep their existing failure latch.
        self.preparation_failed = True
        self.next_join = time.monotonic() + 30
    if self.connection is not None and not (self.ready and self.join_allowed):
      self.connection.close()
      self.connection = None
    if (self.warp is not None and self.client is None and self.small_runs >= 3 and
        self.ready and self.join_allowed and time.monotonic() >= self.next_join):
      try:
        if self.connection is None:
          self.connection = ClientConnection()
        if self.connection.future.done():
          self.client = self.connection.future.result()
          self.connection = None
          pin = getattr(self, 'required_sha', None) or (self.park_retry.sha if self.park_retry else None)
          if pin and self.client.spec.sha256 != pin:
            client, self.client = self.client, None
            client.close()
            raise ValueError('Jetlink peer does not match the selected driving model')
          self.spec = self.client.spec
          self.packed = np.zeros(self.spec.wire_packed_nelem, np.float32)
          fields = np.split(self.packed[:self.spec.packed_nelem], np.cumsum(self.spec.packed_sizes[:-1]))
          self.views = {name: a.reshape(shape) for (name, shape), a in zip(self.spec.packed_shapes.items(), fields, strict=True)}
          if px.V8 and self.spec.sha256 == PARALLAX_SHA:
            from openpilot.selfdrive.modeld.jetlink.noo_v8 import Navigation
            self.noo, self.primed_noo = self.primed_noo or Navigation(), None
            self.views.update(self.noo.views)
          self.prev_desire[:] = 0
          self.reset = True
      except Exception as exc:
        if self.client is not None:
          self.client.close()
          self.client = None
        self.connection = None
        self.error = str(exc)
        if self.park_retry is not None:
          self.park_retry.pause('handshake', time.monotonic())
        self.next_join = time.monotonic() + 5
    if self.client is not None:
      try:
        self.frame = (self.frame + 1) & 0xFFFFFFFF
        started = time.monotonic()
        # Same-frame CPU context only; Warp drains this submission even if
        # preparation fails, before the existing local-model fallback runs.
        def prepare():
          self._fill_navigation_inputs(inputs, prepare_only)
          if self.spec.sha256 == PARALLAX_SHA:
            pending, self.parallax_input = self.parallax_input, None
            sample = pending() if pending is not None else None
            wire = self.packed[self.spec.packed_nelem:]
            wire[:px.MOTION] = 0 if sample is None else sample
            if px.V8:
              self.noo.pack(wire, getattr(self, 'nav_metadata', None), self.noo_motion)

        if os.getenv('JETLINK_CPU_OVERLAP', '1') == '0':
          prepare()
          prepare = None
        images = self.warp(bufs, transforms, prepare=prepare,
                           output_buffer=self.client.image_buffer())
        warped = time.monotonic()
        map_options = {'nav_metadata': getattr(self, 'nav_metadata', None)} if getattr(self.client, 'deferred_nav', False) else {}
        result = self.client.infer(images, self.packed, self.frame, self.reset, source_sof=self.source_sof, **map_options)
        replied = time.monotonic()
        self.reset = False
        if 'prev_feat' in self.views:
          self.views['prev_feat'][:] = result[self.spec.output_slices['hidden_state']]
        if not self.active:
          timings = getattr(self.warp, 'timings', (0., 0., 0.))
          cloudlog.warning('Jetlink active: %s %s camera=%s prepare/submit/read/roundtrip ms %.2f/%.2f/%.2f/%.2f',
                           model_name(self.spec), self.spec.sha256, self.camera_frame, *(v*1000 for v in timings), (replied-warped)*1000)
          self.active = True
          self.error = ''
          self.next_status = 0
        # Advance the remote recurrent state and parser history for every received
        # pair, including camera-gap recovery. As in ModelState.run, a
        # prepare-only result must not be published as a driving prediction or
        # invalid cameraOdometry. The next synchronized pair resumes publication;
        # existing consumer freshness checks still detect sustained missing data.
        correction = None
        if px.V8 and self.spec.sha256 == PARALLAX_SHA:
          correction = self.noo.predict(result)
        parsed = parse_outputs(self.parser, self.spec, result)
        if correction is not None:
          parsed['_noo'] = correction
        if os.getenv('SEND_RAW_PRED'):
          parsed['raw_pred'] = result.copy()
        finished = time.monotonic()
        if finished - started > .05 and finished - self.last_slow_log >= 1:
          self.last_slow_log = finished
          cloudlog.warning('Jetlink slow frame %d: warp %.2f (prepare/submit/read %.2f/%.2f/%.2f), '
                           'roundtrip %.2f, parse %.2f ms; server gpu/queue/total %.2f/%.2f/%.2f ms',
                           self.frame, (warped-started)*1000, *(v*1000 for v in self.warp.timings),
                           (replied-warped)*1000, (finished-replied)*1000, *(v/1000 for v in self.client.timings))
        self.park_retry = None
        return None if prepare_only else parsed
      except Exception as exc:
        cloudlog.exception('Jetlink failed; restoring local model')
        self.error = str(exc)
        self.client.close()
        self.client = None
        if self.active:
          # Existing commIssue event requests disengagement even if local
          # inference recovers immediately; never silently switch under control.
          FAULT.write_text(str(time.monotonic()))
          self._reset_small()
        self.active = False
        if self.park_retry is not None:
          self.park_retry.pause('inference', time.monotonic())
        self.next_join = time.monotonic() + 5
        self.next_status = 0
    result = self.small.run(bufs, transforms, inputs, prepare_only)
    if result is not None:
      # Loading the PKL alone leaves its first execution cold (~0.8 s on C4).
      # Execute the native fallback before allowing an external-model join.
      self.small_runs += 1
    return result
