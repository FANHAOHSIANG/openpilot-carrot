"""Local-only pairing for the SR navigation observer. Keep keys out of shared storage and parameters."""
import os
from pathlib import Path
import secrets
import tempfile

KEY_FILE = Path('/data/carrot/private/sr110.key')


def rotate(path=KEY_FILE):
  path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
  key = secrets.token_bytes(16)
  with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
    tmp = Path(f.name)
    try:
      f.write(key)
      f.flush()
      os.fsync(f.fileno())
      tmp.replace(path)
    finally:
      tmp.unlink(missing_ok=True)
  return key.hex().upper()
