"""The agents layout (every agent row, main included, with shared resource columns).

Main is always the first agent row; every row carries its command preview or
thinking state plus the shared cpu/mem/time columns. The separate shell
commands section is not rendered in this mode.
"""
import json
import re
import time
from pathlib import Path

import pytest

import yas.info.subagents as subagents_mod
import yas.layout as layout
from helper import strip_ansi
from yas.config import Config
from yas.constants import ELLIPSIS, ICON_TERMINAL
from yas.info import SessionView
from yas.info.main_activity import MainActivity
from yas.info.shell_commands import MAIN_AGENT_ID
from yas.info.parsecache import TranscriptCache
from yas.info.toolcounts import ToolCounts
from yas.render.text import _visible_width
from yas.renderer import Renderer
from yas.tokens import TickRecord, TokenLog

NOW = time.time()


@pytest.fixture
def make_sub(make_subagent):
    def make(agent_type: str, **kw) -> subagents_mod.RunningSubagent:
        return make_subagent(agent_type, now=NOW, **kw)
    return make


@pytest.fixture
def build_view(make_view):
    def make(
        subs: list[subagents_mod.RunningSubagent],
        cmds=(),
        *,
        activity: MainActivity | None = None,
        labels: bool = False,
    ) -> SessionView:
        return make_view(
            cfg      = Config(labels=labels),
            subs     = subs,
            commands = tuple(cmds),
            now      = NOW,
            main_activity = activity or MainActivity(first_ts=NOW - 300, mtime=NOW - 1),
        )
    return make


def _build(view: SessionView, width: int, renderer: Renderer) -> layout.LayoutSpec:
    tick = TickRecord(token_log=TokenLog(), day_cost=0.0, tok_rate=0)
    if width >= 80:
        return layout.build_wide(view, tick, width, renderer)
    if width >= 55:
        return layout.build_medium(view, width, renderer)
    return layout.build_narrow(view, width, renderer)


def _lines(view: SessionView, width: int, renderer: Renderer) -> list[str]:
    return [strip_ansi(line) for line in layout.render_layout(_build(view, width, renderer), renderer)]


def _agent_line(lines: list[str], name: str) -> str:
    return next(line for line in lines if re.search(rf'\b{re.escape(name)}\b', line))


@pytest.mark.parametrize('width', (50, 70, 140))
def test_main_is_always_first_and_present_without_subagents(monkeypatch: pytest.MonkeyPatch, width: int, renderer, build_view) -> None:
    lines = _lines(build_view([]), width, renderer)
    main = _agent_line(lines, 'main')
    assert 'main' in main
    assert {_visible_width(line) for line in lines} == {width}


def test_main_row_shows_its_own_loc_pair(renderer, build_view) -> None:
    view = build_view([])
    view.__dict__['tool_counts'] = ToolCounts(main_lines=(1234, 56))
    main = _agent_line(_lines(view, 160, renderer), 'main')
    assert '1.23K' in main and '56' in main


@pytest.mark.parametrize('width', (50, 70, 140))
def test_main_row_precedes_subagent_rows(monkeypatch: pytest.MonkeyPatch, width: int, renderer, build_view, make_sub, make_shell_command) -> None:
    view = build_view([make_sub('worker-a')], (make_shell_command('make dev'),))
    lines = _lines(view, width, renderer)
    assert lines.index(_agent_line(lines, 'main')) < lines.index(_agent_line(lines, 'worker-a'))
    assert {_visible_width(line) for line in lines} == {width}


def test_resource_columns_align_across_main_and_subagents(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub, make_shell_command) -> None:
    subs = [make_sub('worker-a', commands=(('cargo build', 95),)), make_sub('worker-b', thinking_s=8)]
    cmds = (
        make_shell_command('make dev', elapsed=120, cpu=5.0, rss_kb=20 * 1024),
        make_shell_command('cargo build', elapsed=95, cpu=8.0, rss_kb=30 * 1024),
    )
    lines = _lines(build_view(subs, cmds), 160, renderer)
    agent_rows = [_agent_line(lines, 'main'), _agent_line(lines, 'worker-a'), _agent_line(lines, 'worker-b')]
    for row in agent_rows:
        assert '%' in row
        assert 'M' in row
        assert re.search(r'\d+:\d{2}', row)
    assert len({row.index('%') for row in agent_rows}) == 1
    assert len({row.index('M', row.index('%')) for row in agent_rows}) == 1


def test_agents_style_uses_the_current_process_display(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub, make_shell_command) -> None:
    cmd = make_shell_command(
        'gate.sh make test | tail -4; grep x log',
        display_command='cargo test --test all generator::',
        background=False, elapsed=95, cpu=43.0, rss_kb=6 * 1024,
    )
    row = _agent_line(_lines(build_view([make_sub('worker-a')], (cmd,)), 160, renderer), 'main')
    assert 'Bash[cargo test --test all generator::]' in row
    assert 'gate.sh' not in row
    assert '43%' in row


def test_agents_style_prefers_the_live_child_even_with_command_mode_chain(
    monkeypatch: pytest.MonkeyPatch,
    renderer, build_view, make_sub, make_shell_command,
) -> None:
    # Agents rows are about current activity, so the default "chain" mode must
    # not leak the whole &&/;/| tool call into the preview.
    chain = 'cd /home/u/audiovis/.claude/worktrees/feat-mandala-promotion && git add -A backend-rs docs'
    cmd = make_shell_command(
        chain, display_command='git add -A backend-rs docs',
        background=False, elapsed=95, cpu=12.0, rss_kb=6 * 1024,
    )
    row = _agent_line(_lines(build_view([make_sub('worker-a')], (cmd,)), 160, renderer), 'main')
    assert 'Bash[git add -A backend-rs docs]' in row
    assert 'feat-mandala-promotion &&' not in row


def test_agents_style_falls_back_to_the_first_command_in_the_chain(
    monkeypatch: pytest.MonkeyPatch,
    renderer, build_view, make_sub, make_shell_command,
) -> None:
    # No live child remains (for example the shell is between segments, or the
    # segment is a builtin such as `cd`): show that individual command, never
    # the whole &&-chain.
    chain = 'cd /home/u/audiovis/.claude/worktrees/feat-mandala-promotion && git add -A backend-rs docs'
    cmd = make_shell_command(
        chain, background=False, elapsed=95, cpu=12.0, rss_kb=6 * 1024,
    )
    row = _agent_line(_lines(build_view([make_sub('worker-a')], (cmd,)), 160, renderer), 'main')
    assert 'Bash[cd /home/u/audiovis/.claude/worktrees/feat-mandala-promotion]' in row
    assert '&&' not in row


def test_thinking_subagent_shows_zero_resources_and_timer(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub, make_shell_command) -> None:
    subs = [make_sub('worker-a', thinking_s=27)]
    lines = _lines(build_view(subs, (make_shell_command('make dev'),)), 160, renderer)
    row = _agent_line(lines, 'worker-a')
    assert '0%' in row and '0M' in row and '0:27' in row


def test_thinking_main_shows_zero_resources_and_timer(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub, make_shell_command) -> None:
    activity = MainActivity(first_ts=NOW - 300, kind='thinking', since=NOW - 12, mtime=NOW - 1)
    view = build_view([make_sub('worker-a', commands=(('cargo build', 95),))],
                 (make_shell_command('cargo build', elapsed=95),), activity=activity)
    row = _agent_line(_lines(view, 160, renderer), 'main')
    assert '0%' in row and '0M' in row and '0:12' in row


@pytest.mark.parametrize(
    ('kind', 'activity'),
    (
        ('text', ('text', 'here is the answer', {})),
        ('tool_use', ('tool_use', 'Read', {'file_path': '/repo/x.py'})),
        ('', ('', '', {})),
    ),
)
def test_non_thinking_main_does_not_show_a_thinking_timer(
    kind: str, activity: tuple[str, str, dict[str, object]], renderer, build_view,
) -> None:
    main = MainActivity(first_ts=NOW - 300, kind=kind, since=NOW - 12, mtime=NOW - 1, activity=activity)
    row = _agent_line(_lines(build_view([], activity=main), 160, renderer), 'main')
    assert 'Thinking' not in row
    assert '0%' not in row


def test_orchestrator_waiting_on_a_running_child_shows_zero_resources_and_timer(
    monkeypatch: pytest.MonkeyPatch,
    renderer, build_view, make_sub,
) -> None:
    parent = make_sub('orchestrator', start_ago=140)
    parent.last_activity = ('text', 'dispatched the workers', {})
    child = make_sub('worker', parent_id=parent.agent_id, start_ago=47)
    row = _agent_line(_lines(build_view([parent, child], ()), 160, renderer), 'orchestrator')
    assert 'waiting' in row
    assert '0%' in row and '0M' in row
    assert '0:47' in row


def test_main_waiting_on_a_top_level_subagent_shows_zero_resources_and_timer(
    monkeypatch: pytest.MonkeyPatch,
    renderer, build_view, make_sub,
) -> None:
    child = make_sub('worker', start_ago=63)
    row = _agent_line(_lines(build_view([child], ()), 160, renderer), 'main')
    assert 'waiting' in row
    assert '0%' in row and '0M' in row
    assert '1:03' in row


def test_parent_running_a_command_is_not_waiting(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub, make_shell_command) -> None:
    parent = make_sub('orchestrator', commands=(('cargo build', 95),))
    parent.last_activity = ('tool_use', 'Bash', {'command': 'cargo build'})
    child = make_sub('worker', parent_id=parent.agent_id, start_ago=47)
    view = build_view([parent, child], (make_shell_command('cargo build', background=False, elapsed=95),))
    row = _agent_line(_lines(view, 160, renderer), 'orchestrator')
    assert 'Bash[cargo build]' in row
    assert 'waiting' not in row


def test_running_agent_with_no_live_command_falls_back_to_thinking(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub) -> None:
    # The transcript still carries the previous Bash tool_use as its last
    # activity; with no live process the agent is processing, not still running
    # that tool.
    sub = make_sub('worker-a')
    sub.last_activity = ('tool_use', 'Bash', {'command': 'cargo test'})
    lines = _lines(build_view([sub]), 160, renderer)
    row = _agent_line(lines, 'worker-a')
    assert 'thinking' in row
    assert '0%' in row and '0M' in row
    assert re.search(r'0:0[1-3]', row)


def test_multiple_commands_aggregate_and_show_plus_n(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub, make_shell_command) -> None:
    sub = make_sub('worker-a', commands=(('cargo build', 95), ('cargo test', 120)))
    sub.last_activity = ('tool_use', 'Bash', {'command': 'cargo test'})
    cmds = (
        make_shell_command('cargo build', elapsed=95, cpu=5.0, rss_kb=20 * 1024),
        make_shell_command('cargo test', elapsed=120, cpu=10.0, rss_kb=30 * 1024),
    )
    row = _agent_line(_lines(build_view([sub], cmds), 160, renderer), 'worker-a')
    assert 'Bash[cargo test] +1' in row
    assert '15%' in row
    assert '2:00' in row


def test_separate_shell_commands_section_is_hidden(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub, make_shell_command) -> None:
    subs = [make_sub('worker-a'), make_sub('worker-b')]
    cmds = (make_shell_command('make dev'), make_shell_command('cargo build'), make_shell_command('sleep 5'))
    lines = _lines(build_view(subs, cmds), 160, renderer)
    assert not any('shell commands' in line for line in lines)
    assert not any(ICON_TERMINAL in line for line in lines)
    assert 'bg' not in '\n'.join(lines)


def test_unattributed_command_stays_on_main_row(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub, make_shell_command) -> None:
    sub = make_sub('worker-a', commands=(('cargo build', 95),))
    sub.last_activity = ('tool_use', 'Bash', {'command': 'cargo build'})
    subs = [sub]
    cmds = (make_shell_command('cargo build', elapsed=95), make_shell_command('make dev', elapsed=120))
    lines = _lines(build_view(subs, cmds), 160, renderer)
    assert 'Bash[make dev]' in _agent_line(lines, 'main')
    assert 'Bash[cargo build]' in _agent_line(lines, 'worker-a')


def test_current_non_bash_tool_call_is_shown_even_with_owned_background_bash(
    monkeypatch: pytest.MonkeyPatch,
    renderer, build_view, make_sub, make_shell_command,
) -> None:
    # A background/long-running Bash process must not hide what the agent is
    # doing now: the activity column carries the current Write call, while the
    # resource columns still reflect the owned process.
    sub = make_sub('worker-a', commands=(('cargo build', 95),))
    sub.last_activity = ('tool_use', 'Write', {'file_path': '/repo/src/main.py'})
    cmds = (make_shell_command('cargo build', elapsed=95, cpu=12.0, rss_kb=100 * 1024),)
    row = _agent_line(_lines(build_view([sub], cmds), 160, renderer), 'worker-a')
    assert 'Write[main.py]' in row
    assert 'Bash[' not in row
    assert '12%' in row and '100M' in row and '1:35' in row


def test_thinking_is_not_masked_by_an_owned_background_bash_process(
    monkeypatch: pytest.MonkeyPatch,
    renderer, build_view, make_sub, make_shell_command,
) -> None:
    sub = make_sub('worker-a', commands=(('cargo build', 95),), thinking_s=27)
    cmds = (make_shell_command('cargo build', elapsed=95, cpu=12.0, rss_kb=100 * 1024),)
    row = _agent_line(_lines(build_view([sub], cmds), 160, renderer), 'worker-a')
    assert 'thinking' in row
    assert 'Bash[' not in row
    # The process still drives the resource columns.
    assert '12%' in row and '100M' in row


def test_current_bash_call_shows_the_live_child_command(
    monkeypatch: pytest.MonkeyPatch,
    renderer, build_view, make_sub, make_shell_command,
) -> None:
    sub = make_sub('worker-a', commands=(('cargo build', 95),))
    sub.last_activity = ('tool_use', 'Bash', {'command': 'cargo build'})
    cmd = make_shell_command(
        'cargo build', background=False, elapsed=95, cpu=12.0, rss_kb=6 * 1024,
        live_command='rustc --crate-name yas',
    )
    row = _agent_line(_lines(build_view([sub], (cmd,)), 160, renderer), 'worker-a')
    assert 'Bash[rustc --crate-name yas]' in row
    assert 'cargo build' not in row


@pytest.mark.parametrize(
    ('tool', 'tool_input', 'shown'),
    (
        ('Read',  {'file_path': '/repo/src/main.py'}, 'Read[main.py]'),
        ('Write', {'file_path': '/repo/src/main.py'}, 'Write[main.py]'),
        ('Edit',  {'file_path': '/repo/src/main.py'}, 'Edit[main.py]'),
        ('Grep',  {'pattern': 'def main'}, 'Grep[def main]'),
    ),
)
def test_main_current_non_bash_tool_call_is_shown_even_with_owned_background_bash(
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    tool_input: dict[str, object],
    shown: str,
    renderer, build_view, make_shell_command,
) -> None:
    # The background Bash process must not hide what main is doing now: the
    # activity column carries the current tool call, while cpu/mem/time still
    # reflect the owned process.
    activity = MainActivity(
        first_ts=NOW - 300, kind='tool_use', since=NOW - 1, mtime=NOW - 1,
        activity=('tool_use', tool, tool_input),
    )
    cmds = (make_shell_command('cargo build', elapsed=95, cpu=12.0, rss_kb=100 * 1024),)
    row = _agent_line(_lines(build_view([], cmds, activity=activity), 160, renderer), 'main')
    assert shown in row
    assert 'Bash[' not in row
    assert '12%' in row and '100M' in row and '1:35' in row


def test_main_current_bash_call_shows_the_live_child_command(
    monkeypatch: pytest.MonkeyPatch,
    renderer, build_view, make_shell_command,
) -> None:
    activity = MainActivity(
        first_ts=NOW - 300, kind='tool_use', since=NOW - 1, mtime=NOW - 1,
        activity=('tool_use', 'Bash', {'command': 'cargo build'}),
    )
    cmd = make_shell_command(
        'cargo build', background=False, elapsed=95, cpu=12.0, rss_kb=6 * 1024,
        live_command='rustc --crate-name yas',
    )
    row = _agent_line(_lines(build_view([], (cmd,), activity=activity), 160, renderer), 'main')
    assert 'Bash[rustc --crate-name yas]' in row
    assert 'cargo build' not in row


def test_main_thinking_is_not_masked_by_an_owned_background_bash_process(
    monkeypatch: pytest.MonkeyPatch,
    renderer, build_view, make_shell_command,
) -> None:
    activity = MainActivity(
        first_ts=NOW - 300, kind='thinking', since=NOW - 12, mtime=NOW - 1,
        activity=('thinking', '', {}),
    )
    cmds = (make_shell_command('cargo build', elapsed=95, cpu=12.0, rss_kb=100 * 1024),)
    row = _agent_line(_lines(build_view([], cmds, activity=activity), 160, renderer), 'main')
    assert 'thinking' in row
    assert 'Bash[' not in row
    # The owned process still drives the resource columns (and their timers).
    assert '12%' in row and '100M' in row and '1:35' in row


def test_labels_mark_the_agent_and_resource_columns(monkeypatch: pytest.MonkeyPatch, renderer, build_view, make_sub, make_shell_command) -> None:
    sub = make_sub('worker-a', commands=(('cargo build', 95),))
    sub.last_activity = ('tool_use', 'Bash', {'command': 'cargo build'})
    view = build_view([sub], (make_shell_command('cargo build', elapsed=95),), labels=True)
    lines = _lines(view, 160, renderer)
    sep = next(line for line in lines if 'ᵃᵍᵉⁿᵗ' in line)
    assert 'ᶜᵖᵘ' in sep and 'ᵐᵉᵐ' in sep and 'ᵗⁱᵐᵉ' in sep


def test_older_cached_fold_without_activity_timestamp_is_refolded(tmp_home: Path) -> None:
    sdir = tmp_home / '.claude' / 'projects' / '-home-u-p' / 'sess' / 'subagents'
    sdir.mkdir(parents=True)
    (sdir / 'agent-a1.meta.json').write_text(json.dumps({'agentType': 'Explore', 'description': 'd'}))
    thinking_ts = NOW - 27
    jsonl = sdir / 'agent-a1.jsonl'
    jsonl.write_text(json.dumps({
        'type': 'assistant',
        'timestamp': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(thinking_ts)),
        'message': {
            'id': 'msg-think',
            'role': 'assistant',
            'usage': {'input_tokens': 10, 'cache_creation_input_tokens': 0,
                      'cache_read_input_tokens': 0, 'output_tokens': 5},
            'content': [{'type': 'thinking', 'thinking': 'pondering'}],
        },
    }) + '\n')

    cache = TranscriptCache('sess')
    subs = subagents_mod.RunningSubagents.from_session('sess', '/home/u/p', now=NOW, cache=cache).subagents
    assert subs[0].last_activity[0] == 'thinking'
    assert subs[0].last_activity_ts > 0

    rec = next(iter(cache._entries[str(jsonl)]['fold']['parse'].values()))
    rec['state']['cur'].pop('ts', None)
    rec.pop('ver', None)
    cache.save()

    reloaded = TranscriptCache.load('sess')
    rebuilt = subagents_mod.RunningSubagents.from_session('sess', '/home/u/p', now=NOW, cache=reloaded).subagents
    assert rebuilt[0].last_activity[0] == 'thinking'
    assert rebuilt[0].last_activity_ts > 0
    new_rec = next(iter(reloaded._entries[str(jsonl)]['fold']['parse'].values()))
    assert 'ts' in new_rec['state']['cur']


def test_main_agent_id_is_reserved() -> None:
    assert MAIN_AGENT_ID == '__main__'


@pytest.mark.parametrize('width', (70, 140, 160))
def test_main_only_row_keeps_the_labelled_resource_columns(width: int, renderer, build_view) -> None:
    lines = _lines(build_view([], labels=True), width, renderer)
    sep = next(line for line in lines if 'ᵃᵍᵉⁿᵗ' in line)
    assert 'ᶜᵖᵘ' in sep and 'ᵐᵉᵐ' in sep and 'ᵗⁱᵐᵉ' in sep
    assert {_visible_width(line) for line in lines} == {width}


def test_main_only_labels_sit_at_the_same_columns_as_with_subagents(renderer, build_view, make_sub, make_shell_command) -> None:
    sub = make_sub('worker-a', commands=(('cargo build', 95),))
    cohort = build_view([sub], (make_shell_command('cargo build', elapsed=95),), labels=True)
    cols = {}
    for name, view in (('main', build_view([], labels=True)), ('cohort', cohort)):
        sep = next(line for line in _lines(view, 160, renderer) if 'ᵃᵍᵉⁿᵗ' in line)
        cols[name] = [sep.index(label) for label in ('ᵐᵉᵐ', 'ᵗⁱᵐᵉ')]
    assert cols['main'] == cols['cohort']


def test_main_only_row_without_labels_has_no_empty_resource_columns(renderer, build_view) -> None:
    lines = _lines(build_view([], labels=False), 160, renderer)
    assert not any('ᵐᵉᵐ' in line for line in lines)


def _label_cols(view: SessionView, renderer: Renderer, width: int = 160) -> dict[str, int]:
    sep = next(line for line in _lines(view, width, renderer) if 'ᵃᵍᵉⁿᵗ' in line)
    names = {'tokens': 'ᵗᵒᵏᵉⁿˢ', 'loc': 'ˡᵒᶜ', 'cpu': 'ᶜᵖᵘ', 'mem': 'ᵐᵉᵐ', 'time': 'ᵗⁱᵐᵉ'}
    return {name: sep.index(glyphs) for name, glyphs in names.items() if glyphs in sep}


def test_main_only_row_labels_tokens_loc_cpu_mem_time(renderer, build_view) -> None:
    assert set(_label_cols(build_view([], labels=True), renderer)) == {'tokens', 'loc', 'cpu', 'mem', 'time'}


def test_cohort_row_labels_tokens_loc_cpu_mem_time(renderer, build_view, make_sub, make_shell_command) -> None:
    sub = make_sub('worker-a', commands=(('cargo build', 95),))
    view = build_view([sub], (make_shell_command('cargo build', elapsed=95),), labels=True)
    assert set(_label_cols(view, renderer)) == {'tokens', 'loc', 'cpu', 'mem', 'time'}


_LABEL_GLYPHS = {
    'tokens': 'ᵗᵒᵏᵉⁿˢ', 'tok': 'ᵗᵒᵏ', 'loc': 'ˡᵒᶜ', 'cpu': 'ᶜᵖᵘ', 'mem': 'ᵐᵉᵐ', 'time': 'ᵗⁱᵐᵉ',
    'command': 'ᶜᵒᵐᵐᵃⁿᵈ',
}


def _label_spans(sep: str) -> dict[str, tuple[int, int]]:
    'Visible column span (first, last) of each agent label on the border row.'
    spans = {}
    for name, glyphs in _LABEL_GLYPHS.items():
        if name == 'tok' and _LABEL_GLYPHS['tokens'] in sep:
            continue
        if glyphs in sep:
            first = _visible_width(sep[:sep.index(glyphs)])
            spans[name] = (first, first + len(glyphs) - 1)
    return spans


def _agent_geometry(view: SessionView, renderer: Renderer, width: int):
    'Label spans plus the visible columns of the main row `·` separators.'
    lines = _lines(view, width, renderer)
    index = next(i for i, line in enumerate(lines) if 'ᵃᵍᵉⁿᵗ' in line)
    main = lines[index + 1]
    dots = [_visible_width(main[:i]) for i, ch in enumerate(main) if ch == '·']
    return _label_spans(lines[index]), dots, main


def _cohort(make_sub, description: str = 'Add labels to the main-only agent row'):
    return [make_sub('yas-editor', description=description, billed_in=61000, jsonl_path='/p/a.jsonl')]


def _with_lines(view: SessionView, read: int, changed: int) -> SessionView:
    view.__dict__['tool_counts'] = ToolCounts(main_lines=(read, changed), per_agent={'/p/a.jsonl': (read, changed)})
    return view


def _assert_labels_over_data(spans: dict[str, tuple[int, int]], dots: list[int], *, command: bool = True) -> None:
    'Dots are `[name, stats, lines, activity]`: the tokens field is 5 columns after the stats dot.'
    stats, lines, activity = dots[-3], dots[-2], dots[-1]
    tokens = spans.get('tokens') or spans['tok']
    assert tokens[1] <= stats + 7 and tokens[0] >= stats + 1
    assert len(set(range(tokens[0], tokens[1] + 1)) & set(range(stats + 2, stats + 7))) >= 2
    assert lines + 2 <= spans['loc'][0] <= lines + 2 + 2 * 5
    if command:
        assert activity + 2 <= spans['command'][0] <= activity + 10


@pytest.mark.parametrize('width', (70, 140, 160))
def test_main_only_labels_sit_over_their_data(width: int, renderer, build_view) -> None:
    spans, dots, main = _agent_geometry(build_view([], labels=True), renderer, width)
    assert len(dots) == 4
    _assert_labels_over_data(spans, dots)
    stats = dots[1]
    # Right-aligned over the 5-column tokens field; one column right when an
    # elbow of the row above sits on the left-most column of that span.
    assert spans['tokens'] == (stats + 1, stats + 6) or (width > 100 and spans['tokens'] == (stats + 2, stats + 7))
    assert spans['loc'][0] == dots[2] + 2
    if width == 70:
        assert spans['command'][0] == dots[3] + 2


@pytest.mark.parametrize('width', (140, 160, 200))
@pytest.mark.parametrize('nsub', (1, 3))
def test_cohort_labels_sit_over_their_data(width: int, nsub: int, renderer, build_view, make_sub, make_shell_command) -> None:
    subs = [make_sub(f'yas-editor{i}', description='Add labels to the main-only agent row', billed_in=61000,
                     jsonl_path=f'/p/{i}.jsonl') for i in range(nsub)]
    cmds = (make_shell_command('make dev', elapsed=120, cpu=5.0, rss_kb=20 * 1024),)
    view = build_view(subs, cmds, labels=True)
    view.__dict__['tool_counts'] = ToolCounts(
        main_lines=(1234, 56), per_agent={f'/p/{i}.jsonl': (1360, 90) for i in range(nsub)},
    )
    spans, dots, main = _agent_geometry(view, renderer, width)
    _assert_labels_over_data(spans, dots)
    for name, pattern in (('cpu', r'\d+%'), ('mem', r'\d+M'), ('time', r'\d+:\d\d(?= ·)')):
        end = _visible_width(main[:re.search(pattern, main).end()]) - 1
        assert spans[name][1] == end, name


@pytest.mark.parametrize('width', range(100, 200))
@pytest.mark.parametrize('description', ('x', 'Add labels to the main-only agent row'))
def test_tokens_label_stays_whole_over_its_field_across_widths(width: int, description: str, renderer, build_view, make_sub, make_shell_command) -> None:
    # A one-word description puts an elbow of the cost row above in or beside
    # the tokens field at some widths. The label is never shortened to 'tok'
    # and never moved off its data for that: it is drawn at its anchor, over
    # the elbow when need be.
    cmds = (make_shell_command('make dev', elapsed=120, cpu=5.0, rss_kb=20 * 1024),)
    view = _with_lines(build_view(_cohort(make_sub, description), cmds, labels=True), 0, 0)
    spans, dots, _ = _agent_geometry(view, renderer, width)
    assert 'tokens' in spans
    assert 'tok' not in spans
    stats = dots[-3]
    first, last = spans['tokens']
    # Right-aligned on the 5-column field, free to slide one column either side.
    assert stats + 1 <= first <= stats + 2
    assert last <= stats + 7
    _assert_labels_over_data(spans, dots)


def test_command_label_is_present_over_the_activity_column(renderer, build_view, make_sub, make_shell_command) -> None:
    cmds = (make_shell_command('make dev', elapsed=120, cpu=5.0, rss_kb=20 * 1024),)
    for view in (build_view([], labels=True), build_view(_cohort(make_sub), cmds, labels=True)):
        assert 'command' in _geometry_spans(view, renderer)


def _geometry_spans(view: SessionView, renderer: Renderer, width: int = 160) -> dict[str, tuple[int, int]]:
    return _agent_geometry(view, renderer, width)[0]


def test_labels_off_has_no_agent_labels(renderer, build_view) -> None:
    lines = _lines(build_view([], labels=False), 160, renderer)
    assert not any(glyphs in line for glyphs in _LABEL_GLYPHS.values() for line in lines)


@pytest.mark.parametrize('width', range(100, 200, 3))
def test_main_only_header_keeps_every_label_whatever_the_row_above(width: int, renderer, build_view) -> None:
    # The elbow of the row above lands on a different column of the header as
    # the width changes; no label is dropped or shortened because of it.
    lines = _lines(build_view([], labels=True), width, renderer)
    header = next(line for line in lines if 'ᵃᵍᵉⁿᵗ' in line)
    for name in ('tokens', 'loc', 'cpu', 'mem', 'time', 'command'):
        assert _LABEL_GLYPHS[name] in header, name
    assert ELLIPSIS not in header
    assert _visible_width(header) == _visible_width(lines[0])  # border width unchanged
