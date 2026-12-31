"""Local child of the 1221 JetLink App. Receives an inherited socket, never opens USB."""
import json
import os
from pathlib import Path
import socket
import struct
import sys
import time

import mac_px_host as h

CAP = "carrot_mac_px_app_v1"
HEADER = struct.Struct("<III")
HUD = Path(os.environ.get("CARROT_HUD_DIR", Path.home()/"Library/Caches/io.zoompilot.jetlink/carrot-hud"))
REQUESTS = {1:2, 3:4, 8:9, 12:13, 15:16}


class DisplayTelemetry:
  def __init__(self, base):
    self.base = base

  def read(self):
    connected = False
    try:
      with (HUD/"status.json").open("rb") as file:
        status = json.loads(file.read(4097))
      connected = status.get("connected") is True and 0 <= time.time()-status["updated_epoch"] < 3.
    except (OSError, AttributeError, ValueError, TypeError, KeyError, OverflowError):
      pass
    result = {**self.base.read(), "carrot_hud_connected":connected}
    try:
      with (HUD/"vision-work.json").open("rb") as file:
        work = json.loads(file.read(1025))
      fields = ("pid", "level", "objects", "dual", "occupancy")
      if (0 <= time.time() - work["updated_epoch"] < 2. and
          all(type(work[k]) is int and 0 <= work[k] < 2**53 for k in fields)):
        result["px_vision"] = {k:work[k] for k in fields}
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
      pass
    return result


class AppTransport:
  protocol_version = 2

  def __init__(self, sock):
    self.sock = sock

  def send(self, kind, seq, parts=(), flags=0):
    if flags or kind not in REQUESTS.values():
      raise h.LinkError("Unexpected worker response")
    if kind == h.P.Msg.HELLO_RESP:
      inner = json.loads(bytes(parts[0]))
      inner.update(carrot_hud_v1=True, carrot_navi_v1=True, carrot_mac_px_app_v1=True)
      parts = (json.dumps({"protocol":3, CAP:inner},separators=(",",":")).encode(),)
    length = sum(memoryview(part).nbytes for part in parts)
    if length > 512*1024:
      raise h.LinkError("PX response too large")
    self.sock.sendall(HEADER.pack(kind,seq,length))
    for part in parts:
      self.sock.sendall(part)

  def close(self):
    pass


def read_exact(sock, count):
  data = bytearray(count)
  view = memoryview(data)
  while view:
    n = sock.recv_into(view)
    if not n:
      raise EOFError
    view = view[n:]
  return data


def serve(host, sock):
  session = h.MacSession(AppTransport(sock),host)
  session.telemetry = DisplayTelemetry(session.telemetry)
  try:
    sock.settimeout(90.)
    sock.sendall(b"P446")
    previous = None
    while True:
      kind,seq,length = HEADER.unpack(read_exact(sock, HEADER.size))
      if kind not in REQUESTS or length > (4*1024*1024 if kind == 8 else 65536):
        raise h.LinkError("Invalid PX request")
      payload = read_exact(sock,length)
      if kind == 1:
        try:
          hello = json.loads(payload)["client"]
        except (KeyError, TypeError, ValueError, RecursionError) as e:
          raise h.LinkError("Malformed PX greeting") from e
        if not h.standard_px_only(hello, h.px, request=True) or hello.get(CAP) != h.px.WEIGHTS_SHA:
          raise h.LinkError("Unrecognized PX profile")
      elif previous is None or seq <= previous:
        raise h.LinkError("Invalid PX request sequence")
      previous = seq
      session.handle(h.Message(kind,seq,0,memoryview(payload)))
  except (EOFError, socket.timeout):
    return
  finally:
    session.close()


def main():
  if len(sys.argv) != 3:
    raise SystemExit("Expected installed model and local report path")
  with socket.socket(fileno=0) as sock:
    if sock.family != socket.AF_UNIX:
      raise RuntimeError("Local socket required")
    h.run(Path(sys.argv[1]),Path(sys.argv[2]),False,app_serve=lambda host:serve(host,sock))


if __name__ == "__main__":
  main()
