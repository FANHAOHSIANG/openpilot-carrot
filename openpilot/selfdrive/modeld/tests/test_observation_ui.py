from types import SimpleNamespace

import pytest

from openpilot.common import sunny_models as models
from openpilot.selfdrive.ui.lib import model_choices as ui


@pytest.fixture
def choices(tmp_path, monkeypatch):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  monkeypatch.setattr(models, 'STATUS', tmp_path / 'live.json')
  return ui.ModelChoices(SimpleNamespace(get_bool=lambda k: k == 'IsOffroad'))


def test_external_change_during_confirmation(choices):
  expected = choices.current.copy()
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
  assert choices.label('small') == 'Carrot built-in (Cheddar)'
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
  expected = choices.current.copy()
  monkeypatch.setattr(choices.params, 'get_bool', lambda key: key == 'IsOnroad')
  monkeypatch.setattr(ui.threading, 'Thread', lambda **_kw: pytest.fail('unexpected worker'))
  choices.choose('small', 'rebel', expected=expected)
  assert not choices.busy and not models.prefs()


def test_worker_refreshes_committed_preference(choices, monkeypatch):
  monkeypatch.setattr(ui.threading, 'Thread', lambda target, **_kw: SimpleNamespace(start=target))
  choices.choose('primary', 'internal', expected=choices.current.copy())
  assert not choices.busy and choices.current['primary'] == models.selection()['primary'] == 'internal'
  assert '下次開機' in choices.message


def test_drive_requires_current_profile_and_parked_state(choices, monkeypatch):
  monkeypatch.setattr(ui.threading, 'Thread', lambda **_kw: pytest.fail('unexpected worker'))
  expected = choices.current.copy()
  assert expected == {**models.selection(), 'mode': 'stock'}
  choices.choose('mode', 'drive')
  assert not choices.busy and not models.prefs()
  models.choose('primary', 'internal', lambda: True)
  choices.choose('mode', 'drive', expected=expected)
  assert '重選' in choices.message
  assert choices.current['mode'] == 'stock'
  monkeypatch.setattr(choices.params, 'get_bool', lambda key: key == 'IsOnroad')
  choices.choose('mode', 'drive', expected=choices.current.copy())
  assert not choices.busy and not models.driving_enabled()


def test_profile_change_includes_mode_in_confirmation(choices, monkeypatch):
  monkeypatch.setattr(ui.threading, 'Thread', lambda **_kw: pytest.fail('unexpected worker'))
  expected = choices.current.copy()
  monkeypatch.setattr(models, 'driving_enabled', lambda boot=False: not boot)
  choices.choose('primary', 'internal', expected=expected)
  assert '重選' in choices.message and not models.prefs()


def test_native_drive_and_restore_take_effect_on_separate_boots(choices, monkeypatch):
  monkeypatch.setattr(ui.threading, 'Thread', lambda target, **_kw: SimpleNamespace(start=target))
  monkeypatch.setattr(models.library, 'boot_id', lambda: 'first')
  models.choose('primary', 'internal', lambda: True)
  models.freeze_boot()
  choices.refresh()
  assert choices.boot_mode == choices.current['mode'] == 'stock'
  choices.choose('mode', 'drive', expected=choices.current.copy())
  assert choices.boot_mode == 'stock' and choices.current['mode'] == 'drive'
  assert models.drive_selection() is None
  monkeypatch.setattr(models.library, 'boot_id', lambda: 'second')
  models.freeze_boot()
  choices.refresh()
  assert choices.boot_mode == 'drive' and models.drive_selection()['primary'] == 'internal'
  choices.choose('primary', 'auto', expected=choices.current.copy())
  assert choices.current['primary'] == 'auto' and models.drive_selection()['primary'] == 'internal'
  choices.choose('mode', 'stock', expected=choices.current.copy())
  assert choices.boot_mode == 'drive' and choices.current['mode'] == 'stock'
  monkeypatch.setattr(models.library, 'boot_id', lambda: 'third')
  models.freeze_boot()
  choices.refresh()
  assert choices.boot_mode == 'stock' and models.drive_selection() is None


def test_catalog_failure_still_allows_restoring_stock(choices, monkeypatch):
  def missing(*_):
    raise FileNotFoundError()

  monkeypatch.setattr(ui.threading, 'Thread', lambda target, **_kw: SimpleNamespace(start=target))
  choices.choose('mode', 'drive', expected=choices.current.copy())
  assert models.driving_enabled()
  monkeypatch.setattr(models, 'model_items', missing)
  monkeypatch.setattr(models, '_selection', missing)
  selector = ui.ModelChoices(choices.params)
  assert selector.enabled('mode') and not selector.enabled('primary')
  selector.choose('mode', 'stock', expected=selector.current.copy())
  assert not models.driving_enabled() and not selector.enabled('mode')


@pytest.mark.parametrize('state,label', [('loading', '載入中'), ('running', '使用中'), ('fallback', '已回退')])
def test_live_model_is_distinct_from_boot_and_next_selection(choices, monkeypatch, state, label):
  monkeypatch.setattr(models, 'driving_enabled', lambda boot=False: boot)
  models.DriveStatus().report(state, 'rebel', 'test')
  choices.refresh()
  assert 'Carrot' in choices.label('mode')
  assert '自選' in choices.status() and label in choices.status() and 'rebel' in choices.status()
  assert 'Carrot built-in (Cheddar)' in choices.profile(choices.current)
  assert 'test' in choices.details()
  models.STATUS.unlink()
  choices.next_refresh = 0.
  assert '未回報' in choices.status() and 'rebel' not in choices.status()
