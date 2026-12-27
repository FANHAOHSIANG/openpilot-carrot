"""Local-only pairing for the SR navigation observer. Keep keys out of shared storage and parameters."""
import os
import json
import time
from pathlib import Path
import secrets
import tempfile

KEY_FILE = Path('/data/carrot/private/sr110.key')


def rotate(path=KEY_FILE):
  path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
  key = secrets.token_bytes(16)
  replace(path, key)
  return key.hex().upper()


def replace(path, key):
  path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
  with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
    tmp = Path(f.name)
    try:
      f.write(key)
      f.flush()
      os.fsync(f.fileno())
      tmp.replace(path)
    finally:
      tmp.unlink(missing_ok=True)


PENDING = Path('/dev/shm/carrot-sr111/request')


def pending(path=PENDING):
  try:
    obj = json.loads(path.read_bytes())
    if 0 < obj['until'] - time.monotonic() <= 60 and len(obj['id']) == 32 and len(obj['code']) == 8:
      return obj
  except (OSError, ValueError, TypeError, KeyError):
    pass
  return None


def decide(request, allow, path=PENDING):
  if request and pending(path) == request:
    replace(path.with_name('answer'), (request['id'] + ('/yes' if allow else '/no')).encode())
