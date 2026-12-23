"""Offline study scoring and export tests adapted from upstream 1533c5ce."""
import io
import json
import subprocess
import sys
import tarfile

import pytest

from openpilot.selfdrive.carrot.server.services.assistant_settings import DENIED_SETTINGS
from openpilot.selfdrive.carrot.server.services.params import filter_param_backup_values
from openpilot.selfdrive.modeld.steering_summary import export_summary
from tools.jetlink import build_host_bundle
from tools.jetlink.study import report, score


def row(i, flags=0):
  return (
    i,
    10**10 + i * 50_000_000,
    10**10 + i * 50_000_000 + 50_000_000,
    4.0,
    0.03,
    0.01,
    0.02,
    flags,
    *([0.0, 0.0, 0.01] * 3),
  )


def predictions():
  return [0.0, 0.0, 0.01, 0.0, 0.02, 0.029, *([0.0, 0.0, 0.02] * 3), *([0.0, 0.0, 0.029] * 3), 0.0]


@pytest.mark.parametrize('fault', ['gap', 'active', 'time', 'speed', None])
def test_score(fault):
  c = score.Comparison()
  for i in range(70):
    x = list(row(i))
    if i == 6:
      if fault == 'gap':
        continue
      if fault == 'active':
        x[7] = 16
      if fault == 'time':
        x[2] += 100_000_000
      if fault == 'speed':
        x[3] = 0.0
    c.update(tuple(x), predictions() if i == 4 else None)
  for i, values in enumerate(c.stats):
    assert values == ([1, 20000, 10000, 1000, 0, 0, 0, 0, 1] if not fault and i % 4 == 1 else [0] * 9)


def test_summary_is_allowlisted():
  d = score.Comparison()
  d.stats[0] = [1, 1, 2, 1, 1, 2, 1, 1, 0]
  item = score.document(d.stats)
  assert score.merge_summaries([item, item])['totals'][0][0] == 2
  for bad in [
    dict(item, location='x'),
    dict(item, totals=[[1] * 9] * 12),
    dict(item, totals=[]),
    dict(item, totals=[['x'] * 9] * 12),
  ]:
    with pytest.raises(ValueError):
      score.merge_summaries([bad])


@pytest.mark.parametrize("old,current,band", [(0, .012, 0), (.032, .033, 1), (.04, .025, 2), (.004, .005, 3), (-.03, .03, 0)])
def test_phase_mirror(old, current, band):
  assert score.phase(old, current) == score.phase(-old, -current) == band


def test_phase_is_causal_and_trend_uses_publication_time():
  c = score.Comparison()
  for i in range(24):
    x = list(row(i))
    x[4] = i * 0.004
    c.update(tuple(x), predictions() if i == 4 else None)
  assert c.stats[0][0] == c.stats[4][0] == 1
  assert c.stats[0][4:6] == [16000, 0]
  assert c.stats[4][4:6] == [76000, 0]
  assert sum(r[0] for r in c.stats) == 2
  with pytest.raises(ValueError):
    score.merge_summaries([dict(score.document(c.stats), schema='jetson-noo-hybrid426-trial-1')])


def test_backup_and_voice_cannot_opt_in():
  assert 'CarrotResearchMode' in DENIED_SETTINGS
  assert filter_param_backup_values({'CarrotResearchMode': 1, 'ForceOffroad': 1, 'ShowCustomBrightness': 42}) == {
    'ShowCustomBrightness': 42,
  }


def summary(n):
  rows = score.Comparison().stats
  rows[0] = [n, 2*n, 3*n, 4*n, 5*n, 6*n, 0, 0, 0]
  return json.dumps(score.document(rows))


def test_cli_pools_distinct_exports_and_rejects_duplicates(tmp_path):
  a, b = tmp_path / 'a.json', tmp_path / 'b.json'
  a.write_text(summary(1))
  b.write_text(summary(2))
  cmd = [sys.executable, report.__file__, str(a), str(b)]
  result = subprocess.run(cmd, check=True, capture_output=True, text=True)
  assert '200 entry 3 0.0000020' in result.stdout
  assert '200 all 3 0.0000020' in result.stdout
  b.write_text(summary(1))
  result = subprocess.run(cmd, capture_output=True, text=True)
  assert result.returncode != 0 and 'Duplicate summary' in result.stderr
  b.write_text('x' * 16385)
  result = subprocess.run(cmd, capture_output=True, text=True)
  assert result.returncode != 0 and '16 KiB' in result.stderr


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX ownership and file modes')
def test_read_only_summary_limits_and_symlinks(tmp_path):
  import os
  tmp_path.chmod(0o700)
  assert export_summary(tmp_path) is None
  for i in range(9):
    p = tmp_path / f'summary-{i}.json'
    p.write_text(summary(i+1))
    p.chmod(0o600)
    os.utime(p, (100+i, 100+i))
  assert export_summary(tmp_path)['totals'][0][0] == sum(range(2, 10))
  p.chmod(0o644)
  with pytest.raises(ValueError):
    export_summary(tmp_path)
  p.chmod(0o600)
  (tmp_path / 'summary-link.json').symlink_to(p)
  with pytest.raises((OSError, ValueError)):
    export_summary(tmp_path)


def test_default_bundle_has_no_study_tools():
  buf = io.BytesIO()
  with tarfile.open(fileobj=buf, mode='w') as archive:
    for name in ('tools/jetlink/study', 'tools/jetlink/study/report.py', 'tools/jetlink/server.py'):
      archive.addfile(tarfile.TarInfo(name))
  buf.seek(0)
  with tarfile.open(fileobj=buf) as source, tarfile.open(fileobj=io.BytesIO(), mode='w') as target:
    build_host_bundle.export_members(source, target)
    assert [m.name for m in target.members] == ['tools/jetlink/server.py']
