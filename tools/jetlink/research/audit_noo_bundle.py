"""Inspect the published v8 bundle as data. Never extract or execute its contents."""
from pathlib import Path
import hashlib
import json
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[3]
RELEASE = ROOT / 'openpilot/selfdrive/modeld/model_catalog/noo-release.json'


def audit(path):
  pin = json.loads(RELEASE.read_text())['bundle']
  if path.stat().st_size != pin['size']:
    raise ValueError('Wrong NOO release size')
  with path.open('rb') as f:
    if hashlib.file_digest(f, 'sha256').hexdigest() != pin['sha256']:
      raise ValueError('Wrong NOO release SHA-256')
    f.seek(0)
    models = []
    with tarfile.open(fileobj=f, mode='r:gz') as archive:
      for item in archive:
        name = Path(item.name)
        if item.isfile() and name.suffix.lower() in ('.plan', '.onnx', '.mlmodel', '.pt', '.safetensors', '.npz'):
          with archive.extractfile(item) as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
          models.append({'name': name.name, 'sha256': digest, 'bytes': item.size})
    return models


if __name__ == '__main__':
  print(json.dumps(audit(Path(sys.argv[1])), indent=2))
