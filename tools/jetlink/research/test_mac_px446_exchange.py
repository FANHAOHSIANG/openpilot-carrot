"""C4 benchmark round trips through the real PX head. Vision, USB, Swift and timing are simulated."""
from concurrent.futures import ThreadPoolExecutor
import socket
from types import SimpleNamespace

import mac_px_app_worker as worker
from mac_px_app_worker import h
from test_mac_px_app import Relay
from test_mac_px_host import host as host, prepare
from openpilot.selfdrive.modeld.jetlink import px_mac_bench as bench
from openpilot.selfdrive.modeld.jetlink.mac_px_app import AppPX, CAP


def exchange(link, *, shared):
  client = h.JetlinkClient(link, allow_output_projection=False, deadline=10.)
  peer = client.hello()
  assert (peer.get(CAP) is True) is shared
  prepare(client, peer)
  bench.check_peer(peer, 'usb')
  parked = SimpleNamespace(get_bool=lambda name: name == 'IsOffroad')
  replies = []
  infer = client.infer

  def record(*args, **kwargs):
    row = infer(*args, **kwargs)
    replies.append(int(row[h.px.PREFIX]))
    return row

  client.infer = record
  # Do not interpret local loopback latency as a Mac or USB timing result.
  report = bench.measure(client, parked, lambda: True, sleep=lambda _: None)
  assert replies == [0] * 39 + [1] * 20 + [2] * 20 + [0, 0]
  assert (report['frames'], report['measured']) == (81, 40)
  assert report['ready_for_driving'] is False
  assert report['profile'] == 'carrot_parallax_v446_ready1'
  assert report['weights'] == 'b339df9b9a148a5cd162af8d749e124679d18f6e7848a74629746888d76ce60a'


def test_standalone_px446(host):
  link = h.MemoryLink(host)
  try:
    exchange(link, shared=False)
  finally:
    link.close()
  assert host.loaded.policy.runner.context.last_frame_id is None


def test_app_px446(host, monkeypatch, tmp_path):
  # As in MemoryLink, run with offline timing on a synthetic engine.
  session = h.MacSession
  monkeypatch.setattr(h, 'MacSession', lambda transport, engine: session(transport, engine, offline=True))
  monkeypatch.setattr(worker, 'HUD', tmp_path)
  left, right = socket.socketpair()
  with left, right, ThreadPoolExecutor(max_workers=1) as pool:
    left.settimeout(5.)
    child = pool.submit(worker.serve, host, right)
    try:
      assert worker.read_exact(left, 4) == b'P446'
      exchange(AppPX(Relay(left)), shared=True)
    finally:
      left.close()
      child.result(timeout=5)
  assert host.loaded.policy.runner.context.last_frame_id is None
