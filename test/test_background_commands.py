"""Background shell commands: related claude processes, in-flight fold, and the ` +N` suffix."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import yas.layout as layout
import yas.renderer as renderer_mod
from yas.app import save_cpu_samples
from yas.constants import ELLIPSIS
from yas.info import bash_inflight
from yas.info import shell_commands as sc
from yas.info.parsecache import TranscriptCache
from yas.info.shell_commands import AgentUsage, ProcEntry, RunningShellCommands
from yas.render.text import _visible_width
from helper import strip_ansi

NOW = 100_000.0
CFG_AVG = SimpleNamespace(cpu='average')
SESSION_ID = '9aad5f80-ea1b-4f5a-a752-6b7cf3e2dcd7'
OWN_CLAUDE = 10
RELATED_CLAUDE = 50
MAKE_DEV = 'make dev GPU=1 > log 2>&1'


def wrapper(cmd: str) -> str:
    q = cmd.replace("'", "'\"'\"'")
    return (
        f"/bin/bash -c source /home/u/.claude/shell-snapshots/snapshot-bash-1-abc.sh 2>/dev/null "
        f"|| true && shopt -u extglob && eval '{q}' < /dev/null && pwd -P >| /tmp/x-cwd"
    )


def pe(pid, ppid, argv='x', cpu=0.0, elapsed=100.0, rss=10, start_ticks=None):
    return ProcEntry(
        pid=pid, ppid=ppid, rss_kb=rss, cpu_s=cpu, elapsed_s=elapsed, argv=argv, start_ticks=start_ticks,
    )


def two_claude_table(*extra, related_ticks=None):
    return [
        pe(1, 0, 'init'),
        pe(OWN_CLAUDE, 1, '/usr/bin/claude bg-spare'),
        pe(20, OWN_CLAUDE, 'node statusline'),
        pe(30, 20, 'python statusline.py'),
        pe(40, OWN_CLAUDE, wrapper('git commit -m x'), elapsed=100),
        pe(RELATED_CLAUDE, 1, 'claude', start_ticks=related_ticks),
        pe(60, RELATED_CLAUDE, wrapper(MAKE_DEV), elapsed=54_000),
        pe(61, 60, 'python3 ops/scripts/log-viewer.py', cpu=27.0, elapsed=54_000),
        *extra,
    ]


def write_session_file(home: Path, pid: int, **fields) -> None:
    sessions = home / '.claude' / 'sessions'
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / f'{pid}.json').write_text(json.dumps({'pid': pid, **fields}))


def related_file(home: Path, **fields) -> None:
    write_session_file(home, RELATED_CLAUDE, **{
        'sessionId': '9b41da5b-4e8d-46ff-b7fc-9d90b1b4ee64', 'kind': 'interactive',
        'parkedJobId': SESSION_ID[:8], 'procStart': '8927', **fields,
    })


def transcript(tmp_path: Path, *commands: str) -> str:
    path = tmp_path / 's.jsonl'
    lines = [
        json.dumps({
            'type': 'assistant', 'timestamp': '2026-12-18T00:00:00.000Z',
            'message': {'role': 'assistant', 'content': [{
                'type': 'tool_use', 'id': f'toolu_{n}', 'name': 'Bash',
                'input': {'command': cmd, 'run_in_background': True},
            }]},
        })
        for n, cmd in enumerate(commands)
    ]
    path.write_text('\n'.join(lines) + '\n')
    return str(path)


def run(table, transcript_path, session=SESSION_ID, session_inflight=None):
    return RunningShellCommands.from_session(
        session, transcript_path, CFG_AVG, now=NOW, table=table, self_pid=30,
        session_inflight=session_inflight,
    )


# --- Related claude processes ---------------------------------------------------

def test_related_process_shell_with_inflight_entry_is_counted(tmp_home, tmp_path):
    related_file(tmp_home)
    got = run(two_claude_table(), transcript(tmp_path, MAKE_DEV))
    usage = AgentUsage.of(got.commands)
    assert got.count == 2
    # The transcript call is background (own line); the related process's call is foreground.
    assert usage.command_count == 1
    assert usage.command == 'git commit -m x'
    assert usage.elapsed_s == 54_000


def test_related_process_shell_matches_a_subagent_inflight_call(tmp_home, tmp_path):
    related_file(tmp_home)
    got = run(two_claude_table(), transcript(tmp_path), session_inflight=lambda: {MAKE_DEV})
    assert got.count == 2


def test_related_process_shell_without_inflight_entry_is_hidden(tmp_home, tmp_path):
    related_file(tmp_home)
    table = two_claude_table(pe(70, RELATED_CLAUDE, wrapper('rm -rf other-session-thing'), elapsed=900))
    got = run(table, transcript(tmp_path, MAKE_DEV))
    assert {c.command for c in got.commands} == {'git commit -m x', MAKE_DEV}


@pytest.mark.parametrize('case', ['no_dir', 'malformed', 'not_object', 'dead_pid', 'pid_reused', 'other_job'])
def test_unrelated_or_broken_session_file_keeps_single_ancestor(case, tmp_home, tmp_path):
    table = two_claude_table(related_ticks=8927 if case == 'pid_reused' else None)
    if case == 'malformed':
        (tmp_home / '.claude' / 'sessions').mkdir(parents=True)
        (tmp_home / '.claude' / 'sessions' / f'{RELATED_CLAUDE}.json').write_text('{"parkedJobId": "9aad5f80" oops')
    elif case == 'not_object':
        (tmp_home / '.claude' / 'sessions').mkdir(parents=True)
        (tmp_home / '.claude' / 'sessions' / f'{RELATED_CLAUDE}.json').write_text('["9aad5f80"]')
    elif case == 'dead_pid':
        # The file is named for a pid that is not in the process table; the live one has none.
        write_session_file(tmp_home, 999, parkedJobId=SESSION_ID[:8], procStart='8927')
    elif case == 'pid_reused':
        related_file(tmp_home, procStart='1234')  # live process started at tick 8927
    elif case == 'other_job':
        related_file(tmp_home, parkedJobId='deadbeef')
    got = run(table, transcript(tmp_path, MAKE_DEV))
    assert [c.command for c in got.commands] == ['git commit -m x']


def test_matching_procstart_is_accepted(tmp_home, tmp_path):
    related_file(tmp_home, procStart='8927')
    got = run(two_claude_table(related_ticks=8927), transcript(tmp_path, MAKE_DEV))
    assert got.count == 2


def test_non_claude_process_with_matching_file_is_ignored(tmp_home, tmp_path):
    related_file(tmp_home)
    table = [e if e.pid != RELATED_CLAUDE else pe(RELATED_CLAUDE, 1, 'python reused.py') for e in two_claude_table()]
    assert run(table, transcript(tmp_path, MAKE_DEV)).count == 1


def test_own_ancestor_session_file_is_not_a_related_process(tmp_home, tmp_path):
    write_session_file(tmp_home, OWN_CLAUDE, sessionId=SESSION_ID, kind='bg', jobId=SESSION_ID[:8])
    table = two_claude_table()
    assert sc.related_claude_pids(SESSION_ID, OWN_CLAUDE, {e.pid: e for e in table}) == []


def test_session_file_in_fixture_env(tmp_path, monkeypatch):
    fixture = tmp_path / 'fx.json'
    fixture.write_text(json.dumps({
        'self_pid': 30, 'processes': [pe(1, 0, 'init').__dict__],
        'session_files': {'50': {'jobId': SESSION_ID[:8]}},
    }))
    monkeypatch.setenv(sc.FIXTURE_ENV, str(fixture))
    assert sc.read_session_file(50, b'x') == {'jobId': SESSION_ID[:8]}
    assert sc.read_session_file(51, b'x') is None


def test_cpu_samples_of_two_claude_processes_do_not_collide(tmp_home, tmp_path):
    related_file(tmp_home)
    cfg = SimpleNamespace(cpu='current')
    path = transcript(tmp_path, MAKE_DEV)
    for now in (NOW, NOW + 10):
        got = RunningShellCommands.from_session(
            SESSION_ID, path, cfg, now=now, table=two_claude_table(), self_pid=30,
        )
        save_cpu_samples(SESSION_ID, got.cpu_samples)
    assert got.count == 2
    sample = json.loads(sc.shell_cpu_cache_path(SESSION_ID).read_text())
    assert set(sample) == {'40', '61'}


# --- In-flight fold ---------------------------------------------------------------

def line(**d) -> bytes:
    return json.dumps(d).encode()


def bash_use(tool_id: str, command: str = 'make dev') -> bytes:
    return line(
        type='assistant', timestamp='2026-12-18T14:00:00.000Z',
        message={'role': 'assistant', 'content': [{
            'type': 'tool_use', 'id': tool_id, 'name': 'Bash',
            'input': {'command': command, 'run_in_background': True},
        }]},
    )


def bg_result(tool_id: str, task_id: str) -> bytes:
    return line(
        type='user', message={'role': 'user', 'content': [{
            'tool_use_id': tool_id, 'type': 'tool_result',
            'content': f'Command running in background with ID: {task_id}.',
        }]},
        toolUseResult={'stdout': '', 'backgroundTaskId': task_id},
    )


def notification(kind: str, tool_id: str, task_id: str) -> bytes:
    body = (
        f'<task-notification>\n<task-id>{task_id}</task-id>\n<tool-use-id>{tool_id}</tool-use-id>\n'
        f'<output-file>/tmp/claude-1000/-home-u-proj/sess/tasks/{task_id}.output</output-file>\n'
        '<status>completed</status>\n</task-notification>'
    )
    if kind == 'queue-operation':
        return line(type='queue-operation', operation='enqueue', timestamp='2026-12-18T14:47:01.781Z', content=body)
    if kind == 'attachment':
        return line(type='attachment', attachment={'type': 'queued_command', 'prompt': body})
    return line(type='user', message={'role': 'user', 'content': body})


def stop_use(name: str, key: str, task_id: str) -> bytes:
    return line(
        type='assistant', timestamp='2026-12-18T14:50:00.000Z',
        message={'role': 'assistant', 'content': [{
            'type': 'tool_use', 'id': 'toolu_stop', 'name': name, 'input': {key: task_id},
            'caller': {'type': 'direct'},
        }]},
    )


def folded(*lines: bytes) -> tuple[tuple[str, float], ...]:
    state = sc._flight_fold(sc._flight_init(), list(lines))
    return bash_inflight.inflight(state['calls'])


def test_running_background_call_stays_in_flight():
    assert [c for c, _ in folded(bash_use('toolu_A'), bg_result('toolu_A', 'bgA'))] == ['make dev']


@pytest.mark.parametrize('kind', ['user', 'queue-operation', 'attachment'])
def test_task_notification_clears_background_call(kind):
    assert folded(bash_use('toolu_A'), bg_result('toolu_A', 'bgA'), notification(kind, 'toolu_A', 'bgA')) == ()


@pytest.mark.parametrize(('name', 'key'), [('TaskStop', 'task_id'), ('KillShell', 'shell_id')])
def test_stop_call_clears_background_call(name, key):
    assert folded(bash_use('toolu_A'), bg_result('toolu_A', 'bgA'), stop_use(name, key, 'bgA')) == ()


def test_stop_and_notification_leave_other_background_calls():
    got = folded(
        bash_use('toolu_A', 'one'), bg_result('toolu_A', 'bgA'),
        bash_use('toolu_B', 'two'), bg_result('toolu_B', 'bgB'),
        notification('queue-operation', 'toolu_A', 'bgA'),
    )
    assert [c for c, _ in got] == ['two']


def test_old_cached_flight_state_is_rebuilt(tmp_path, tmp_home):
    path = tmp_path / 't.jsonl'
    lines = [bash_use('toolu_A'), bg_result('toolu_A', 'bgA'), notification('queue-operation', 'toolu_A', 'bgA')]
    path.write_bytes(b'\n'.join(lines) + b'\n')
    st = path.stat()

    def old_fold(state, raw_lines):
        for raw in raw_lines:
            if b'"Bash"' in raw or b'tool_use_id' in raw:  # the pre-fix filter
                bash_inflight.fold_line(state['calls'], raw.decode())
        return state

    cache = TranscriptCache('s')
    stale = sc.fold_file(cache, str(path), st, 'shellflight', '', sc._flight_init, old_fold, 0)
    assert len(stale['calls']) == 1  # the notification never reached the fold
    assert sc.main_inflight(str(path), cache) == ()


# --- ` +N` stays visible --------------------------------------------------------

LONG_COMMAND = 'docker exec -i --user 1000:1000 -e HOME=/tmp -e TEST_DATABASE_URL=' + 'x' * 450
WIDTH = 150


def activity_sub(count: int):
    usage = AgentUsage(cpu_percent=1.0, rss_kb=1024, elapsed_s=5.0, command=LONG_COMMAND, command_count=count)
    sub = renderer_mod.RunningSubagent(
        agent_type='general-purpose', description='desc', billed_in=1, output=1,
        first_timestamp=NOW - 60, last_activity=('tool_use', 'Bash', {'command': LONG_COMMAND}), mtime=NOW,
    )
    return layout._activity_row(sub, usage)


def render_sites(sub):
    r = renderer_mod.Renderer()
    tree = r.subagent_row(sub, WIDTH, twoline=True, tree_single=True, tree_prefix='├ ', tree_desc_col=40)
    two = r.subagent_row(sub, WIDTH, twoline=True).split('\n')
    one = r.subagent_row(sub, WIDTH, twoline=False)
    return {'tree': tree, 'two-line first': two[0], 'two-line second': two[1], 'one-line': one}


def test_count_suffix_survives_truncation_in_every_site():
    shown = 0
    for site, row in render_sites(activity_sub(2)).items():
        plain = strip_ansi(row)
        assert _visible_width(row) == WIDTH, site
        if 'Bash[' not in plain:
            continue
        shown += 1
        assert plain.rstrip().endswith(f'{ELLIPSIS}] +1'), site
    assert shown >= 3


def test_single_command_truncation_is_unchanged():
    for site, row in render_sites(activity_sub(1)).items():
        plain = strip_ansi(row)
        assert _visible_width(row) == WIDTH, site
        if 'Bash[' in plain:
            assert plain.rstrip().endswith(ELLIPSIS), site
            assert '] +' not in plain


def test_fit_activity_keeps_bracket_and_suffix():
    got = renderer_mod.fit_activity('X Bash[' + 'a' * 100 + '] +3', ' +3', 30)
    assert got == 'X Bash[' + 'a' * 18 + ELLIPSIS + '] +3'
    assert len(got) == 30


def test_fit_activity_without_suffix_is_plain_cut():
    assert renderer_mod.fit_activity('a' * 50, '', 10) == 'a' * 9 + ELLIPSIS
