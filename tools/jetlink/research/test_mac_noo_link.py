"""Local-only JetLink tests. Neither mock graph is a navigation model."""
import json
import socket
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

import mac_noo_link as link
from mac_noo_link import P, m, px
from test_mac_noo_v8 import graphs


def request(spec, index=0, route=7, reset=True):
  image = np.zeros(spec.warped_shape, np.uint8)
  packed = m.packet(m.Navigation(), spec, index, route, 10)
  return b''.join((P.pack_infer_req(index, int(reset)), image, *px.compact_noo(memoryview(packed).cast('B'), spec)))


def start(session, seq=1):
  session.handle(link.HELLO, seq, link.encode(link.offer()))
  session.handle(link.ENGINE, seq + 1, link.encode(link.identity(session.spec)))


def test_wire_diagnostic_cannot_mark_ready():
  result = link.loopback(m.pinned_spec())
  assert result['frames'] == 9 and result['map_frames'] == 5 and result['no_map_frames'] == 4
  assert not result['heads_executed'] and not result['ready_for_driving'] and not result['usb_tested']
  assert result['measured_frames'] == 0 and result['turn_calls'] == result['curb_calls'] == 0
  assert result['reconnect_checked'] and result['inner_protocol'] == 2 and result['outer_protocol'] == 3


def test_end_to_end_with_fixture_graphs():
  previous = px.CAPABILITY, px.WIRE, px.V8
  spec, stock, turn, curb = graphs()
  report = link.loopback(spec, stock, turn, curb)
  assert report['turn_calls'] == 81 and report['curb_calls'] == 20 and report['measured_frames'] == 40
  assert report['map_frames'] == 35 and report['no_map_frames'] == 46
  assert not report['usb_tested'] and not report['ready_for_driving']
  assert all(not turn.host_input(k).any() for k in m.HISTORY)
  assert previous == (px.CAPABILITY, px.WIRE, px.V8)


def test_no_missing_graphs_or_mixed_hello():
  spec, stock, turn, _ = graphs()
  with pytest.raises(ValueError):
    link.LocalSession(spec, stock, turn)
  session = link.LocalSession(spec)
  for seq, field in enumerate((px.STANDARD_CAPABILITY, 'carrot_mac_px_app_v1', link.CAP), 1):
    obj = link.offer()
    obj['client'][field] = 'wrong'
    with pytest.raises(link.LinkError):
      session.handle(link.HELLO, seq, link.encode(obj))
    assert not session.greeted


@pytest.mark.parametrize('kind', [P.Msg.UPLOAD_CHUNK, P.Msg.UPLOAD_DONE, P.Msg.SHUTDOWN_REQ, 0x4000, 0x4001])
def test_rpc_allowlist(kind):
  session = link.LocalSession(m.pinned_spec())
  start(session)
  with pytest.raises(link.LinkError):
    session.handle(kind, 3, b'')
  assert not session.selected


def test_reject_wrong_model_and_stale_sequence():
  session = link.LocalSession(m.pinned_spec())
  start(session)
  with pytest.raises(link.LinkError):
    session.handle(link.ENGINE, 3, link.encode({**link.identity(session.spec), 'sha256': 'a'*64}))
  start(session, 4)
  with pytest.raises(link.LinkError):
    session.handle(link.STATE, 5, b'')
  assert not session.selected


@pytest.mark.parametrize('bad', ['truncated', 'flags', 'wrong_frame', 'duplicate', 'jump', 'nan', 'stale_command', 'no_map'])
def test_drop_and_reset_history(bad):
  session = link.LocalSession(*graphs())
  spec = session.spec
  try:
    start(session)
    session.handle(link.INFER, 3, request(spec))
    assert session.policy.last_route is not None
    payload = bytearray(request(spec, index=1, route=0 if bad == 'stale_command' else 7, reset=False))
    if bad == 'truncated':
      payload.pop()
    elif bad == 'flags':
      payload[4] = 128
    elif bad == 'wrong_frame':
      payload[0] = 99
    elif bad in ('duplicate', 'jump'):
      payload = request(spec, 0 if bad == 'duplicate' else 2, reset=False)
    elif bad == 'no_map':
      del payload[-65536:]
    else:
      pos = P.INFER_REQ_SIZE + spec.warped_nbytes + spec.packed_nbytes + px.COMMAND.start * 4
      payload[pos:pos+4] = np.float32(np.nan if bad == 'nan' else 1).tobytes()
    with pytest.raises((ValueError, link.LinkError)):
      session.handle(link.INFER, 4, payload)
    assert session.policy.last_route is None and session.previous is None and not session.selected
    assert all(not session.policy.turn.host_input(k).any() for k in m.HISTORY)
    with pytest.raises(link.LinkError):
      session.handle(link.INFER, 5, request(spec))
  finally:
    session.close()


def test_fixture_nan_poison_requires_fresh_hello():
  session = link.LocalSession(*graphs())
  try:
    start(session)
    session.policy.turn.session.bad = True
    with pytest.raises(ValueError):
      session.handle(link.INFER, 3, request(session.spec))
    assert not session.greeted and session.previous is None
    session.policy.turn.session.bad = False
    start(session, 4)
    data = session.handle(link.INFER, 6, request(session.spec))
    assert P.unpack_infer_resp(data)[1] == P.Status.OK
    assert not np.frombuffer(data, '<f4', offset=P.INFER_RESP_SIZE)[px.PREFIX:].any()
  finally:
    session.close()


def test_disconnect_during_frame_and_fragmented_greeting():
  session = link.LocalSession(*graphs())
  with ThreadPoolExecutor(1) as pool, link.local_pair() as (a, b):
    work = pool.submit(link.serve, b, session)
    assert link.exact(a, 4) == b'PX42'
    data = link.encode(link.offer())
    for octet in link.HEADER.pack(link.HELLO, 1, len(data)) + data:
      a.sendall(bytes([octet]))
    kind, seq, size = link.HEADER.unpack(link.exact(a, 12))
    assert (kind, seq) == (2, 1)
    assert json.loads(link.exact(a, size))[link.CAP]['replay_only']
    a.sendall(link.HEADER.pack(link.INFER, 2, 1024) + bytes(50))
    a.shutdown(socket.SHUT_WR)
    work.result(timeout=2)
    assert not session.greeted


@pytest.mark.parametrize('header', [(2, 0, 1), (2, 1, 524289), (4, 1, 1)])
def test_reject_malformed_reply(header):
  with link.local_pair() as (a, b):
    t = link.AppLink(a)
    t.send(link.HELLO, 1, (b'{}',))
    b.sendall(link.HEADER.pack(*header))
    with pytest.raises(link.LinkError):
      t.recv(timeout=.25)


def test_external_child_contract():
  with link.local_pair() as (a, b):
    child = link.subprocess.Popen([sys.executable, link.__file__, '--worker'], stdin=b)
    b.close()
    try:
      assert link.exact(a, 4) == b'PX42'
      assert link.replay(a, m.pinned_spec())['frames'] == 9
    finally:
      a.close()
      child.wait(timeout=5)
    assert child.returncode == 0


def test_numeric_reply_matches_direct_policy_across_route_changes():
  spec, stock, turn, curb = graphs()
  inputs = stock.inputs
  queues = m.make_queues(spec, inputs)
  reference = m.MacNOO(spec, stock, turn, curb)
  host = link.LocalSession(*graphs())
  nav, image = m.Navigation(), np.zeros(spec.warped_shape, np.uint8)
  try:
    start(host)
    for i in range(49):
      route, direction = (8, 10) if i < 38 else (9, 15) if i < 44 else (0, 0)
      packed = m.packet(nav, spec, i, route, direction)
      image[0, 0] = i
      wire = packed[spec.packed_nelem:]
      queues.step_into(image, packed[:spec.packed_nelem], inputs)
      output, ready = reference.run_stock(wire, inputs)
      queues.feedback(output)
      expected = reference.reply(output['outputs'].reshape(-1), wire, inputs, prepared=ready)
      data = b''.join((P.pack_infer_req(i, int(i == 0)), image, *px.compact_noo(memoryview(packed).cast('B'), spec)))
      got = host.handle(link.INFER, i+3, data)
      assert P.unpack_infer_resp(got)[:2] == (i, P.Status.OK)
      assert np.array_equal(np.frombuffer(got, '<f4', offset=P.INFER_RESP_SIZE), expected)
  finally:
    reference.close()
    host.close()
