"""Report actual per-file transfer progress to optional model-selector clients."""
import errno
import hashlib
from pathlib import Path
import shutil


def reserve_space(directory, pending):
  # Keep clear of the device startup free-space floor even on a large volume.
  usage = shutil.disk_usage(directory)
  if usage.free - pending < usage.total // 50 + (256 << 20):
    raise OSError(errno.ENOSPC, 'Insufficient storage for model observer')


def notify(progress, phase, name, received=0, total=None):
  if progress is not None:
    progress(phase, name, received, total)


def copy_download(src, dst, offroad, limit, name, progress, size=None):
  if size is None:
    header = str(src.headers.get('Content-Length', ''))
    if header.isascii() and header.isdecimal() and len(header) <= 15:
      size = int(header)
  if size is not None and not 0 < size <= limit:
    raise ValueError('Invalid model download size')
  folder = Path(dst.name).parent
  reserve_space(folder, size or 0)
  hasher = hashlib.sha256()
  received = 0
  notify(progress, 'downloading', name, received, size)
  while block := src.read(1 << 20):
    if not offroad() or received + len(block) > limit:
      raise ValueError('Model download interrupted')
    reserve_space(folder, len(block))
    dst.write(block)
    hasher.update(block)
    received += len(block)
    notify(progress, 'downloading', name, received, size)
  if size is not None and received != size:
    raise ValueError('Incomplete model download')
  notify(progress, 'verifying', name, received, size)
  return hasher.hexdigest()
