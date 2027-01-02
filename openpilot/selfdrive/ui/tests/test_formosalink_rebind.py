"""A device that its account has let go: a new identity on request, and nothing of the old account gets to the new one."""
import json
import threading
from types import SimpleNamespace as NS

import pytest

pytest.importorskip('cryptography')
from openpilot.sunnypilot.formosalink import agent, identity, pairing
from openpilot.sunnypilot.formosalink.protocol import fingerprint


class Server:
  """Answers as formosalink/server/store.py does."""
  def __init__(self, monkeypatch):
    self.devices, self.seen = {}, []
    monkeypatch.setattr(pairing.requests, 'post', self.post)

  def post(self, url, json, timeout):
    kind, device = url.rsplit('/', 1)[1], json['device_id']
    self.seen.append((kind, device))
    row, status = None, 200
    if kind == 'status':
      row, status = ({'state': self.devices[device]}, 200) if device in self.devices else (None, 403)
    elif self.devices.get(device) == 'revoked':
      status = 400
    else:
      self.devices.setdefault(device, 'pending')
      row = {'state': self.devices[device], 'fingerprint': fingerprint(json['payload']['public_key'])}
      if row['state'] == 'pending':
        row.update(pair_code='A' * 12, expires_at=pairing.time.time() + 600)
    def check():
      if status != 200:
        raise OSError(status)
    return NS(status_code=status, content=b'{}', raise_for_status=check, json=lambda: row)


def device(folder):
  return identity.read(folder)[0]['device_id']


def test_a_released_device_can_be_bound_again_when_somebody_wants_it(monkeypatch, tmp_path):
  server = Server(monkeypatch)
  assert pairing.request_pairing(tmp_path)['state'] == 'pending'
  first = device(tmp_path)
  server.devices[first] = 'revoked'
  assert pairing.request_pairing(tmp_path) == {'state': 'revoked', 'url': None} and device(tmp_path) == first  # not by itself
  again = pairing.pair_again(tmp_path)
  assert again['state'] == 'pending' and again['url'].startswith(pairing.DEFAULT_ORIGIN + '/#pair=') and device(tmp_path) != first


@pytest.mark.parametrize('state', ['paired', 'pending'])
def test_a_device_that_belongs_to_somebody_keeps_its_identity(monkeypatch, tmp_path, state):
  server = Server(monkeypatch)
  pairing.request_pairing(tmp_path)
  first = device(tmp_path)
  server.devices[first] = state
  with pytest.raises(ValueError):
    pairing.pair_again(tmp_path)
  assert device(tmp_path) == first


def test_the_files_of_the_old_account_are_put_away(tmp_path):
  identity.create(tmp_path, pairing.DEFAULT_ORIGIN)
  assert identity.claim(tmp_path) is False
  for name in identity.PERSONAL:
    if name == 'guard':
      (tmp_path / name).mkdir()
      (tmp_path / name / 'clip').write_text('old')
    else:
      (tmp_path / name).write_text('old')
  (tmp_path / 'bridge-history.sqlite3').write_text('battery')
  assert identity.claim(tmp_path) is False and (tmp_path / 'trips.json').exists()  # the same account after every start
  identity.replace_revoked(tmp_path)
  assert identity.claim(tmp_path) is True
  assert not any((tmp_path / name).exists() for name in identity.PERSONAL)
  assert (tmp_path / 'previous/trips.json').read_text() == 'old' and (tmp_path / 'previous/guard/clip').read_text() == 'old'
  assert (tmp_path / 'bridge-history.sqlite3').exists() and identity.claim(tmp_path) is False


def test_also_when_the_old_version_never_said_whose_they_are(tmp_path):
  identity.create(tmp_path, pairing.DEFAULT_ORIGIN)
  (tmp_path / 'remote_move.json').write_text('old')
  identity.replace_revoked(tmp_path)  # before the agent of this version ever ran
  agent.prepare(tmp_path)
  assert not (tmp_path / 'remote_move.json').exists() and json.loads((tmp_path / 'owner.json').read_text())['device_id'] == device(tmp_path)


def test_the_agent_starts_anew_with_another_identity_only(tmp_path):
  stop, done = threading.Event(), []
  agent.prepare(tmp_path)  # nobody has paired
  watch = lambda: threading.Thread(target=agent.follow_identity, args=(tmp_path, stop, lambda: done.append(1), .01))  # noqa: E731
  first = watch()
  first.start()
  identity.create(tmp_path, pairing.DEFAULT_ORIGIN)
  first.join(.3)
  assert first.is_alive() and not done  # the first pairing is not another one
  identity.replace_revoked(tmp_path)
  first.join(3)
  assert done == [1]
