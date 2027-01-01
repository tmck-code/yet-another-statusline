'The top-row cost cell of the wide layout.'
import json
from pathlib import Path

import pytest

import yas.app as app
import yas.layout as layout
import yas.renderer as renderer
import yas.session as session_mod
from helper import strip_ansi
from yas.config import Config
from yas.info import SessionView
from yas.render.text import _visible_width, superscript
from yas.tokens import TickRecord, TokenLog

SESSION = Path(__file__).parent.parent / 'ops' / 'session-info-example.json'
MISSING = object()
LIMITS = {'five_hour': {'used_percentage': 12.0, 'resets_at': 0}}
R = renderer.Renderer()
PLAIN_BORDER = set('─┄┬┴┼')


def _info(rate_limits: object = MISSING) -> dict[str, object]:
    info = json.loads(SESSION.read_text())
    info.pop('rate_limits', None)
    # No session id: it is overlaid on the top border and would hide junctions.
    info['session_id'] = ''
    info['cwd']        = '/srv/projects/yet-another-statusline'
    if rate_limits is not MISSING:
        info['rate_limits'] = rate_limits
    return info


def _spec(cfg: Config, width: int = 160, info: dict[str, object] | None = None) -> layout.LayoutSpec:
    session = session_mod.SessionInfo.from_dict(_info() if info is None else info)
    tick    = TickRecord(token_log=TokenLog(), day_cost=41.88, tok_rate=0)
    return layout.build_wide(SessionView(session, cfg, now=1_000_000.0), tick, width, R)


def _lines(spec: layout.LayoutSpec) -> list[str]:
    return [strip_ansi(ln) for ln in layout.render_layout(spec, R)]


def _has_cost(spec: layout.LayoutSpec) -> bool:
    return '$' in _lines(spec)[1]


@pytest.mark.parametrize('rate_limits,shown', [(MISSING, True), (None, True), ({}, True), (LIMITS, False)])
def test_auto_shows_cost_only_without_raw_rate_limits(rate_limits: object, shown: bool) -> None:
    assert _has_cost(_spec(Config(), info=_info(rate_limits))) is shown


@pytest.mark.parametrize('setting', [True, False])
@pytest.mark.parametrize('rate_limits', [MISSING, LIMITS])
def test_boolean_show_cost_overrides_rate_limits(setting: bool, rate_limits: object) -> None:
    assert _has_cost(_spec(Config(show_cost=setting), info=_info(rate_limits))) is setting


def test_auto_ignores_simulated_rate_limits() -> None:
    cfg  = Config(rate_limit_rules=Config.load(env={}).rate_limit_rules)
    info = _info()
    session = session_mod.SessionInfo.from_dict(info)
    session.rate_limits = app._apply_rate_limit_sim(info, cfg, SessionView(session, cfg).rate_limit_usage)
    assert info['rate_limits']
    assert session.has_rate_limits is False
    # A re-read of the saved payload (mon) must reach the same answer.
    assert session_mod.SessionInfo.from_dict(info).has_rate_limits is False


@pytest.mark.parametrize('show_day_stats,expected', [(True, '/ $41.88'), (False, None)])
def test_day_cost_follows_show_day_stats(show_day_stats: bool, expected: str | None) -> None:
    row = _lines(_spec(Config(show_cost=True, show_day_stats=show_day_stats)))[1]
    assert ('/ $41.88' in row) is (expected is not None)


@pytest.mark.parametrize('justify', [False, True])
@pytest.mark.parametrize('labels', [False, True])
@pytest.mark.parametrize('show_icons', [False, True])
def test_cost_is_dropped_first_and_leaves_the_row_unchanged(justify: bool, labels: bool, show_icons: bool) -> None:
    kw = dict(justify=justify, labels=labels, show_icons=show_icons)
    seen = set()
    for width in range(80, 221):
        on  = _lines(_spec(Config(show_cost=True, **kw), width))
        off = _lines(_spec(Config(show_cost=False, **kw), width))
        shown = '$' in on[1]
        seen.add(shown)
        if not shown:
            assert on[:3] == off[:3], width
            continue
        # Nothing else is shed while cost is still on the row.
        for mark in ('∈', '│'):
            assert on[1].count(mark) >= off[1].count(mark), (width, mark)
    assert seen == {True, False}


@pytest.mark.parametrize('labels', [True, False])
@pytest.mark.parametrize('rate_limits', [MISSING, LIMITS])
@pytest.mark.parametrize('show_cost', [True, False])
@pytest.mark.parametrize('effort', ['', 'high'])
def test_junctions_and_right_border_align_across_widths(rate_limits: object, show_cost: bool, effort: str, labels: bool) -> None:
    info = _info(rate_limits)
    info['effort']   = {'level': effort}
    info['thinking'] = {'enabled': bool(effort)}
    for width in range(80, 221):
        spec = _spec(Config(show_cost=show_cost, labels=labels), width, info)
        lines = [strip_ansi(ln) for ln in layout.render_layout(spec, R)]
        top, row, below = lines[:3]
        assert {_visible_width(ln) for ln in lines[:3]} == {width}, width
        pill_start = spec.rows[0].pill.start - 1 if spec.rows[0].pill else width
        for i in range(1, min(pill_start, width - 1)):
            if row[i] == '│':
                # A label may be written over an elbow (`_overlay_labels`).
                assert top[i] == '┬' or (labels and top[i] not in PLAIN_BORDER), (width, i)
                assert below[i] in '┴┼' or (labels and below[i] not in PLAIN_BORDER), (width, i)
            else:
                assert top[i] != '┬' and below[i] not in '┴┼', (width, i)


def test_cost_cell_has_label_and_divider_before_the_model() -> None:
    top, row, *_ = _lines(_spec(Config(show_cost=True, labels=True), 200))
    divider = row.rindex('│', 0, row.index('$'))
    assert top[divider] == '┬'
    assert superscript('cost') in top[divider:]
    assert row.index('$') > row.index('│', 1)


@pytest.mark.parametrize('justify', [False, True])
@pytest.mark.parametrize('show_cost', [True, False])
def test_right_border_holds_with_cache_cell_and_no_pill(show_cost: bool, justify: bool) -> None:
    session = session_mod.SessionInfo.from_dict(_info(LIMITS) | {'thinking': {'enabled': False}})
    for width in range(80, 221):
        view = SessionView(session, Config(show_cost=show_cost, justify=justify), now=1_000_000.0)
        view.__dict__['cache_countdown'] = (3573.0, 10)
        view.__dict__['elapsed'] = '19:33'
        tick = TickRecord(token_log=TokenLog(), day_cost=41.0, tok_rate=0)
        lines = _lines(layout.build_wide(view, tick, width, R))
        assert {_visible_width(ln) for ln in lines[:3]} == {width}, width
