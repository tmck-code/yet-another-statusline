"""Background shell commands get their own `bg` line under the agent that owns them.

Foreground commands stay on the agent row. A command line carries its own
cpu/mem/time and its live child text; the owner's row keeps the totals.
"""
import json
import re
import time
from functools import partial

import pytest

import yas.layout as layout
from helper import strip_ansi
from yas.config import AgentsConfig, Config, ResourceUsageConfig
from yas.info import SessionView
from yas.info.bash_inflight import background_texts, fold_line
from yas.info.main_activity import MainActivity
from yas.info.shell_commands import (
    AgentUsage, ProcEntry, RunningShellCommands, is_remote_work_client, mark_background,
)
from yas.render.text import _visible_width
from yas.renderer import Renderer
from yas.tokens import TickRecord, TokenLog

NOW = time.time()
BG = re.compile(r'[├└]╌ bg\[')


@pytest.fixture(autouse=True)
def pinned_clock(monkeypatch):
    'The renderer filters finished agents on the real clock, which drifts from NOW.'
    monkeypatch.setattr(time, 'time', lambda: NOW)


@pytest.fixture
def make_shell_command(make_shell_command):
    'Commands default to background here; the shared fixture defaults to foreground.'
    return partial(make_shell_command, background=True)


@pytest.fixture
def view_of(make_view, make_subagent):
    def make(subs=(), commands=(), *, cfg: Config | None = None) -> SessionView:
        return make_view(
            cfg      = cfg or Config(labels=True),
            subs     = list(subs),
            commands = tuple(commands),
            now      = NOW,
            main_activity = MainActivity(first_ts=NOW - 300, mtime=NOW - 1),
        )
    return make


@pytest.fixture
def sub(make_subagent):
    def make(agent_type: str, *, calls=(), bg=(), **kw):
        if calls:
            kw.setdefault('last_activity', ('tool_use', 'Bash', {'command': calls[0][0]}))
        s = make_subagent(agent_type, now=NOW, commands=tuple(calls), **kw)
        s.bg_commands = tuple(bg)
        return s
    return make


def _render(view: SessionView, width: int, renderer: Renderer, *, plain: bool = True) -> list[str]:
    tick = TickRecord(token_log=TokenLog(), day_cost=0.0, tok_rate=0)
    spec = layout.build_wide(view, tick, width, renderer)
    lines = layout.render_layout(spec, renderer)
    return [strip_ansi(line) for line in lines] if plain else lines


def _agent_block(lines: list[str]) -> list[str]:
    'Rows from the main row to the bottom border.'
    start = next(i for i, line in enumerate(lines) if ' main ' in line)
    return lines[start:-1]


def test_main_background_commands_get_one_line_each_under_main(view_of, make_shell_command, renderer) -> None:
    view = view_of(commands=[
        make_shell_command('make dev', elapsed=900, pid=1, live_command='node dev.mjs'),
        make_shell_command('tail -f log', elapsed=60, pid=2, live_command='tail -f log'),
    ])
    lines = _render(view, 150, renderer)
    block = _agent_block(lines)
    assert ' main ' in block[0] and 'waiting' in block[0]
    assert 'Bash[' not in block[0]
    assert [bool(BG.search(line)) for line in block] == [False, True, True]
    assert 'node dev.mjs' in block[1] and 'tail -f log' in block[2]
    assert '├╌ bg[node dev.mjs]' in block[1] and '└╌ bg[tail -f log]' in block[2]
    assert {_visible_width(line) for line in lines} == {150}


def test_command_line_has_its_own_resource_values_and_agent_row_the_totals(view_of, make_shell_command, renderer) -> None:
    view = view_of(commands=[
        make_shell_command('a', elapsed=900, pid=1, rss_kb=100 * 1024, cpu=0.0, live_command='proc-a'),
        make_shell_command('b', elapsed=60, pid=2, rss_kb=30 * 1024, cpu=0.0, live_command='proc-b'),
    ])
    block = _agent_block(_render(view, 150, renderer))
    assert '130M' in block[0] and '15:00' in block[0]
    assert '100M' in block[1] and '15:00' in block[1]
    assert '30M' in block[2] and '1:00' in block[2]


def test_command_columns_line_up_with_the_agent_row(view_of, make_shell_command, renderer) -> None:
    view = view_of(commands=[make_shell_command('a', elapsed=900, live_command='proc-a')])
    block = _agent_block(_render(view, 150, renderer))
    assert block[0].rindex(' · ') == block[1].rindex(' · ')


def test_foreground_commands_stay_on_the_row_and_count_only_foreground(view_of, make_shell_command, renderer) -> None:
    view = view_of(commands=[
        make_shell_command('fg one', background=False, elapsed=50, pid=1, live_command='cargo test'),
        make_shell_command('fg two', background=False, elapsed=40, pid=2, live_command='cargo clippy'),
        make_shell_command('bg one', background=True, elapsed=900, pid=3, live_command='sleep 99'),
    ])
    block = _agent_block(_render(view, 150, renderer))
    assert 'Bash[cargo test] +1' in block[0]
    assert 'sleep 99' not in block[0]
    assert len(block) == 2 and 'sleep 99' in block[1]


def test_foreground_only_adds_no_line(view_of, make_shell_command, renderer) -> None:
    view = view_of(commands=[make_shell_command('fg', background=False, live_command='cargo test')])
    block = _agent_block(_render(view, 150, renderer))
    assert len(block) == 1 and 'Bash[cargo test]' in block[0]
    assert '╌' not in block[0]


def test_subagent_background_command_sits_under_its_owner(view_of, sub, make_shell_command, renderer) -> None:
    parent = sub('orchestrator', agent_id='p', calls=[('sleep 20', 100)], bg=['sleep 20'], start_ago=300)
    child  = sub('explore', agent_id='c', parent_id='p', start_ago=100, last_activity=('text', 'done', {}))
    view = view_of([parent, child], [make_shell_command('sleep 20', elapsed=101, live_command='sleep 20')])
    block = _agent_block(_render(view, 150, renderer))
    rows = [line for line in block if 'orchestrator' in line or 'explore' in line or 'bg' in line]
    assert 'orchestrator' in rows[0] and '└┬─' in rows[0]  # it has a child agent
    assert 'waiting' in rows[0]
    assert '└╌ bg[sleep 20]' in rows[1]
    assert 'explore' in rows[2]
    # the run to the child passes through the line, in the column of the child's elbow
    assert rows[1].index('│', 1) == rows[2].index('└')


def test_last_background_line_closes_the_tree_when_no_child_follows(view_of, sub, make_shell_command, renderer) -> None:
    worker = sub('worker', agent_id='w', calls=[('sleep 20', 100)], bg=['sleep 20'])
    view = view_of([worker], [make_shell_command('sleep 20', elapsed=101, live_command='sleep 20')])
    block = _agent_block(_render(view, 150, renderer))
    assert '└──' in block[1] and '┬' not in block[1]
    assert '└╌ bg[' in block[2]


def test_ancestor_vertical_run_passes_through_command_lines(view_of, sub, make_shell_command, renderer) -> None:
    first  = sub('worker', agent_id='a', calls=[('sleep 20', 100)], bg=['sleep 20'], start_ago=400)
    second = sub('explore', agent_id='b', start_ago=200)
    view = view_of([first, second], [make_shell_command('sleep 20', elapsed=101, live_command='sleep 20')])
    block = _agent_block(_render(view, 150, renderer))
    owner, line = next((block[i - 1], line) for i, line in enumerate(block) if BG.search(line))
    assert '├──' in owner
    assert line.index('│', 1) == owner.index('├')


def test_background_lines_are_hidden_before_any_agent_row(view_of, sub, make_shell_command, renderer) -> None:
    subs = [sub('worker', agent_id='w', calls=[('sleep 20', 100)], bg=['sleep 20'])]
    cmds = [
        make_shell_command('sleep 20', elapsed=101, pid=1, live_command='sleep 20'),
        make_shell_command('main bg', elapsed=500, pid=2, live_command='main-bg'),
    ]
    full = _agent_block(_render(view_of(subs, cmds, cfg=Config(labels=True)), 150, renderer))
    assert sum(bool(BG.search(line)) for line in full) == 2
    cap3 = Config(labels=True, agents=AgentsConfig(tree_max_height=3))
    block = _agent_block(_render(view_of(subs, cmds, cfg=cap3), 150, renderer))
    assert len(block) == 3
    assert any('worker' in line for line in block)
    assert sum(bool(BG.search(line)) for line in block) == 1
    cap2 = Config(labels=True, agents=AgentsConfig(tree_max_height=2))
    block = _agent_block(_render(view_of(subs, cmds, cfg=cap2), 150, renderer))
    assert len(block) == 2 and any('worker' in line for line in block)
    assert not any(BG.search(line) for line in block)


def test_hidden_command_lines_do_not_leave_a_branch_glyph(view_of, sub, make_shell_command, renderer) -> None:
    subs = [sub('worker', agent_id='w', calls=[('sleep 20', 100)], bg=['sleep 20'])]
    cmds = [make_shell_command('sleep 20', elapsed=101, live_command='sleep 20')]
    cap2 = Config(labels=True, agents=AgentsConfig(tree_max_height=2))
    block = _agent_block(_render(view_of(subs, cmds, cfg=cap2), 150, renderer))
    worker = next(line for line in block if 'worker' in line)
    assert '┬' not in worker


@pytest.mark.parametrize('width', (80, 100, 120, 150, 200))
def test_every_line_keeps_the_full_width(view_of, sub, make_shell_command, renderer, width: int) -> None:
    subs = [sub('worker', agent_id='w', calls=[('sleep 20', 100)], bg=['sleep 20'])]
    cmds = [
        make_shell_command('sleep 20', elapsed=101, pid=1, live_command='sleep 20' + ' x' * 80),
        make_shell_command('main bg', elapsed=500, pid=2, live_command='main-bg'),
    ]
    lines = _render(view_of(subs, cmds), width, renderer)
    assert {_visible_width(line) for line in lines} == {width}


def test_command_lines_are_dropped_where_the_command_column_is_not_shown(view_of, sub, make_shell_command, renderer) -> None:
    subs = [
        sub('worker', agent_id='w', calls=[('sleep 20', 100)], bg=['sleep 20'], start_ago=300),
        sub('explore', agent_id='e', parent_id='w', start_ago=100, last_activity=('text', 'done', {})),
    ]
    view = view_of(subs, [
        make_shell_command('sleep 20', elapsed=101, live_command='proc-w'),
        make_shell_command('a', elapsed=900, pid=2, live_command='proc-a'),
    ])
    lines = _render(view, 80, renderer)
    block = _agent_block(lines)
    assert not any(BG.search(line) for line in block)
    assert 'proc-a' not in '\n'.join(block) and 'proc-w' not in '\n'.join(block)
    assert any('15:00' in line and ' main ' in line for line in block)
    assert {_visible_width(line) for line in lines} == {80}


def test_disabled_resource_columns_are_disabled_on_command_lines(view_of, make_shell_command, renderer) -> None:
    cfg = Config(labels=True, agents=AgentsConfig(resource_usage=ResourceUsageConfig(cpu='disabled', memory='disabled', elapsed='disabled')))
    view = view_of(commands=[make_shell_command('a', elapsed=900, rss_kb=77 * 1024, live_command='proc-a')], cfg=cfg)
    block = _agent_block(_render(view, 150, renderer))
    assert 'proc-a' in block[1]
    assert '77M' not in block[1] and '15:00' not in block[1]


def test_resource_values_use_the_warn_colour_like_agent_rows(view_of, make_shell_command, renderer) -> None:
    from yas.constants import CLR_WARN
    view = view_of(commands=[make_shell_command('a', elapsed=900, rss_kb=2048 * 1024, cpu=0.0, live_command='proc-a')])
    raw = _render(view, 150, renderer, plain=False)
    bg_line = next(line for line in raw if '╌' in strip_ansi(line) and 'bg' in strip_ansi(line))
    assert f'{CLR_WARN}' in bg_line


def _tree_column(line: str, main_line: str) -> str:
    'The two tree columns of a line, which start right after the duration gutter.'
    start = main_line.index(' main ') + 1
    return line[start:start + 2]


@pytest.mark.parametrize(('owner', 'columns'), (
    ('__main__', '│ '),  # agents follow main
    ('p',        '││'),  # later sibling and own child
    ('c',        '│ '),  # last child under a non-last parent
    ('z',        '  '),  # last top-level agent
))
def test_agent_column_shows_only_the_continuing_runs(view_of, sub, make_shell_command, renderer, owner: str, columns: str) -> None:
    call = [('sleep 20', 100)]
    kw = {'calls': call, 'bg': ['sleep 20']}
    subs = [
        sub('alpha', agent_id='p', start_ago=400, **(kw if owner == 'p' else {})),
        sub('bravo', agent_id='c', parent_id='p', start_ago=300, **(kw if owner == 'c' else {})),
        sub('delta', agent_id='z', start_ago=200, **(kw if owner == 'z' else {})),
    ]
    command = make_shell_command('sleep 20' if owner != '__main__' else 'main bg', elapsed=101, live_command='proc')
    block = _agent_block(_render(view_of(subs, [command]), 150, renderer))
    line = next(line for line in block if BG.search(line))
    main = block[0]
    gutter = main.index(' main ') + 1
    assert _tree_column(line, main) == columns
    assert line[gutter + 2:line.index('·')].strip(' 0123456789.%MG:?') == ''
    assert 'bg' not in line[:line.index('·')]


def test_owner_with_only_background_commands_draws_no_child_connector(view_of, sub, make_shell_command, renderer) -> None:
    subs = [
        sub('alpha', agent_id='a', calls=[('sleep 20', 100)], bg=['sleep 20'], start_ago=400),
        sub('delta', agent_id='z', start_ago=200),
    ]
    block = _agent_block(_render(view_of(subs, [make_shell_command('sleep 20', elapsed=101)]), 150, renderer))
    assert any(BG.search(line) for line in block)
    assert not any('┬' in line for line in block)


def test_command_lines_have_grey_elbows_and_white_agent_column_runs(view_of, sub, make_shell_command, renderer) -> None:
    from yas.constants import CLR_GREY_DIM, CLR_WHITE_BRT
    view = view_of([sub('delta', agent_id='z')], [
        make_shell_command('a', elapsed=900, pid=1, live_command='proc-a'),
        make_shell_command('b', elapsed=60, pid=2, live_command='proc-b'),
    ])
    rows = [line for line in _render(view, 150, renderer, plain=False) if BG.search(strip_ansi(line))]
    assert f'{CLR_GREY_DIM}├╌' in rows[0] and f'{CLR_GREY_DIM}└╌' in rows[1]
    for row in rows:
        assert f'{CLR_WHITE_BRT}│' in row
        assert CLR_GREY_DIM + '│' not in row


@pytest.mark.parametrize('command', ('x' * 300, '\U0001F600' * 150))
def test_long_command_is_cut_inside_the_brackets_at_the_column_width(view_of, make_shell_command, renderer, command: str) -> None:
    view = view_of(commands=[make_shell_command('a', elapsed=900, live_command=command)])
    line = _agent_block(_render(view, 150, renderer))[1]
    assert _visible_width(line) == 150
    cell = line[line.index('└╌ bg['):-2]  # without the right border and its pad
    assert cell.rstrip().endswith('…]')
    # a double-width character may leave one column unused
    assert len(cell) - len(cell.rstrip()) <= (0 if command.isascii() else 1)


def test_command_that_fits_is_not_cut(view_of, make_shell_command, renderer) -> None:
    view = view_of(commands=[make_shell_command('a', elapsed=900, live_command='sleep 30')])
    assert '└╌ bg[sleep 30] ' in _agent_block(_render(view, 150, renderer))[1]


def test_agent_usage_counts_only_foreground_and_waits_on_background(make_shell_command) -> None:
    fg = make_shell_command('f', background=False, elapsed=10, pid=1, live_command='cargo test')
    bg = make_shell_command('b', background=True, elapsed=99, pid=2, live_command='sleep 9')
    both = AgentUsage.of((fg, bg))
    assert (both.command, both.command_count, both.waiting, both.elapsed_s) == ('cargo test', 1, False, 99)
    only_bg = AgentUsage.of((bg,))
    assert (only_bg.command, only_bg.command_count, only_bg.waiting) == ('', 0, True)


def test_mark_background_flags_only_matching_texts(make_shell_command) -> None:
    a = make_shell_command('sleep 9', background=False)
    b = make_shell_command('make', background=False, pid=2)
    marked = mark_background((a, b), {'sleep 9'})
    assert [c.background for c in marked] == [True, False]


def test_in_flight_state_lists_unresolved_background_texts() -> None:
    state: dict = {}
    line = (
        '{"type":"assistant","timestamp":"2026-01-01T00:00:00Z","message":{"id":"m","content":'
        '[{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"sleep  30","run_in_background":true}},'
        '{"type":"tool_use","id":"t2","name":"Bash","input":{"command":"make"}}]}}'
    )
    fold_line(state, line)
    assert background_texts(state) == ('sleep 30',)


def test_non_shell_activity_is_brighter_than_shell_command_text(view_of, sub, make_shell_command, renderer) -> None:
    from yas.constants import GLYPH_TOOL
    fg_agent = sub('worker', agent_id='f', calls=[('cargo test', 50)], start_ago=300, last_activity=('tool_use', 'Bash', {'command': 'cargo test'}))
    reader   = sub('reader', agent_id='r', start_ago=200, last_activity=('tool_use', 'Read', {'file_path': '/tmp/x.py'}))
    view = view_of(
        [fg_agent, reader],
        [make_shell_command('cargo test', background=False, elapsed=51, live_command='cargo test')],
    )
    raw = _render(view, 150, renderer, plain=False)
    assert renderer.ACTIVITY_BRT != renderer.CTX_DIM
    main = next(line for line in raw if ' main ' in strip_ansi(line))
    assert f'{renderer.ACTIVITY_BRT}{GLYPH_TOOL}' not in main
    shell = next(line for line in raw if 'Bash[cargo test]' in strip_ansi(line))
    assert f'{renderer.CTX_DIM}{GLYPH_TOOL} Bash[cargo test]' in shell
    read = next(line for line in raw if 'Read[' in strip_ansi(line))
    assert f'{renderer.ACTIVITY_BRT}{GLYPH_TOOL} Read[' in read


def test_waiting_and_thinking_text_use_the_bright_colour(view_of, make_shell_command, renderer) -> None:
    from yas.constants import GLYPH_WAITING
    view = view_of(commands=[make_shell_command('a', elapsed=900, live_command='proc-a')])
    raw = _render(view, 150, renderer, plain=False)
    main = next(line for line in raw if ' main ' in strip_ansi(line))
    assert f'{renderer.ACTIVITY_BRT}{GLYPH_WAITING} waiting' in main
    bg_line = next(line for line in raw if '╌' in strip_ansi(line))
    assert f'{renderer.CTX_DIM}[proc-a]' in bg_line


# ---- commands whose work runs in a container ------------------------------

@pytest.mark.parametrize('argv', (
    'docker exec -it web pytest',
    '/usr/bin/docker run --rm img make test',
    'docker compose up --build',
    'docker-compose run web test',
    'docker attach web',
    'docker start -a web',
    'docker start -ai web',
    'podman exec -it web pytest',
    'podman run --rm img true',
    'podman start -i web',
    'ssh host make test',
    'ssh -t user@host',
    'kubectl exec -it pod -- ls',
    'kubectl run tmp --image=x',
    'kubectl attach pod',
    'docker --context x exec web ls',
    'docker -H host exec web ls',
    'docker -c ctx run img true',
    'docker --config /x compose exec web ls',
    'docker --host=tcp://h exec web ls',
    'docker container exec web ls',
    'docker container run img true',
    'docker container attach web',
    'docker container start -a web',
    'kubectl -n ns exec pod -- ls',
    'kubectl --namespace ns exec pod -- ls',
    'kubectl --context c exec pod -- ls',
    'kubectl --kubeconfig f exec pod -- ls',
    'podman --connection c exec web ls',
    'podman container exec web ls',
    'nerdctl exec web ls',
    'nerdctl -n k8s.io run img true',
    'ssh -p 22 host make test',
    'ssh -i key -o StrictHostKeyChecking=no host ls',
    'ssh -L 8080:h:80 host',
))
def test_remote_work_client_is_detected(argv: str) -> None:
    assert is_remote_work_client(argv)


@pytest.mark.parametrize('argv', (
    'docker ps', 'docker images -a', 'docker start web', 'docker build .', 'dockerd', 'make docker', 'sleep 9', '',
    'podman ps', 'ssh -V', 'ssh -h', 'kubectl get pods', 'kubectl logs -f pod', 'kubectl apply -f x.yaml',
    'docker --context x ps', 'docker -H host ps', 'docker container ls', 'docker container', 'nerdctl ps',
    'kubectl -n ns get pods', 'kubectl logs -f', 'kubectl --context c get pods',
    'ssh -N host', 'ssh -fN -L 8080:h:80 host', 'ssh -O check host', 'ssh -O exit host', 'ssh -W h:22 host',
    'ssh host git-upload-pack repo.git', 'ssh git@github.com git-receive-pack x.git',
    'ssh -x git@host git-upload-archive x.git',
))
def test_other_processes_are_not_remote_work(argv: str) -> None:
    assert not is_remote_work_client(argv)


@pytest.mark.parametrize('parent', ('git', 'git-remote-ssh', 'git-remote-https'))
def test_ssh_under_git_is_transport_not_remote_work(parent: str) -> None:
    assert not is_remote_work_client('ssh -o SendEnv=GIT_PROTOCOL git@github.com', parent)
    assert is_remote_work_client('ssh -o SendEnv=GIT_PROTOCOL git@github.com', 'bash')


def test_ssh_under_git_in_a_command_tree_does_not_set_unknown_resources() -> None:
    from yas.info.shell_commands import runs_elsewhere
    git = ProcEntry(pid=1, ppid=0, rss_kb=1, cpu_s=0, elapsed_s=1, argv='git fetch origin')
    ssh = ProcEntry(pid=2, ppid=1, rss_kb=1, cpu_s=0, elapsed_s=1, argv='ssh git@host')
    assert not runs_elsewhere([git, ssh])
    make = ProcEntry(pid=1, ppid=0, rss_kb=1, cpu_s=0, elapsed_s=1, argv='make deploy')
    assert runs_elsewhere([make, ssh])


def _process_table(child_argv: str) -> list[ProcEntry]:
    wrapper = "/bin/bash -c source /h/.claude/shell-snapshots/snapshot-bash-1.sh && eval 'gate.sh' < /dev/null && pwd -P >| /tmp/claude-1-cwd"
    return [
        ProcEntry(pid=10, ppid=1, rss_kb=1000, cpu_s=1.0, elapsed_s=900.0, argv='/usr/bin/claude'),
        ProcEntry(pid=20, ppid=10, rss_kb=1000, cpu_s=0.1, elapsed_s=1.0, argv='python3 statusline_command.py'),
        ProcEntry(pid=100, ppid=10, rss_kb=4000, cpu_s=0.0, elapsed_s=60.0, argv=wrapper),
        ProcEntry(pid=101, ppid=100, rss_kb=8000, cpu_s=0.6, elapsed_s=60.0, argv=child_argv),
    ]


@pytest.mark.parametrize(('child', 'expected'), (('docker exec web pytest', True), ('cargo test', False)))
def test_gather_flags_a_docker_client_descendant(child: str, expected: bool) -> None:
    found = RunningShellCommands.from_session(
        'sess-12345678', None, ResourceUsageConfig(cpu='average'),
        now=NOW, table=_process_table(child), self_pid=20,
    )
    assert [c.work_elsewhere for c in found.commands] == [expected]


def test_container_command_shows_unknown_cpu_and_mem_on_its_line_and_the_owner_row(view_of, make_shell_command, renderer) -> None:
    view = view_of(commands=[
        make_shell_command('a', elapsed=900, rss_kb=77 * 1024, cpu=0.0, work_elsewhere=True, live_command='docker exec web pytest'),
        make_shell_command('b', elapsed=60, pid=2, rss_kb=10 * 1024, cpu=0.0, live_command='sleep 9'),
    ])
    lines = _render(view, 150, renderer)
    block = _agent_block(lines)
    assert re.search(r'\?\s+\?\s+15:00', block[0])
    assert re.search(r'\?\s+\?\s+15:00 · ├╌ bg\[docker exec', block[1])
    assert re.search(r'0%\s+10M\s+1:00 · └╌ bg\[sleep 9\]', block[2])
    assert {_visible_width(line) for line in lines} == {150}


def test_unknown_values_use_no_warn_colour_and_keep_column_widths(view_of, make_shell_command, renderer) -> None:
    from yas.constants import CLR_WARN
    known = view_of(commands=[make_shell_command('a', elapsed=900, rss_kb=77 * 1024, cpu=0.0, live_command='p')])
    unknown = view_of(commands=[make_shell_command('a', elapsed=900, rss_kb=2048 * 1024, cpu=0.0, work_elsewhere=True, live_command='p')])
    raw = _render(unknown, 150, renderer, plain=False)
    assert CLR_WARN not in ''.join(raw[-4:-1])
    assert {_visible_width(line) for line in raw} == {150}
    plain_known = _agent_block(_render(known, 150, renderer))
    plain_unknown = _agent_block(_render(unknown, 150, renderer))
    assert [line.index(' · ') for line in plain_known] == [line.index(' · ') for line in plain_unknown]


def test_disabled_columns_stay_hidden_with_unknown_values(view_of, make_shell_command, renderer) -> None:
    cfg = Config(labels=True, agents=AgentsConfig(resource_usage=ResourceUsageConfig(cpu='disabled', memory='disabled')))
    view = view_of(commands=[make_shell_command('a', elapsed=900, work_elsewhere=True, live_command='docker exec w t')], cfg=cfg)
    block = _agent_block(_render(view, 150, renderer))
    assert '?' not in block[0] and '?' not in block[1]


# ---- finished owner stays while it owns a background command ---------------

def test_finished_owner_beyond_the_revival_horizon_stays_with_its_live_line(view_of, sub, make_shell_command, renderer) -> None:
    finished = sub(
        'worker', agent_id='w', calls=[('sleep 20', 4000)], bg=['sleep 20'],
        start_ago=5000, mtime_ago=4000, status='completed', end_ts=NOW - 3900,
    )
    finished.bg_shell = True
    view = view_of([finished], [make_shell_command('sleep 20', elapsed=4001, live_command='sleep 20')])
    block = _agent_block(_render(view, 150, renderer))
    worker = next(line for line in block if 'worker' in line)
    assert 'waiting' in worker
    assert any(BG.search(line) and 'sleep 20' in line for line in block)


def test_finished_owner_without_a_live_process_is_not_kept(view_of, sub, renderer) -> None:
    finished = sub(
        'worker', agent_id='w', calls=[('sleep 20', 4000)], bg=['sleep 20'],
        start_ago=5000, mtime_ago=4000, status='completed', end_ts=NOW - 3900,
    )
    finished.bg_shell = True
    block = _agent_block(_render(view_of([finished], []), 150, renderer))
    assert not any('worker' in line for line in block)


def test_finished_owner_line_is_never_moved_to_another_agent(view_of, sub, make_shell_command, renderer) -> None:
    finished = sub(
        'worker', agent_id='w', calls=[('sleep 20', 4000)], bg=['sleep 20'],
        start_ago=5000, mtime_ago=4000, status='completed', end_ts=NOW - 3900,
    )
    finished.bg_shell = True
    other = sub('explore', agent_id='o', start_ago=100)
    view = view_of([finished, other], [make_shell_command('sleep 20', elapsed=4001, live_command='sleep 20')])
    block = _agent_block(_render(view, 150, renderer))
    worker_at = next(i for i, line in enumerate(block) if 'worker' in line)
    assert BG.search(block[worker_at + 1])


# --- expiry of a finished owner counts from when its last background command ended ---

def _resolved(sub, ended_ago: float, **kw):
    'A finished agent that ended long ago and whose background command was resolved `ended_ago` s ago.'
    s = sub(
        'worker', agent_id='w', start_ago=5000, mtime_ago=ended_ago,
        status='completed', end_ts=NOW - 4000, **kw,
    )
    s.bg_end_ts = NOW - ended_ago
    return s


def _cfg(seconds: float = 30.0) -> Config:
    return Config(labels=True, agents=AgentsConfig(finished_display_seconds=seconds))


def test_fold_line_returns_the_timestamp_of_the_line_that_ends_a_background_call() -> None:
    state: dict = {}
    use = ('{"type":"assistant","timestamp":"2026-01-01T00:00:00Z","message":{"id":"m","content":'
           '[{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"sleep 9","run_in_background":true}}]}}')
    res = ('{"type":"user","timestamp":"2026-01-01T00:00:01Z","toolUseResult":{"backgroundTaskId":"b1"},'
           '"message":{"content":[{"type":"tool_result","tool_use_id":"t1","content":"ok"}]}}')
    stop = ('{"type":"assistant","timestamp":"2026-01-01T00:05:00Z","message":{"id":"n","content":'
            '[{"type":"tool_use","id":"t2","name":"TaskStop","input":{"task_id":"b1"}}]}}')
    assert fold_line(state, use) == 0.0
    assert fold_line(state, res) == 0.0
    ended = fold_line(state, stop)
    assert ended > 0 and background_texts(state) == ()
    assert fold_line(state, stop) == 0.0


def test_owner_with_a_live_background_command_shows_its_row_and_line(view_of, sub, make_shell_command, renderer) -> None:
    finished = _resolved(sub, 1, calls=[('sleep 20', 4000)], bg=['sleep 20'])
    finished.bg_end_ts = 0.0
    finished.bg_shell = True
    view = view_of([finished], [make_shell_command('sleep 20', elapsed=4001, live_command='sleep 20')], cfg=_cfg())
    block = _agent_block(_render(view, 150, renderer))
    assert any('worker' in line for line in block)
    assert any(BG.search(line) for line in block)


def test_command_resolved_within_the_display_time_leaves_a_finished_row_without_a_line(view_of, sub, renderer) -> None:
    view = view_of([_resolved(sub, 10)], [], cfg=_cfg(30))
    block = _agent_block(_render(view, 150, renderer))
    worker = next(line for line in block if 'worker' in line)
    assert '✓' in worker and 'waiting' not in worker
    assert not any(BG.search(line) for line in block)


def test_command_resolved_beyond_the_display_time_removes_the_row(view_of, sub, renderer) -> None:
    view = view_of([_resolved(sub, 60)], [], cfg=_cfg(30))
    block = _agent_block(_render(view, 150, renderer))
    assert not any('worker' in line for line in block)


def test_agent_without_a_background_command_expires_from_its_own_end(view_of, sub, renderer) -> None:
    recent = sub('worker', agent_id='w', start_ago=500, mtime_ago=10, status='completed', end_ts=NOW - 10)
    old = sub('explore', agent_id='o', start_ago=500, mtime_ago=10, status='completed', end_ts=NOW - 60)
    block = _agent_block(_render(view_of([recent, old], [], cfg=_cfg(30)), 150, renderer))
    assert any('worker' in line for line in block)
    assert not any('explore' in line for line in block)


def test_finished_ts_prefers_the_latest_end_and_falls_back_to_the_transcript_write(sub) -> None:
    s = sub('worker', agent_id='w', mtime_ago=50, status='completed', end_ts=NOW - 100)
    assert s.finished_ts == NOW - 100
    s.bg_end_ts = NOW - 20
    assert s.finished_ts == NOW - 20
    s.bg_end_ts = 0.0
    s.bg_shell = True
    assert s.finished_ts == s.mtime


# ---- one background call claims one shell ----------------------------------

def test_one_background_call_marks_only_the_longest_running_shell_of_that_text(make_shell_command) -> None:
    fg = make_shell_command('sleep 9', background=False, elapsed=5, pid=1)
    bg = make_shell_command('sleep 9', background=False, elapsed=500, pid=2)
    marked = mark_background((fg, bg), ('sleep 9',))
    assert [c.background for c in marked] == [False, True]


def test_two_background_calls_of_the_same_text_mark_two_shells(make_shell_command) -> None:
    shells = tuple(make_shell_command('sleep 9', background=False, elapsed=e, pid=i) for i, e in enumerate((5, 500, 50)))
    marked = mark_background(shells, ('sleep 9', 'sleep 9'))
    assert [c.background for c in marked] == [False, True, True]


def test_marking_twice_does_not_claim_a_second_shell(make_shell_command) -> None:
    shells = (
        make_shell_command('sleep 9', background=False, elapsed=5, pid=1),
        make_shell_command('sleep 9', background=False, elapsed=500, pid=2),
    )
    once = mark_background(shells, ('sleep 9',))
    assert once == mark_background(once, ('sleep 9',))


def test_from_session_marks_one_shell_when_foreground_and_background_share_a_text(tmp_path) -> None:
    from test_background_commands import pe, transcript, wrapper
    table = [
        pe(10, 1, '/usr/bin/claude'),
        pe(20, 10, 'python3 statusline_command.py'),
        pe(40, 10, wrapper('sleep 9'), elapsed=500),
        pe(41, 40, 'sleep 9', elapsed=500),
        pe(50, 10, wrapper('sleep 9'), elapsed=5),
        pe(51, 50, 'sleep 9', elapsed=5),
    ]
    found = RunningShellCommands.from_session(
        'sess-12345678', transcript(tmp_path, 'sleep 9'), ResourceUsageConfig(cpu='average'),
        now=NOW, table=table, self_pid=20,
    )
    assert sorted((c.elapsed_s, c.background) for c in found.commands) == [(5.0, False), (500.0, True)]


# ---- the totals-only reparse keeps every field -----------------------------

def _agent_lines(now: float) -> list[str]:
    from helper import iso_ts
    bg = {'type': 'assistant', 'timestamp': iso_ts(now - 4100), 'message': {'id': 'm1', 'content': [{
        'type': 'tool_use', 'id': 'toolu_bg', 'name': 'Bash',
        'input': {'command': 'sleep 20', 'run_in_background': True},
    }]}}
    res = {'type': 'user', 'timestamp': iso_ts(now - 4099), 'toolUseResult': {'backgroundTaskId': 'b1'}, 'message': {
        'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_bg', 'content': 'running'}],
    }}
    end = {'type': 'assistant', 'timestamp': iso_ts(now - 4098), 'message': {'id': 'm2', 'stop_reason': 'end_turn',
        'content': [{'type': 'text', 'text': 'done'}]}}
    return [json.dumps(d) + '\n' for d in (bg, res, end)]


def _finished_owner_home(tmp_home, now: float) -> None:
    'A subagent that ended long ago with an unresolved background `sleep 20`; its end is in the main transcript.'
    from helper import iso_ts
    from test_running_subagents import PROJECT_SLUG, SESSION_ID, _subagents_dir, _tool_result_line, _write_agent_with_tool_use_id
    _write_agent_with_tool_use_id(
        _subagents_dir(tmp_home), 'agent-w', 'toolu_w', agent_type='worker', jsonl_lines=_agent_lines(now), mtime=now - 4000,
    )
    main = tmp_home / '.claude' / 'projects' / f'-{PROJECT_SLUG}' / f'{SESSION_ID}.jsonl'
    main.parent.mkdir(parents=True, exist_ok=True)
    main.write_text(_tool_result_line('toolu_w', 'completed', iso_ts(now - 3900)))


def test_totals_only_reparse_keeps_the_background_fields(tmp_home, monkeypatch) -> None:
    from test_running_subagents import PROJECT_DIR, SESSION_ID
    from yas.info.parsecache import TranscriptCache
    from yas.info.subagents import RunningSubagents, revive_background_owner
    now = time.time()
    _finished_owner_home(tmp_home, now)
    cache = TranscriptCache(SESSION_ID)
    cache.save()
    with monkeypatch.context() as patch:
        patch.setattr('yas.info.subagents._conclusively_retired', lambda *a, **kw: True)
        running = RunningSubagents.from_session(SESSION_ID, PROJECT_DIR, now=now, cache=cache)
    (cached,) = running.subagents
    assert cached.agent_id in running.totals_only_ids
    assert cached.model == '' and cached.bg_shell and cached.bg_commands == ('sleep 20',)
    revive_background_owner(cached)  # a live process keeps the agent visible
    kept = (cached.bash_inflight, cached.bg_shell, cached.bg_commands, cached.bg_end_ts, cached.waiting)
    (shown,) = running.visible(now, last_prompt_ts=None)
    assert shown is not cached
    assert (shown.bash_inflight, shown.bg_shell, shown.bg_commands, shown.bg_end_ts, shown.waiting) == kept
    assert kept[0] and kept[4]


# ---- end to end: transcript lines and a process table, no hand-set fields ----

def _main_line(now: float, ago: float, **record) -> str:
    from helper import iso_ts
    return json.dumps({'timestamp': iso_ts(now - ago), **record}) + '\n'


def _bash_use(now: float, ago: float, command: str, *, background: bool = False) -> str:
    input_ = {'command': command, **({'run_in_background': True} if background else {})}
    return _main_line(now, ago, type='assistant', message={'id': f'm{ago}', 'content': [{
        'type': 'tool_use', 'id': 'toolu_main', 'name': 'Bash', 'input': input_,
    }]})


@pytest.fixture
def live_view(tmp_path, tmp_home, monkeypatch, example_session):
    'A SessionView over a real main transcript and a fixed process table (claude 10, statusline 20).'
    from test_background_commands import pe, wrapper
    from yas.info.shell_commands import RunningShellCommands as Shells

    def make(main_lines: list[str], procs: tuple[tuple[str, float], ...] = (), *, cfg: Config | None = None) -> SessionView:
        from test_running_subagents import PROJECT_DIR, SESSION_ID
        path = tmp_path / 'main.jsonl'
        path.write_text(''.join(main_lines))
        table = [pe(10, 1, '/usr/bin/claude'), pe(20, 10, 'python3 statusline_command.py')]
        for n, (command, elapsed) in enumerate(procs):
            table += [pe(40 + 2 * n, 10, wrapper(command), elapsed=elapsed), pe(41 + 2 * n, 40 + 2 * n, command, elapsed=elapsed)]
        original = Shells.from_session.__func__
        monkeypatch.setattr(Shells, 'from_session', classmethod(
            lambda cls, sid, tp, cfg_, **kw: original(cls, sid, tp, cfg_, **{**kw, 'table': table, 'self_pid': 20}),
        ))
        example_session.transcript_path = str(path)
        example_session.session_id = SESSION_ID
        example_session.workspace.project_dir = PROJECT_DIR
        return SessionView(example_session, cfg or Config(labels=True), now=time.time())
    return make


def test_foreground_call_moved_to_the_background_becomes_a_bg_line_when_its_result_lands(live_view, renderer) -> None:
    now = time.time()
    use = _bash_use(now, 100, 'sleep 50')
    before = live_view([use], [('sleep 50', 90)])
    block = _agent_block(_render(before, 150, renderer))
    assert 'Bash[sleep 50]' in block[0] and len(block) == 1
    result = _main_line(now, 80, type='user', toolUseResult={'backgroundTaskId': 'b1'}, message={'content': [{
        'type': 'tool_result', 'tool_use_id': 'toolu_main', 'content': 'Command running in background with ID: b1',
    }]})
    after = live_view([use, result], [('sleep 50', 90)])
    block = _agent_block(_render(after, 150, renderer))
    assert 'Bash[' not in block[0]
    assert len(block) == 2 and BG.search(block[1]) and 'sleep 50' in block[1]


def test_finished_owner_with_a_live_background_process_keeps_its_row_and_line_from_real_data(
    live_view, tmp_home, renderer,
) -> None:
    now = time.time()
    _finished_owner_home(tmp_home, now)
    view = live_view([_main_line(now, 5, type='assistant', message={'id': 'x', 'content': [{'type': 'text', 'text': 'ok'}]})], [('sleep 20', 4001)])
    block = _agent_block(_render(view, 150, renderer))
    worker = next(line for line in block if 'worker' in line)
    assert 'waiting' in worker
    assert any(BG.search(line) and 'sleep 20' in line for line in block)


def test_finished_owner_without_a_live_process_is_dropped_from_real_data(live_view, tmp_home, renderer) -> None:
    now = time.time()
    _finished_owner_home(tmp_home, now)
    view = live_view([_main_line(now, 5, type='assistant', message={'id': 'x', 'content': [{'type': 'text', 'text': 'ok'}]})], [])
    assert not any('worker' in line for line in _agent_block(_render(view, 150, renderer)))


def test_thinking_main_with_a_background_command_shows_thinking_and_keeps_the_bg_line(live_view, renderer) -> None:
    now = time.time()
    lines = [
        _bash_use(now, 300, 'make dev', background=True),
        _main_line(now, 299, type='user', toolUseResult={'backgroundTaskId': 'b1'}, message={'content': [{
            'type': 'tool_result', 'tool_use_id': 'toolu_main', 'content': 'running',
        }]}),
        _main_line(now, 10, type='assistant', message={'id': 'think', 'usage': {'output_tokens': 1}, 'content': [{'type': 'thinking', 'thinking': 'hmm'}]}),
    ]
    view = live_view(lines, [('make dev', 290)])
    assert view.main_activity.thinking
    block = _agent_block(_render(view, 150, renderer))
    assert 'thinking' in block[0] and 'waiting' not in block[0]
    assert len(block) == 2 and BG.search(block[1]) and 'make dev' in block[1]
