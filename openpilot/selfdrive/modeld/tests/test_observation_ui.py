from types import SimpleNamespace

import pytest

from openpilot.common import sunny_models as models
from openpilot.selfdrive.ui.lib import model_choices as ui


@pytest.fixture
def choices(tmp_path, monkeypatch):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  return ui.ModelChoices(SimpleNamespace(get_bool=lambda k: k == 'IsOffroad'))


def test_external_change_during_confirmation(choices):
  expected = choices.current['primary']
  models.choose('primary', 'internal', lambda: True)
  choices.choose('primary', 'auto', expected=expected)
  assert not choices.busy and choices.current['primary'] == models.selection()['primary'] == 'internal'
  assert '重選' in choices.message


def test_refresh_visible_menu_without_catalog_reads_per_frame(choices, monkeypatch):
  monkeypatch.setattr(models, 'model_items', lambda: pytest.fail('rebuilt catalog'))
  models.choose('primary', 'internal', lambda: True)
  choices.next_refresh = 0.
  assert choices.label('primary') == '只用內建 GPU'
  monkeypatch.setattr(models, 'selection', lambda: pytest.fail('read preferences inside refresh window'))
  assert choices.label('small') == 'CD210'
  choices.language = lambda: 'en'
  assert choices.label('primary') == 'Internal GPU only'


def test_missing_optional_manifest_does_not_crash_device_settings(choices, monkeypatch):
  def missing():
    raise FileNotFoundError()

  monkeypatch.setattr(models, 'model_items', missing)
  selector = ui.ModelChoices(choices.params)
  assert not selector.enabled()
  assert selector.label('small') == ''
  selector.choose('small', 'cd210')
  assert not selector.busy and not models.prefs()


def test_confirm_after_departure_does_not_start_download(choices, monkeypatch):
  expected = choices.current['small']
  monkeypatch.setattr(choices.params, 'get_bool', lambda key: key == 'IsOnroad')
  monkeypatch.setattr(ui.threading, 'Thread', lambda **_kw: pytest.fail('unexpected worker'))
  choices.choose('small', 'rebel', expected=expected)
  assert not choices.busy and not models.prefs()


def test_worker_refreshes_committed_preference(choices, monkeypatch):
  monkeypatch.setattr(ui.threading, 'Thread', lambda target, **_kw: SimpleNamespace(start=target))
  choices.choose('primary', 'internal', expected='auto')
  assert not choices.busy and choices.current['primary'] == models.selection()['primary'] == 'internal'
  assert '下次開機' in choices.message
