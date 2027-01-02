"""What the pairing page shows for a device that belongs to an account already."""
import queue
from types import SimpleNamespace as NS

import pytest

pytest.importorskip('cryptography')
ui = pytest.importorskip('openpilot.sunnypilot.formosalink.ui')
from openpilot.sunnypilot.formosalink import pairing
from openpilot.sunnypilot.formosalink.identity import create

SITE = pairing.DEFAULT_ORIGIN + '/'


class Params(dict):
  def get_bool(self, key):
    return self.get(key) is True

  def put_bool(self, key, value):
    self[key] = value


@pytest.fixture
def page(monkeypatch, tmp_path):
  params = Params()
  monkeypatch.setattr(ui, 'ui_state', NS(is_offroad=lambda: True, params=params))
  monkeypatch.setattr(ui, 'make_texture', lambda url: NS(url=url))
  monkeypatch.setattr(ui, 'rl', NS(set_texture_filter=lambda *a: None, unload_texture=lambda *a: None, TextureFilter=NS(TEXTURE_FILTER_POINT=0)))
  monkeypatch.setattr(ui.threading, 'Thread', lambda target, **_: NS(start=target))
  dialog = object.__new__(ui.FormosaPairingDialog)
  dialog.directory, dialog._events, dialog._generation, dialog._active, dialog._busy = tmp_path, queue.SimpleQueue(), 0, True, False
  dialog._next_poll = dialog._expires = 0.
  dialog._state, dialog._qr_texture, dialog.test_params = 'intro', None, params
  return dialog


def answer(monkeypatch, state):
  def reply(*_):
    if state is None:
      raise OSError
    return {'state': state}
  monkeypatch.setattr(ui, 'pairing_status', reply)
  monkeypatch.setattr(ui, 'request_pairing', reply)
  monkeypatch.setattr(ui, 'pair_again', lambda _: {'state': 'pending', 'url': 'new', 'expires_at': ui.time.time() + 600})


def test_a_bound_device_shows_the_way_to_the_website(page, monkeypatch, tmp_path):
  create(tmp_path, pairing.DEFAULT_ORIGIN)
  answer(monkeypatch, 'paired')
  page._request()
  page._update_state()
  assert page._state == 'paired' and page._qr_texture.url == SITE and page.test_params['FormosaLinkEnabled'] is True
  assert '#' not in SITE and '?' not in SITE  # nothing in it binds or signs in


def test_it_is_there_without_a_key_and_switches_nothing_on(page, monkeypatch, tmp_path):
  create(tmp_path, pairing.DEFAULT_ORIGIN)
  answer(monkeypatch, 'paired')
  page._worker('look')
  page._update_state()
  assert page._state == 'paired' and page._qr_texture.url == SITE and 'FormosaLinkEnabled' not in page.test_params and not page._busy


@pytest.mark.parametrize('state', ['pending', None])
def test_looking_says_nothing_about_a_device_without_an_account(page, monkeypatch, tmp_path, state):
  create(tmp_path, pairing.DEFAULT_ORIGIN)
  answer(monkeypatch, state)
  page._worker('look')
  page._update_state()
  assert page._state == 'intro' and page._qr_texture is None


def test_without_a_network_it_still_says_so_when_asked(page, monkeypatch, tmp_path):
  create(tmp_path, pairing.DEFAULT_ORIGIN)
  answer(monkeypatch, None)
  page._request()
  page._update_state()
  assert page._state == 'error' and page._qr_texture is None


def test_a_released_device_is_bound_again_only_with_the_key(page, monkeypatch, tmp_path):
  create(tmp_path, pairing.DEFAULT_ORIGIN)
  answer(monkeypatch, 'revoked')
  page.test_params[ui.REMOTE_KEY] = True
  page._worker('look')
  page._update_state()
  assert page._state == 'revoked' and page._qr_texture is None
  page._request()
  page._update_state()
  assert page._state == 'pending' and page._qr_texture.url == 'new' and page.test_params['FormosaLinkEnabled'] is True
  assert page.test_params[ui.REMOTE_KEY] is False  # the web page was allowed to the old account
