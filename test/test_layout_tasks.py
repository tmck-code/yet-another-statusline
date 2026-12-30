import json
import time
from pathlib import Path

import pytest

import yas.layout as layout
import yas.renderer as renderer_mod
import yas.session as session_mod
import yas.info.tasks as tasks_mod
import yas.info.subagents as subagents_mod
from yas.config import Config
from yas.constants import BOX_T_DOWN, BOX_T_UP, BOX_V, TASKS_SIDE_MIN_WIDTH
from yas.info import SessionView
from yas.render.text import _visible_width
from yas.tokens import TickRecord, TokenLog
from helper import strip_ansi

_r = renderer_mod.Renderer()
SESSION = (Path(__file__).parent.parent / 'ops'
           / 'session-info-example.json')

# Stub task lines emitted by task_row; chosen to be ANSI-free and unlikely to
# collide with any other content row prefix in the layout.
STUB_LINES = ['TASKLINE_HDR', 'TASKLINE_ITEM_1', 'TASKLINE_ITEM_2', 'TASKLINE_COLLAPSE']


def _view() -> SessionView:
    session = session_mod.SessionInfo.from_dict(json.loads(SESSION.read_text()))
    return SessionView(session, Config())


def _spec(builder, width: int) -> layout.LayoutSpec:
    """Run a builder, injecting the TickRecord that build_wide needs."""
    view = _view()
    if builder is layout.build_wide:
        return builder(view, TickRecord(token_log=TokenLog(), day_cost=0.0, tok_rate=0), width, _r)
    return builder(view, width, _r)


def _no_subagents(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subagents_mod.RunningSubagents, 'from_session',
        classmethod(lambda cls, sid, pdir, **kwargs: subagents_mod.RunningSubagents(subagents=[])),
    )


def _stub_tasks(monkeypatch: pytest.MonkeyPatch, *, visible: bool, lines: list[str]) -> None:
    """Stub TaskList.from_session → a list, is_visible → `visible`, and
    task_row → the fixed `lines` so the builder wiring is exercised in
    isolation from the renderer / parser units."""
    monkeypatch.setattr(
        tasks_mod.TaskList, 'from_session',
        classmethod(lambda cls, path, **kwargs: tasks_mod.TaskList()),
    )
    monkeypatch.setattr(tasks_mod.TaskList, 'is_visible', lambda self, now=None: visible)
    monkeypatch.setattr(renderer_mod.Renderer, 'task_row', lambda self, tasks, width, *, compact=False: list(lines))


def _task_rows(spec: layout.LayoutSpec) -> list[layout.RowSpec]:
    return [
        row for row in spec.rows
        if row.kind == 'content' and strip_ansi(row.content) in STUB_LINES
    ]


# --- build_wide -------------------------------------------------------------

def test_build_wide_visible_emits_one_content_row_per_line(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_subagents(monkeypatch)
    _stub_tasks(monkeypatch, visible=True, lines=STUB_LINES)
    spec = _spec(layout.build_wide, 140)
    # The always-present main row sits to the right of the checklist, so each
    # task line is padded to its column before the divider.
    plain = [strip_ansi(r.content) for r in spec.rows if r.kind == 'content']
    task_lines = [p for p in plain if p.lstrip().startswith('TASKLINE')]
    assert [p.startswith(line) for p, line in zip(task_lines, STUB_LINES)] == [True] * len(STUB_LINES)
    assert len(task_lines) == len(STUB_LINES)


def test_build_wide_not_visible_emits_no_task_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_subagents(monkeypatch)
    _stub_tasks(monkeypatch, visible=False, lines=STUB_LINES)
    spec = _spec(layout.build_wide, 140)
    assert _task_rows(spec) == []


# --- side by side / hidden --------------------------------------------------

def _visible_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    'A real checklist, rendered by the real `task_row`.'
    now   = time.time()
    items = [
        tasks_mod.Task(1, 'Write the predicate', '', 'completed', now - 90, now - 30),
        tasks_mod.Task(2, 'Zip the columns under a subject long enough to truncate ✅', '', 'in_progress', now - 30),
        tasks_mod.Task(3, 'Test', '', 'pending'),
    ]
    monkeypatch.setattr(
        tasks_mod.TaskList, 'from_session',
        classmethod(lambda cls, path, **kwargs: tasks_mod.TaskList(tasks=items)),
    )
    monkeypatch.setattr(tasks_mod.TaskList, 'is_visible', lambda self, now=None: True)


def _render_wide(width: int, *, labels: bool = True) -> list[str]:
    view = SessionView(_view().session, Config(labels=labels))
    spec = layout.build_wide(view, TickRecord(token_log=TokenLog(), day_cost=0.0, tok_rate=0), width, _r)
    return '\n'.join(strip_ansi(line) for line in layout.render_layout(spec, _r)).split('\n')


def test_tasks_fit_beside_agents_threshold() -> None:
    assert [layout.tasks_fit_beside_agents(w) for w in (80, TASKS_SIDE_MIN_WIDTH - 1, TASKS_SIDE_MIN_WIDTH, 220)] == [
        False, False, True, True,
    ]


@pytest.mark.parametrize('labels', [False, True])
@pytest.mark.parametrize('width', [TASKS_SIDE_MIN_WIDTH, 160, 220])
def test_build_wide_draws_tasks_beside_agents(monkeypatch: pytest.MonkeyPatch, width: int, labels: bool) -> None:
    _no_subagents(monkeypatch)
    _visible_tasks(monkeypatch)
    lines = _render_wide(width, labels=labels)
    assert {_visible_width(line) for line in lines} == {width}
    # The task header shares its row with the main agent row, after the divider.
    top = next(i for i, line in enumerate(lines) if '1/3' in line)
    left, main = lines[top][1:].split(BOX_V, 1)
    assert 'main' in main
    divider = len(left) + 1
    assert {line[divider] for line in lines[top:-1]} == {BOX_V}
    assert (lines[top - 1][divider], lines[-1][divider]) in [
        (above, BOX_T_UP) for above in (BOX_T_DOWN, '┼', '┬')
    ]


@pytest.mark.parametrize('width', [80, TASKS_SIDE_MIN_WIDTH - 1])
def test_build_wide_hides_tasks_when_too_narrow(monkeypatch: pytest.MonkeyPatch, width: int) -> None:
    _no_subagents(monkeypatch)
    _visible_tasks(monkeypatch)
    lines = _render_wide(width)
    assert not any('1/3' in line or 'Write the' in line for line in lines)
    assert any('main' in line for line in lines)
    assert {_visible_width(line) for line in lines} == {width}


def test_build_wide_every_width_is_exact_with_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_subagents(monkeypatch)
    _visible_tasks(monkeypatch)
    bad = [w for w in range(80, 221) if any(_visible_width(line) != w for line in _render_wide(w))]
    assert bad == []


# --- build_medium -----------------------------------------------------------

def test_build_medium_visible_emits_full_list(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_subagents(monkeypatch)
    _stub_tasks(monkeypatch, visible=True, lines=STUB_LINES)
    spec = _spec(layout.build_medium, 120)
    rows = _task_rows(spec)
    assert [strip_ansi(r.content) for r in rows] == STUB_LINES


def test_build_medium_calls_task_row_non_compact(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_subagents(monkeypatch)
    seen: list[bool] = []

    def _spy(self: renderer_mod.Renderer, tasks: tasks_mod.TaskList, width: int, *, compact: bool = False) -> list[str]:
        seen.append(compact)
        return list(STUB_LINES)

    monkeypatch.setattr(
        tasks_mod.TaskList, 'from_session', classmethod(lambda cls, path, **kwargs: tasks_mod.TaskList()),
    )
    monkeypatch.setattr(tasks_mod.TaskList, 'is_visible', lambda self, now=None: True)
    monkeypatch.setattr(renderer_mod.Renderer, 'task_row', _spy)
    _spec(layout.build_medium, 120)
    assert seen == [False]  # D7: medium shows the FULL list, not compact


def test_build_medium_not_visible_emits_no_task_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_subagents(monkeypatch)
    _stub_tasks(monkeypatch, visible=False, lines=STUB_LINES)
    spec = _spec(layout.build_medium, 120)
    assert _task_rows(spec) == []


# --- build_narrow -----------------------------------------------------------

def test_build_narrow_visible_emits_single_compact_line(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_subagents(monkeypatch)
    # compact path: task_row returns exactly one line
    _stub_tasks(monkeypatch, visible=True, lines=['TASKLINE_HDR'])
    spec = _spec(layout.build_narrow, 44)
    rows = _task_rows(spec)
    assert [strip_ansi(r.content) for r in rows] == ['TASKLINE_HDR']


def test_build_narrow_calls_task_row_compact(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_subagents(monkeypatch)
    seen: list[bool] = []

    def _spy(self: renderer_mod.Renderer, tasks: tasks_mod.TaskList, width: int, *, compact: bool = False) -> list[str]:
        seen.append(compact)
        return ['TASKLINE_HDR']

    monkeypatch.setattr(
        tasks_mod.TaskList, 'from_session', classmethod(lambda cls, path, **kwargs: tasks_mod.TaskList()),
    )
    monkeypatch.setattr(tasks_mod.TaskList, 'is_visible', lambda self, now=None: True)
    monkeypatch.setattr(renderer_mod.Renderer, 'task_row', _spy)
    _spec(layout.build_narrow, 44)
    assert seen == [True]  # D7: below the side-by-side threshold, narrow shows the compact line


def test_build_narrow_not_visible_emits_no_task_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_subagents(monkeypatch)
    _stub_tasks(monkeypatch, visible=False, lines=['TASKLINE_HDR'])
    spec = _spec(layout.build_narrow, 80)
    assert _task_rows(spec) == []
