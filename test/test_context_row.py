'Wide row 2: context text + bar, then the tokens, loc and skills+plugins cells.'
import json
from pathlib import Path

import pytest

import yas.layout as layout
import yas.renderer as renderer
import yas.session as session_mod
from helper import strip_ansi
from yas.config import Config
from yas.constants import CONTEXT_BAR_MIN_W, SKILLS_CELL_MIN_W, BarChars
from yas.info import SessionView
from yas.info.skills import LoadedSkills
from yas.info.transcript import TranscriptUsage
from yas.render.text import _visible_width, superscript
from yas.tokens import TickRecord, TokenLog

SESSION  = Path(__file__).parent.parent / 'ops' / 'session-info-example.json'
R        = renderer.Renderer()
PLAIN_BORDER = set('─┄┬┴┼')
SKILLS   = ['python-style', 'pytest-style', 'tmck-code-statusline']


def _info(context_tokens: int | None = None) -> dict[str, object]:
    info = json.loads(SESSION.read_text())
    # No session id: it is overlaid on the top border and would hide junctions.
    info['session_id'] = ''
    info['cwd']        = '/srv/projects/yet-another-statusline'
    if context_tokens is not None:
        info['context_window']['current_usage'] = {'input_tokens': context_tokens}
    return info


def _spec(cfg: Config, width: int, info: dict[str, object] | None = None, skills: list[str] = SKILLS) -> layout.LayoutSpec:
    view = SessionView(session_mod.SessionInfo.from_dict(info or _info()), cfg, now=1_000_000.0)
    view.__dict__['skills']           = LoadedSkills(skills)
    view.__dict__['transcript_usage'] = TranscriptUsage(
        input_tokens=155_800, cache_read_input_tokens=1_600_000, output_tokens=18_000,
    )
    log  = TokenLog(day_in=8_400_000, day_cache_read=216_600_000, day_out=1_500_000)
    tick = TickRecord(token_log=log, day_cost=41.88, tok_rate=0)
    return layout.build_wide(view, tick, width, R)


def _lines(spec: layout.LayoutSpec) -> list[str]:
    return [strip_ansi(ln) for ln in layout.render_layout(spec, R)]


def _cells(spec: layout.LayoutSpec) -> list[str]:
    'Row 2 split on its dividers: context first, then each cell.'
    return _lines(spec)[3][1:-1].split('│')


def _assert_square(spec: layout.LayoutSpec, width: int) -> None:
    lines = _lines(spec)
    assert {_visible_width(ln) for ln in lines} == {width}, width
    pill = spec.rows[0].pill
    hidden = range(pill.start - 1, width) if pill else range(0)
    # On the top border and the separator below row 2 a label may be written
    # over an elbow (borders.py `_overlay_labels`), so a junction position there
    # may hold a label glyph. The separator above row 2 (line 2) never does.
    def joins(at: int, c: int, chars: str, bar: bool) -> bool:
        line = lines[at]
        if not bar:
            return line[c] not in chars
        return line[c] in chars or (at != 2 and line[c] not in PLAIN_BORDER)

    # Row 1 (line 1), its separator (2), row 2 (3) and the separator below (4).
    for c in range(1, width - 1):
        rows = [(1, 0, 2), (3, 2, 4)]
        if c in hidden:
            # Under the pill its half blocks replace the borders above row 2.
            assert joins(4, c, '┴┼', lines[3][c] == '│'), (width, c)
            continue
        for row, above, below in rows:
            bar = lines[row][c] == '│'
            assert joins(above, c, '┬┼', bar), (width, row, c)
            assert joins(below, c, '┴┼', bar), (width, row, c)


@pytest.mark.parametrize('pill', [True, False])
@pytest.mark.parametrize('show_cost', [True, False])
@pytest.mark.parametrize('show_day_stats', [True, False])
@pytest.mark.parametrize('justify', [True, False])
@pytest.mark.parametrize('labels', [True, False])
def test_every_width_is_square_with_matched_junctions(
    labels: bool, justify: bool, show_day_stats: bool, show_cost: bool, pill: bool,
) -> None:
    cfg  = Config(labels=labels, justify=justify, show_day_stats=show_day_stats, show_cost=show_cost)
    info = _info()
    info['thinking'] = {'enabled': pill}
    info['effort']   = {'level': 'high' if pill else ''}
    for width in range(80, 201):
        _assert_square(_spec(cfg, width, info), width)


@pytest.mark.parametrize('show_icons', [True, False])
def test_cells_drop_skills_then_loc_then_tokens(show_icons: bool) -> None:
    cfg    = Config(show_icons=show_icons, context_state=True)
    counts = [len(_cells(_spec(cfg, width))) - 1 for width in range(80, 201)]
    assert counts == sorted(counts)
    assert set(counts) >= {1, 2, 3}
    for width in range(80, 201):
        cells = _cells(_spec(cfg, width))
        # One cell is tokens, two add loc, three add skills.
        assert len(cells) < 2 or '↓' in cells[1] or not show_icons
        assert len(cells) < 4 or 'python' in cells[3] or '…' in cells[3]


@pytest.mark.parametrize('show_icons', [True, False])
def test_bar_never_under_minimum_and_state_word_kept_while_cells_show(show_icons: bool) -> None:
    cfg   = Config(show_icons=show_icons, context_state=True)
    seen  = []
    for width in range(80, 201):
        cells = _cells(_spec(cfg, width))
        if len(cells) == 1:
            continue
        ctx  = session_mod.SessionInfo.from_dict(_info()).context_window
        text = R.context_line(
            ctx, state_labels=cfg.context_labels, state_thresholds=cfg.context_thresholds,
            show_icons=show_icons, model_id=session_mod.SessionInfo.from_dict(_info()).model.id, bar_w=0,
        )
        bar = _visible_width(cells[0]) - 3 - _visible_width(text)
        assert bar >= CONTEXT_BAR_MIN_W, width
        assert any(word in cells[0] for word in cfg.context_labels), width
        seen.append(bar)
    assert min(seen) == CONTEXT_BAR_MIN_W


def test_skills_cell_is_clipped_to_its_minimum_before_dropping() -> None:
    widths = [
        _visible_width(cells[3][1:-1])   # less the lead space and right margin
        for cells in (_cells(_spec(Config(), width)) for width in range(80, 201))
        if len(cells) == 4
    ]
    assert min(widths) == SKILLS_CELL_MIN_W


def test_skills_cell_stays_blank_without_skills_or_plugins() -> None:
    info = _info()
    info['workspace']['added_dirs'] = []
    info['workspace']['plugins']    = ''
    for width in range(80, 201):
        _assert_square(_spec(Config(labels=True), width, info, skills=[]), width)
    cells = _cells(_spec(Config(), 200, info, skills=[]))
    assert len(cells) == 4 and not cells[3].strip()


@pytest.mark.parametrize('width', [80, 110, 160, 200])
@pytest.mark.parametrize('show_icons', [True, False])
def test_full_context_branch_with_cells(width: int, show_icons: bool) -> None:
    info  = _info(context_tokens=990_000)
    spec  = _spec(Config(show_icons=show_icons, labels=True, context_state=True), width, info)
    cell  = _cells(spec)[0]
    ctx   = session_mod.SessionInfo.from_dict(info).context_window
    text  = R.context_line(
        ctx, state_labels=Config().context_labels, state_thresholds=Config().context_thresholds,
        show_icons=show_icons, model_id=session_mod.SessionInfo.from_dict(info).model.id, bar_w=0,
    )
    assert '100%' in cell and BarChars.EMPTY not in cell
    if len(_cells(spec)) > 1:
        assert _visible_width(cell) - 3 - _visible_width(text) >= CONTEXT_BAR_MIN_W
    _assert_square(spec, width)


@pytest.mark.parametrize('ratio', [0.0, 0.05, 0.5, 0.99, 1.0])
def test_explicit_bar_is_exactly_that_wide(ratio: float) -> None:
    ctx  = session_mod.SessionInfo.from_dict(_info(context_tokens=int(ratio * 100_000))).context_window
    base = _visible_width(R.context_line(ctx, soft_limit=100_000, bar_w=0))
    for bar_w in (1, 8, 40):
        assert _visible_width(R.context_line(ctx, soft_limit=100_000, bar_w=bar_w)) == base + bar_w


@pytest.mark.parametrize('pill', [True, False])
def test_all_row_2_labels_show_at_a_comfortable_width(pill: bool) -> None:
    info = _info()
    info['thinking'] = {'enabled': pill}
    info['effort']   = {'level': 'high' if pill else ''}
    separator = _lines(_spec(Config(labels=True), 140, info))[2]
    names     = ('context', 'fill', 'dumb', 'input', 'cache', 'output', 'loc', 'r/w', 'skills + plugins')
    at        = [separator.find(superscript(name)) for name in names]
    assert -1 not in at, dict(zip(names, at))
    assert at == sorted(at)


@pytest.mark.parametrize('show_day_stats', [True, False])
def test_labels_sit_above_their_own_cells(show_day_stats: bool) -> None:
    lines = _lines(_spec(Config(labels=True, show_day_stats=show_day_stats), 200))
    top, row = lines[2], lines[3]
    bars = [i for i, ch in enumerate(row) if ch == '│' and 0 < i < 199]
    assert len(bars) == 3
    for name, lo, hi in (
        ('input', bars[0], bars[1]), ('cache', bars[0], bars[1]), ('output', bars[0], bars[1]),
        ('loc', bars[1], bars[2]), ('r/w', bars[1], bars[2]), ('skills + plugins', bars[2], 199),
    ):
        assert lo < top.index(superscript(name)) < hi, name


@pytest.mark.parametrize('width', [80, 100, 160])
def test_tokens_over_time_shows_at_every_width(width: int) -> None:
    spec = _spec(Config(show_tokens_over_time=True), width)
    assert any('t/m' in ln for ln in _lines(spec))


def test_justify_widens_token_gaps_to_the_cap_without_moving_drop_points() -> None:
    for width in range(80, 201):
        off = _cells(_spec(Config(), width))
        on  = _cells(_spec(Config(justify=True), width))
        assert len(on) == len(off), width
    off, on = (_cells(_spec(Config(justify=j), 200))[1].strip() for j in (False, True))
    assert '    (' not in off
    assert '    (' in on and on.count(' ' * R.JUSTIFY_PAD_CAP) == 2
    assert _visible_width(on) - _visible_width(off) == 2 * (R.JUSTIFY_PAD_CAP - 1)


def test_justify_leaves_session_only_tokens_unpadded() -> None:
    off, on = (_cells(_spec(Config(justify=j, show_day_stats=False), 200)) for j in (False, True))
    assert on[1] == off[1]
