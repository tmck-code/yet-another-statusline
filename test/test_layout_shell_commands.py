import re
import time

import pytest

import yas.layout as layout
from helper import strip_ansi
from yas.config import Config
from yas.constants import ICON_TERMINAL
from yas.info import SessionView
from yas.info.tasks import Task, TaskList
from yas.render.text import _visible_width
from yas.renderer import Renderer
from yas.tokens import TickRecord, TokenLog

WIDTHS = (80, 140)
DEFAULT_COMMAND_SPECS = (
    ('uv run pytest -q', {}),
    ('make demo/img', {'background': False, 'elapsed': 8}),
    ('tail -f /tmp/server.log', {'elapsed': 840}),
)


@pytest.fixture
def default_cmds(make_shell_command):
    return tuple(make_shell_command(command, **kw) for command, kw in DEFAULT_COMMAND_SPECS)


@pytest.fixture
def setup(make_view, make_subagent, default_cmds):
    def make(
        *, subs: int = 2, cmds=None, labels: bool = False, activity: str = 'pytest',
    ) -> SessionView:
        sub_list = [
            make_subagent(f'agent{i}', activity=activity, start_ago=10, mtime_ago=5)
            for i in range(subs)
        ]
        return make_view(
            cfg      = Config(labels=labels),
            subs     = sub_list,
            commands = default_cmds if cmds is None else tuple(cmds),
        )
    return make


def _build(view: SessionView, width: int, renderer: Renderer) -> layout.LayoutSpec:
    tick = TickRecord(token_log=TokenLog(), day_cost=0.0, tok_rate=0)
    if width >= 120:
        return layout.build_wide(view, tick, width, renderer)
    return layout.build_narrow(view, width, renderer)


def _plain(spec: layout.LayoutSpec) -> list[str]:
    return [strip_ansi(row.content) for row in spec.rows if row.kind == 'content']


def _rendered(view: SessionView, width: int, renderer: Renderer) -> list[str]:
    return [strip_ansi(line) for line in layout.render_layout(_build(view, width, renderer), renderer)]


_MAIN_ROW_RE = re.compile(r'\d+:\d\d\s+main\b')


def _has_main_row(lines: list[str]) -> bool:
    'True when a row is the synthetic main row: its name field reads `main`.'
    return any(_MAIN_ROW_RE.search(line) for line in lines)


# --- The standalone section is suppressed in regular layouts ----------------

@pytest.mark.parametrize('subs', (0, 2))
@pytest.mark.parametrize('width', (80, 140, 200))
def test_standalone_shell_section_suppressed_in_regular_layouts(
    width: int, subs: int, renderer, setup,
) -> None:
    lines = _rendered(setup(subs=subs), width, renderer)
    assert {_visible_width(line) for line in lines} == {width}
    assert not any(ICON_TERMINAL in line or 'shell commands' in line for line in lines)
    assert _has_main_row(lines)



@pytest.mark.parametrize('width', WIDTHS)
def test_no_subagents_draws_main_row_only(width: int, renderer, setup) -> None:
    lines = _rendered(setup(subs=0), width, renderer)
    assert sum(bool(_MAIN_ROW_RE.search(line)) for line in lines) == 1
    assert not any('agent' in line for line in lines)
    assert not any(ICON_TERMINAL in line or 'shell commands' in line for line in lines)


@pytest.mark.parametrize('subs', (0, 2))
@pytest.mark.parametrize('width', (140, 200))
def test_regular_layout_rows_share_visible_width(
    width: int, subs: int, renderer, setup,
) -> None:
    lines = _rendered(setup(subs=subs, labels=True), width, renderer)
    assert {_visible_width(line) for line in lines} == {width}


def test_main_row_sits_beside_a_plan_and_subagents(renderer, setup) -> None:
    view = setup()
    now = time.time()
    view.__dict__['tasks'] = TaskList(
        tasks=[Task(id=1, subject='plan item', active_form='doing plan item',
                    status='in_progress', started_at=now - 10)],
        last_event_ts=now - 5,
    )
    lines = _rendered(view, 140, renderer)
    assert {_visible_width(line) for line in lines} == {140}
    assert _has_main_row(lines)
    assert not any(ICON_TERMINAL in line or 'shell commands' in line for line in lines)
