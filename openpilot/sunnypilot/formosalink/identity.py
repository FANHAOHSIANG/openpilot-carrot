import base64
import json
import os
import shutil
import uuid
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from openpilot.sunnypilot.formosalink.protocol import public_key_text
from openpilot.sunnypilot.formosalink.service_policy import self_hosted_origin as validate_origin


def default_directory():
  return Path(os.environ.get("FORMOSALINK_STATE_DIR", "/data/formosalink"))


# What belongs to the account of an identity and must never get to the next one: trips, parking places, clips, the PIN for moving, consents
PERSONAL = ("trips.json", "portal.json", "guard", "remote_move.json", "training-consent.json", "training-uploads.json", "training-upload-status.json",
            "setting-receipts.json", "fleet.json")
OWNER = "owner.json"       # whose the files above are
PREVIOUS = "previous"      # where those of the account before are kept, on the device only


def _fresh(origin):
  private = Ed25519PrivateKey.generate()
  raw = private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
  return {"device_id": str(uuid.uuid4()), "origin": origin, "private_key": base64.b64encode(raw).decode()}


def _replace(path, value):
  temporary = path.with_suffix(".tmp")
  with open(temporary, "w", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as file:
    json.dump(value, file)
    file.flush()
    os.fsync(file.fileno())
  os.replace(temporary, path)


def _owner(directory):
  try:
    return json.loads((directory / OWNER).read_text(encoding="utf-8"))["device_id"]
  except (OSError, ValueError, KeyError, TypeError):
    return None


def replace_revoked(directory):
  """A new identity in place of one that its account has let go, the server never takes that one again. Only call it when the server says so and
  somebody at the device wants it. The running agent notices and starts anew, which puts the files of the old account away, see claim()."""
  directory = Path(directory)
  old = read(directory)[0]
  if _owner(directory) is None:
    _replace(directory / OWNER, {"device_id": old["device_id"]})
  _replace(directory / "identity.json", _fresh(old["origin"]))
  return read(directory)


def claim(directory):
  """Before the agent reads any file: those of another identity are put away. Returns whether there were any."""
  directory = Path(directory)
  device = read(directory)[0]["device_id"]
  owner = _owner(directory)
  if owner == device:
    return False
  if owner is not None:
    previous = directory / PREVIOUS
    shutil.rmtree(previous, ignore_errors=True)
    previous.mkdir(mode=0o700, exist_ok=True)
    for name in PERSONAL:
      if (directory / name).exists():
        os.replace(directory / name, previous / name)
  _replace(directory / OWNER, {"device_id": device})
  return owner is not None


def create(directory, origin):
  directory = Path(directory)
  origin = validate_origin(origin)
  directory.mkdir(parents=True, exist_ok=True, mode=0o700)
  value = _fresh(origin)
  path = directory / "identity.json"
  # Never replace a registered identity implicitly.
  with path.open("x", encoding="utf-8") as file:
    os.chmod(path, 0o600)
    json.dump(value, file)
  return read(directory)


def read(directory):
  value = json.loads((Path(directory) / "identity.json").read_text(encoding="utf-8"))
  value["origin"] = validate_origin(value["origin"])
  uuid.UUID(value["device_id"])
  private = Ed25519PrivateKey.from_private_bytes(base64.b64decode(value["private_key"], validate=True))
  return value, private, public_key_text(private)
