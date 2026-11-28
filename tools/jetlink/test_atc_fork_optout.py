from openpilot.common.atc_params import filter_navigation_fork_type


def test_disabled_blocks_native_fork_and_pre_turn_requests():
  for base in ('fork left', 'fork right', 'atc left', 'atc right'):
    for suffix in ('', ' prepare', ' canceled'):
      assert filter_navigation_fork_type(base + suffix, False) == 'none'


def test_enabled_does_not_create_or_change_requests():
  for value in ('none', 'none prepare', 'straight', 'fork left', 'fork right', 'atc left', 'atc right', 'turn left', 'turn right', 'fork right canceled'):
    assert filter_navigation_fork_type(value, True) == value


def test_disabled_leaves_other_native_types_unchanged():
  for value in ('none', 'none prepare', 'straight', 'turn left', 'turn right', 'turn right prepare', 'turn left canceled'):
    assert filter_navigation_fork_type(value, False) == value
