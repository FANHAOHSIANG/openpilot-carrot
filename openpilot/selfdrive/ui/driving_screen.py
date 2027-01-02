"""Sample the already composed onroad screen only while a web viewer is present."""
from concurrent.futures import ThreadPoolExecutor
import io
import time

from openpilot.common import driving_screen as frames


def encode_jpeg(width, height, rgba):
  from PIL import Image
  with Image.frombuffer('RGBA', (width, height), rgba, 'raw', 'RGBA', 0, 1) as source, source.convert('RGB') as image, io.BytesIO() as out:
    if image.getbbox() is None:
      return b''
    image.save(out, 'JPEG', quality=82)
    return out.getvalue()


class DrivingScreen:
  def __init__(self, root=frames.ROOT):
    self.root = root
    self.pool = self.job = None
    self.next_check = self.stamp = 0
    self.published = False

  def clear(self):
    self.stamp = 0
    if self.published:
      (self.root/'frame').unlink(missing_ok=True)
      self.published = False

  def update(self, eligible, capture):
    now = time.monotonic_ns()
    try:
      if self.stamp and not eligible():
        self.clear()
      if self.job is not None:
        if not self.job.done():
          return
        job, self.job = self.job, None
        if self.stamp and now - self.stamp < frames.MAX_AGE_NS and frames.wanted(self.root):
          self.published = frames.publish(self.root, self.stamp, job.result())
          if not self.published:
            (self.root/'frame').unlink(missing_ok=True)
      if now < self.next_check:
        return
      self.next_check = now + 400_000_000
      if not frames.wanted(self.root) or not eligible():
        self.clear()
        if self.pool is not None:
          self.pool.shutdown(wait=False)
          self.pool = None
        return
      pixels = capture(864)
      if pixels is None:
        self.clear()
        return
      if self.pool is None:
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='driving-screen')
      self.stamp = now
      self.job = self.pool.submit(encode_jpeg, *pixels)
    except (OSError, ValueError, RuntimeError):
      # Screen sharing is optional. The native UI must continue drawing.
      self.stamp = 0

  def close(self):
    if self.pool:
      self.pool.shutdown(wait=False, cancel_futures=True)
    try:
      self.clear()
    except OSError:
      pass


def capture_rgba(limit):
  import pyray as rl
  rl.rl_draw_render_batch_active()
  image = rl.load_image_from_screen()
  try:
    if image.data == rl.ffi.NULL or image.width <= 0 or image.height <= 0:
      return None
    if image.width > limit:
      rl.image_resize_nn(image, limit, max(1, round(image.height*limit/image.width)))
    rl.image_format(image, rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8)
    return image.width, image.height, bytes(rl.ffi.buffer(image.data, image.width*image.height*4))
  finally:
    rl.unload_image(image)


# Native ScreenCopy produces limited-range BT.709 NV12 after panel rotation and color correction.
NATIVE_SIZE = (536, 240)
Y_BYTES = NATIVE_SIZE[0] * NATIVE_SIZE[1]
PREVIEW_BYTES = Y_BYTES * 3 // 2


def encode_native_jpeg(raw):
  from PIL import Image
  if len(raw) != PREVIEW_BYTES:
    return b''
  half = tuple(n // 2 for n in NATIVE_SIZE)
  y = Image.frombytes('L', NATIVE_SIZE, bytes(raw[:Y_BYTES]))
  if y.getextrema()[1] <= 16:
    return b''
  cb, cr = (Image.frombytes('L', half, bytes(raw[i::2])).resize(NATIVE_SIZE, Image.Resampling.NEAREST)
            for i in (Y_BYTES, Y_BYTES + 1))
  gain = 255 / 219
  matrix = tuple(x for u, v in ((0, 1.79274), (-0.21325, -0.53291), (2.1124, 0))
                 for x in (gain, u, v, -16 * gain - 128 * (u + v)))
  with Image.merge('RGB', (y, cb, cr)) as planes, planes.convert('RGB', matrix) as rgb, io.BytesIO() as out:
    rgb.save(out, 'JPEG', quality=82)
    return out.getvalue()


class NativeDrivingScreen(DrivingScreen):
  """Only a viewer can request a copy. Never wait for a GPU fence or JPEG on the UI thread."""
  def __init__(self, poll, root=frames.ROOT):
    super().__init__(root)
    self.poll = poll
    self.buffer = None

  def _cancel(self):
    if self.buffer is not None:
      self.poll(0, None)
      self.buffer = None
    self.stamp = 0
    if self.job is not None:
      self.job.cancel()
    self.clear()

  def tick(self, eligible):
    now = time.monotonic_ns()
    try:
      if not self.stamp and now < self.next_check:
        return
      if not frames.wanted(self.root) or not eligible():
        self._cancel()
        self.next_check = now + 400_000_000
        if self.pool is not None:
          self.pool.shutdown(wait=False, cancel_futures=True)
          self.pool = None
        return
      if self.job is not None:
        if not self.job.done():
          return
        job, self.job = self.job, None
        if self.stamp and 0 <= now - self.stamp < frames.MAX_AGE_NS:
          if not frames.publish(self.root, self.stamp, job.result()):
            self.clear()
          else:
            self.published = True
      if self.buffer is None:
        if now < self.next_check:
          return
        self.stamp = now
        self.next_check = now + 400_000_000
        self.buffer = bytearray(PREVIEW_BYTES)
      if now - self.stamp >= 350_000_000:
        self._cancel()
        return
      result = self.poll(self.stamp, self.buffer)
      if result == 1:
        if self.pool is None:
          self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='modern-screen')
        self.job = self.pool.submit(encode_native_jpeg, self.buffer)
        self.buffer = None
      elif result < 0:
        self._cancel()
    except (OSError, ValueError, RuntimeError, ImportError):
      self.next_check = now + 1_000_000_000
      self.close()

  def close(self):
    try:
      self._cancel()
    except (OSError, ValueError, RuntimeError):
      pass
    super().close()
    self.pool = None
