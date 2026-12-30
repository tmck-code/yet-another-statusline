'The narrow and medium context row draws the same bar as wide row 2.'
import json
import re
from pathlib import Path
from typing import Callable

import pytest

import yas.layout as layout
import yas.renderer as renderer
import yas.session as session_mod
from helper import strip_ansi
from yas.compact_window import auto_compact_window
from yas.config import Config
from yas.constants import GLYPH_CTX_MARKER, MEDIUM_WIDTH, MIN_WIDTH, NARROW_WIDTH
from yas.info import SessionView
from yas.render.text import _visible_width

SESSION = Path(__file__).parent.parent / 'ops' / 'session-info-example.json'
R       = renderer.Renderer()
SOFT    = 150_000
BG      = re.compile(r'\x1b\[48;2;(\d+;\d+;\d+)m')

# Both ends of each layout's width range.
CASES: list[tuple[Callable[..., layout.LayoutSpec], int]] = [
    (layout.build_narrow, MIN_WIDTH), (layout.build_narrow, NARROW_WIDTH - 1),
    (layout.build_medium, NARROW_WIDTH), (layout.build_medium, MEDIUM_WIDTH - 1),
]


def _view(cfg: Config, used: int) -> SessionView:
    info = json.loads(SESSION.read_text())
    info['session_id'] = ''
    info['context_window']['current_usage'] = {'input_tokens': used}
    return SessionView(session_mod.SessionInfo.from_dict(info), cfg, now=1_000_000.0)


def _row(build: Callable[..., layout.LayoutSpec], width: int, cfg: Config, used: int) -> tuple[str, str]:
    'The context row (the last content row) as drawn, and its content.'
    spec    = build(_view(cfg, used), width, R, SOFT)
    content = [r.content for r in spec.rows if r.kind == 'content'][-1]
    lines   = layout.render_layout(spec, R)
    return next(ln for ln in reversed(lines) if content in ln), content


@pytest.mark.parametrize('build, width', CASES)
def test_row_is_the_wide_bar_at_the_cell_width(build: Callable[..., layout.LayoutSpec], width: int) -> None:
    cfg     = Config(context_state=True)
    view    = _view(cfg, 30_000)
    ctx     = view.session.context_window
    bar_w   = min(cfg.context_bar_max_width, width - 4 - 2)  # 2: icon and its blank
    line, content = _row(build, width, cfg, 30_000)
    assert content == R.context_line(
        ctx, bar_w, auto_compact_window(ctx.context_window_size, view.session.model.id), SOFT,
        state_labels=cfg.context_labels,
    )
    assert _visible_width(line) == width
    plain = strip_ansi(line)
    assert GLYPH_CTX_MARKER in plain
    assert cfg.context_labels[0] in plain
    assert '30.0K (15%)' in plain


@pytest.mark.parametrize('build, width', CASES)
def test_row_has_colour_bands(build: Callable[..., layout.LayoutSpec], width: int) -> None:
    _, content = _row(build, width, Config(), 195_000)
    assert len(set(BG.findall(content))) >= 3


@pytest.mark.parametrize('build, width', CASES)
def test_word_is_shed_before_the_percent_and_markers_stay(
    build: Callable[..., layout.LayoutSpec], width: int,
) -> None:
    labels = tuple(f'{n}' * 80 for n in 'abcde')  # no bar is long enough for these
    _, on  = _row(build, width, Config(context_state=True, context_labels=labels), 30_000)
    _, off = _row(build, width, Config(), 30_000)
    assert on == off
    assert '30.0K (15%)' in strip_ansi(on)
    assert GLYPH_CTX_MARKER in strip_ansi(on)


@pytest.mark.parametrize('build, width', CASES)
def test_bar_respects_the_cap(build: Callable[..., layout.LayoutSpec], width: int) -> None:
    _, content = _row(build, width, Config(context_bar_max_width=20), 30_000)
    assert _visible_width(content) == 22
