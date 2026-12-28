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


def test_private_worker_preflight_is_discarded():
  session = link.LocalSession(*graphs())
  try:
    session.warm_worker()
    assert session.warm_counts == (41, 41, 6)
    assert session.previous is None and not session.greeted and not session.selected
    assert session.policy.last_route is None
    assert all(not session.policy.turn.host_input(k).any() for k in m.HISTORY)
    with pytest.raises(link.LinkError):
      session.warm_worker()
    start(session)
    assert json.loads(session.handle(link.STATE, 3, b'')) == dict(frames=0, turn=0, curb=0, ready_for_driving=False)
    reply = session.handle(link.INFER, 4, request(session.spec, route=0))
    assert not np.frombuffer(reply, '<f4', offset=P.INFER_RESP_SIZE)[px.PREFIX:].any()
    assert json.loads(session.handle(link.STATE, 5, b'')) == dict(frames=1, turn=1, curb=0, ready_for_driving=False)
  finally:
    session.close()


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


def export_samples(folder, steps):
  rows = []
  for i, (generation, status, cmd, distance) in enumerate(steps):
    row = dict(status=status, generation=generation)
    if status != 'stopped':
      row.update(t=i/10, frame=i, command=cmd, map_valid=status == 'paired')
    rows.append(row)
    if status == 'paired':
      pixels = np.zeros((1, 1, 256, 256), np.float32)
      pixels[:, :, i, ::2] = 188
      nav = np.zeros((1, 47), np.float32)
      if cmd is not None:
        nav[0, cmd] = 1.
      nav[0, -1] = distance
      np.savez_compressed(folder / f'frame-{i:06d}.npz', nav_map=pixels, navigation=nav, k_navigation=nav+1)
  (folder / 'instructions.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
  return rows


def test_sr108_paired_replan_and_clear(tmp_path):
  g = 0xffff0000feed1234
  export_samples(tmp_path, [(1, 'paired', 20, .5), (1, 'paired', 24, 0), (1, 'paired', 10, 2.),
                            (1, 'paired', 10, 1.), (1, 'off_route', None, 0), (1, 'command_only', 15, .4),
                            (g, 'paired', 15, .4), (g, 'fix', None, 0), (g, 'paired', None, 0),
                            (g, 'arrived', None, 0), (g, 'stopped', None, 0)])
  result = link.loopback(m.pinned_spec(), sr108=tmp_path)
  assert result['frames'] == 11 and result['map_frames'] == 6 and result['no_map_frames'] == 5
  assert result['eligible_turn_frames'] == 2 and result['navigation_source'] == 'sr108'
  assert result['reconnect_checked'] and not result['heads_executed'] and result['synthetic_camera']
  assert not result['ready_for_driving'] and str(tmp_path) not in json.dumps(result)
  with pytest.raises(ValueError, match='camera'):
    link.loopback(*graphs(), sr108=tmp_path)


@pytest.mark.parametrize('bad', ['frame', 'command', 'time', 'generation', 'status', 'arrived', 'map_valid', 'missing', 'object',
                                  'pixels', 'stopped', 'nan', 'distance'])
def test_sr108_corrupt_or_stale(tmp_path, bad):
  rows = export_samples(tmp_path, [(2, 'paired', 10, .8), (2, 'paired', 15, .5)])
  frame = tmp_path / 'frame-000001.npz'
  if bad == 'missing':
    frame.unlink()
  elif bad in ('object', 'pixels', 'nan', 'distance'):
    with np.load(frame) as data:
      nav, pixels = data['navigation'], data['nav_map']
    if bad == 'object':
      pixels = np.array([{}], dtype=object)
    elif bad == 'pixels':
      pixels[0, 0, 2, 0] = 1.5
    else:
      nav[0, -1] = np.nan if bad == 'nan' else 31
    np.savez_compressed(frame, nav_map=pixels, navigation=nav)
  elif bad in ('arrived', 'stopped'):
    rows[0].update(status=bad, map_valid=False)
  else:
    rows[1].update(dict(frame={'frame': 0}, command={'command': 10}, time={'t': 0}, generation={'generation': 1},
                        status={'status': 'unknown'}, map_valid={'map_valid': False})[bad])
  (tmp_path / 'instructions.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
  with pytest.raises(ValueError):
    link.loopback(m.pinned_spec(), sr108=tmp_path)
