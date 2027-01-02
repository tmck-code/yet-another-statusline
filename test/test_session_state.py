'''The merged per-session state file: location, one write per render, migration.'''

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

import yas.app as app
import yas.session_state as session_state
from yas.constants import (
    LAYOUT_SCHEMA_VERSION, MIN_WIDTH, cache_dir, runtime_dir, session_state_path, sessions_dir, version_file,
)
from yas.filelock import atomic_write_text
from yas.migrate import migrate
from yas.session_state import SessionState, write_session_state

INFO = {'session_id': 's1'}


def _run_main(monkeypatch: pytest.MonkeyPatch, width: int = 200) -> None:
    monkeypatch.setattr(app, 'terminal_width', lambda: width)
    monkeypatch.setattr(app.sys, 'stdout', io.StringIO())
    monkeypatch.setattr(app.sys, 'stdin', io.StringIO(json.dumps(INFO)))
    monkeypatch.setattr(app.sys, 'argv', ['statusline_command.py'])
    app.main()


def test_state_file_lives_under_the_runtime_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
    assert session_state_path('s1') == tmp_path / 'yas' / 'sessions' / 's1.json'


@pytest.mark.parametrize('runtime', [None, '', '/nonexistent/yas-runtime', 'relative/dir'])
def test_unusable_runtime_dir_falls_back_to_sessions_dir(tmp_home, monkeypatch, runtime):
    if runtime is None:
        monkeypatch.delenv('XDG_RUNTIME_DIR')
    else:
        monkeypatch.setenv('XDG_RUNTIME_DIR', runtime)
    assert session_state_path('s1') == sessions_dir() / 's1.json'


@pytest.mark.parametrize('width', [200, 10])
def test_main_writes_the_state_file_once(tmp_home, monkeypatch, width):
    writes: list[Path] = []

    def record(path: Path, text: str) -> None:
        writes.append(path)
        atomic_write_text(path, text)

    monkeypatch.setattr(session_state, 'atomic_write_text', record)
    _run_main(monkeypatch, width)
    assert writes == [session_state_path('s1')]
    assert json.loads(writes[0].read_text())['payload'] == INFO


def test_main_carries_over_previous_cpu_samples_and_stores_timing(tmp_home, monkeypatch):
    samples = {'40': {'start': 1.0, 'cpu': 2.0, 't': 3.0}}
    write_session_state('s1', INFO, samples, 12.5)
    assert SessionState.load('s1') == SessionState(cpu_samples=samples, render_ms=12.5)
    _run_main(monkeypatch)
    state = SessionState.load('s1')
    assert state.cpu_samples == samples
    assert state.render_ms is not None and state.render_ms != 12.5


@pytest.mark.parametrize('width', [MIN_WIDTH - 1, 10])
def test_too_narrow_terminal_draws_nothing_and_keeps_previous_state(tmp_home, monkeypatch, width):
    samples = {'40': {'start': 1.0, 'cpu': 2.0, 't': 3.0}}
    write_session_state('s1', {'session_id': 's1', 'stale': True}, samples, 12.5)
    _run_main(monkeypatch, width)
    path = session_state_path('s1')
    assert app.sys.stdout.getvalue() == ''
    assert json.loads(path.read_text()) == {'payload': INFO, 'cpu_samples': samples, 'render_ms': 12.5}
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_main_swallows_an_unwritable_state_file(tmp_home, monkeypatch):
    def fail(*_a: object) -> None:
        raise OSError

    monkeypatch.setattr(session_state, 'atomic_write_text', fail)
    _run_main(monkeypatch)


@pytest.mark.parametrize('text', ['not json', '[]', '{"cpu_samples": 1, "render_ms": "x"}'])
def test_malformed_state_file_loads_as_empty(tmp_home, text):
    atomic_write_text(session_state_path('s1'), text)
    assert SessionState.load('s1') == SessionState()


def test_atomic_write_leaves_no_temp_file(tmp_path):
    target = tmp_path / 'x.json'
    atomic_write_text(target, 'one')
    atomic_write_text(target, 'two')
    assert [p.name for p in tmp_path.iterdir()] == ['x.json']
    assert target.read_text() == 'two'


def test_atomic_write_removes_the_temp_file_when_replace_fails(tmp_path):
    target = tmp_path / 'x.json'
    target.mkdir()
    with pytest.raises(OSError):
        atomic_write_text(target, 'one')
    assert [p.name for p in tmp_path.iterdir()] == ['x.json']


def test_migrate_removes_the_split_files_and_keeps_state_files(tmp_home):
    stale = [
        cache_dir() / 'shell-cpu.s1.json',
        runtime_dir() / 'render.log',
        sessions_dir() / 'old.json',
    ]
    kept = [
        cache_dir() / 'transcripts.s1.json',
        runtime_dir() / 'tokens.log',
        sessions_dir() / 'new.json',
    ]
    for path in stale + kept:
        atomic_write_text(path, json.dumps({'session_id': 's1'}))
    atomic_write_text(kept[-1], json.dumps({'payload': INFO}))
    assert migrate() is True
    assert [p for p in stale if p.exists()] == []
    assert [p for p in kept if not p.exists()] == []
    assert json.loads(version_file().read_text())['schema_version'] == LAYOUT_SCHEMA_VERSION


@pytest.mark.parametrize(('text', 'migrated'), [
    ('{"schema_version": 1}', False),
    ('{"schema_version": 2}', True),
    ('garbage', False),
])
def test_is_migrated_compares_the_schema_version(tmp_home, text, migrated):
    atomic_write_text(version_file(), text)
    assert app.is_migrated() is migrated
