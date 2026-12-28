"""Gradient, sparkline, and colour-math helpers for the statusline."""

from __future__ import annotations
import math
import os
import re
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING

from yas.constants import (
    BAND_NEIGHBOUR_DISTANCE,
    BAND_TRACK_CONTRAST,
    RAINBOW_PALETTE,
    BG_LUM_THRESHOLD,
    BarChars,
    LIVE_DIM,
    RESET,
    SPARK_RAMP,
)

if TYPE_CHECKING:
    from yas.themes import Theme


# ---------------------------------------------------------------------------
# Rainbow helpers
# ---------------------------------------------------------------------------

def rainbow_step() -> int:
    override = os.environ.get('YAS_RAINBOW_STEP')
    if override is not None:
        return int(override) % len(RAINBOW_PALETTE)
    return int(time.time()) % len(RAINBOW_PALETTE)


def rainbow_at(step: int, offset: int = 0) -> str:
    color = RAINBOW_PALETTE[(step + offset) % len(RAINBOW_PALETTE)]
    return f'\033[38;5;{color}m'


def rainbow_color() -> str:
    return rainbow_at(rainbow_step())


# ---------------------------------------------------------------------------
# Model key
# ---------------------------------------------------------------------------

def model_key(name: str) -> str:
    m = name.lower()
    if 'opus'   in m: return 'opus'
    if 'sonnet' in m: return 'sonnet'
    if 'haiku'  in m: return 'haiku'
    if 'fable'  in m: return 'fable'
    if 'mythos' in m: return 'mythos'
    return 'other'


# Trailing bracket suffix on a model string, e.g. 'sonnet[1m]' -> '[1m]'.
# Agent frontmatter (and some raw model ids) can carry a context-window
# variant this way; keep it visible instead of letting `model_key` swallow it.
_MODEL_SUFFIX_RE = re.compile(r'\[[^\]]*\]$')


def model_suffix(name: str) -> str:
    match = _MODEL_SUFFIX_RE.search(name)
    return match.group(0) if match else ''


def model_display(name: str) -> str:
    """Short model key plus any bracketed context-size suffix (e.g. 'sonnet[1m]')."""
    return model_key(name) + model_suffix(name)


# ---------------------------------------------------------------------------
# Top-right pill abbreviation ('short' model_form)
# ---------------------------------------------------------------------------

_MODEL_VERSION_RE = re.compile(r'^(\d+)')


def model_form_short(name: str) -> str:
    """Semantic abbreviation for the top-right pill's 'short' model_form.

    'Opus 5 1M' -> 'O5-1m'. First letter of the family, the major version
    number if present, and a '-1m' suffix when the 1M-context variant is
    named. Unlike model_key(), this keeps the version digit instead of
    collapsing to a bare family name.
    """
    tokens = name.split()
    if not tokens:
        return '?'
    family = tokens[0][0].upper()
    version = ''
    has_1m = False
    for tok in tokens[1:]:
        if tok.upper() == '1M':
            has_1m = True
            continue
        if not version:
            match = _MODEL_VERSION_RE.match(tok)
            if match:
                version = match.group(1)
    short = f'{family}{version}' if version else family
    return f'{short}-1m' if has_1m else short


def thinking_form_short(thinking: str) -> str:
    """First-letter abbreviation of a thinking/effort string, e.g. 'low' -> 'l'.

    Compound forms like 'low/fast' abbreviate each '/'-separated part, e.g.
    'l/f'.
    """
    if not thinking:
        return ''
    return '/'.join(part[0].lower() for part in thinking.split('/') if part)


# ---------------------------------------------------------------------------
# Colour scale / paint helpers
# ---------------------------------------------------------------------------

def _scale(rgb: tuple[int, int, int], pct: int) -> tuple[int, int, int]:
    r, g, b = rgb
    return (min(255, max(0, r * pct // 100)),
            min(255, max(0, g * pct // 100)),
            min(255, max(0, b * pct // 100)))


def paint_bg_span(cells: list[tuple[str, tuple[int, int, int] | None, bool, bool]],
                  anchor: tuple[int, int, int],
                  shift: tuple[int, int, int],
                  pct: int,
                  pill_fg_dark:  tuple[int, int, int] = (15, 15, 15),
                  pill_fg_light: tuple[int, int, int] | None = None) -> str:
    c0 = _scale(anchor, pct)
    c1 = _scale(shift, pct)
    n = max(1, len(cells) - 1)
    parts: list[str] = []
    prev_bg = prev_fg = None
    prev_bold = prev_italic = False
    for i, (ch, fg, bold, italic) in enumerate(cells):
        t = i / n
        r = int(c0[0] + (c1[0] - c0[0]) * t)
        g = int(c0[1] + (c1[1] - c0[1]) * t)
        b = int(c0[2] + (c1[2] - c0[2]) * t)
        lum = (r * 299 + g * 587 + b * 114) // 1000
        fg_rgb: tuple[int, int, int] | None
        if lum >= BG_LUM_THRESHOLD:
            fg_rgb = pill_fg_dark
        elif pill_fg_light is not None:
            fg_rgb = pill_fg_light
        else:
            fg_rgb = fg
        cur_bg = (r, g, b)
        if cur_bg != prev_bg:
            parts.append(f'\033[48;2;{r};{g};{b}m')
            prev_bg = cur_bg
        if fg_rgb != prev_fg:
            if fg_rgb is None:
                parts.append('\033[39m')
            else:
                parts.append(f'\033[38;2;{fg_rgb[0]};{fg_rgb[1]};{fg_rgb[2]}m')
            prev_fg = fg_rgb
        if bold != prev_bold:
            parts.append('\033[1m' if bold else '\033[22m')
            prev_bold = bold
        if italic != prev_italic:
            parts.append('\033[3m' if italic else '\033[23m')
            prev_italic = italic
        parts.append(ch)
    parts.append('\033[49m')
    if prev_bold:
        parts.append('\033[22m')
    if prev_italic:
        parts.append('\033[23m')
    parts.append('\033[39m')
    return ''.join(parts)


def pill_gradient_fg(col: int, pill_start: int, pill_end: int,
                     anchor: tuple[int, int, int], shift: tuple[int, int, int],
                     pct: int) -> str:
    c0 = _scale(anchor, pct)
    c1 = _scale(shift, pct)
    span = max(1, pill_end - pill_start)
    t = (col - pill_start) / span
    t = max(0.0, min(1.0, t))
    r = int(c0[0] + (c1[0] - c0[0]) * t)
    g = int(c0[1] + (c1[1] - c0[1]) * t)
    b = int(c0[2] + (c1[2] - c0[2]) * t)
    return f'\x1b[38;2;{r};{g};{b}m'


# ---------------------------------------------------------------------------
# GradientEngine
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Context-bar cell backgrounds
# ---------------------------------------------------------------------------

_FG_256 = re.compile(r'\x1b\[38;5;(\d+)m')
_FG_RGB = re.compile(r'\x1b\[38;2;(\d+);(\d+);(\d+)m')
_CUBE   = (0, 95, 135, 175, 215, 255)


def ansi_rgb(esc: str) -> tuple[int, int, int]:
    'RGB of a theme foreground escape: truecolor, or a 256-colour cube/grey index (>= 16).'
    m = _FG_RGB.search(esc)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    m = _FG_256.search(esc)
    n = int(m.group(1)) if m else 244
    if n >= 232:
        v = 8 + (n - 232) * 10
        return v, v, v
    n = max(0, n - 16)
    return _CUBE[n // 36], _CUBE[n // 6 % 6], _CUBE[n % 6]


def mix_rgb(a: tuple[int, int, int], b: tuple[int, int, int], u: float) -> tuple[int, int, int]:
    return (int(a[0] + (b[0] - a[0]) * u), int(a[1] + (b[1] - a[1]) * u), int(a[2] + (b[2] - a[2]) * u))


def contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    'WCAG 2 contrast ratio of two sRGB colours (1.0 to 21.0).'
    def lum(rgb: tuple[int, int, int]) -> float:
        r, g, b = (c / 3294.6 if c <= 10 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    lo, hi = sorted((lum(a), lum(b)))
    return (hi + 0.05) / (lo + 0.05)


def text_rgb_on(bg: tuple[int, int, int]) -> tuple[int, int, int]:
    'Black or white, whichever contrasts more with `bg` (always at least 4.5:1).'
    black, white = (0, 0, 0), (255, 255, 255)
    return black if contrast_ratio(black, bg) >= contrast_ratio(white, bg) else white


def oklab_distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    'Perceptual distance of two sRGB colours in OKLab (black to white is 1.0).'
    def lab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
        r, g, b = (c / 3294.6 if c <= 10 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in rgb)
        x = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
        y = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
        z = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
        return (
            0.2104542553 * x + 0.7936177850 * y - 0.0040720468 * z,
            1.9779984951 * x - 2.4285922050 * y + 0.4505937099 * z,
            0.0259040371 * x + 0.7827717662 * y - 0.8086757660 * z,
        )

    return math.dist(lab(a), lab(b))


def band_rgbs(
    stops: Sequence[tuple[int, int, int]], track: tuple[int, int, int], n: int,
) -> list[tuple[int, int, int]]:
    """`n` colours spread along `stops`, each told apart from `track` and its neighbour.

    A colour that is too close to either is moved toward white or black by the
    smallest step that reaches BAND_TRACK_CONTRAST and BAND_NEIGHBOUR_DISTANCE,
    trying the direction away from the track first. If no step reaches both, the
    track contrast is preferred.
    """
    white, black = (255, 255, 255), (0, 0, 0)
    ends = (white, black) if contrast_ratio(white, track) > contrast_ratio(black, track) else (black, white)
    out: list[tuple[int, int, int]] = []

    def score(rgb: tuple[int, int, int]) -> tuple[float, float]:
        near = oklab_distance(rgb, out[-1]) if out else BAND_NEIGHBOUR_DISTANCE
        return (min(contrast_ratio(rgb, track), BAND_TRACK_CONTRAST), min(near, BAND_NEIGHBOUR_DISTANCE))

    for i in range(n):
        pos  = i / max(1, n - 1) * (len(stops) - 1)
        k    = min(int(pos), len(stops) - 2)
        base = mix_rgb(stops[k], stops[k + 1], pos - k)
        best, best_score = base, score(base)
        for rgb in (mix_rgb(base, end, step / 20) for step in range(1, 19) for end in ends):
            if best_score == (BAND_TRACK_CONTRAST, BAND_NEIGHBOUR_DISTANCE):
                break
            found = score(rgb)
            if found > best_score:
                best, best_score = rgb, found
        out.append(best)
    return out


class GradientEngine:
    FADE        = 0.06
    SPARK_CHARS = SPARK_RAMP

    def __init__(self, theme: 'Theme | None' = None) -> None:
        from yas.themes import CLAUDE_DARK
        t = theme if theme is not None else CLAUDE_DARK
        self.theme       = t
        self.GRAD_STOPS  = t.grad_stops
        self.GREY_RGB    = t.grey_rgb
        self.SPARK_STOPS = t.spark_stops
        self.BORDER_OFF  = t.border_off

    def spark_rgb(self, t: float, dim: float = 1.0) -> tuple[int, int, int]:
        t = max(0.0, min(1.0, t))
        for i in range(len(self.SPARK_STOPS) - 1):
            t0, c0 = self.SPARK_STOPS[i]
            t1, c1 = self.SPARK_STOPS[i + 1]
            if t <= t1:
                u = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
                r = int((c0[0] + (c1[0] - c0[0]) * u) * dim)
                g = int((c0[1] + (c1[1] - c0[1]) * u) * dim)
                b = int((c0[2] + (c1[2] - c0[2]) * u) * dim)
                return r, g, b
        r, g, b = self.SPARK_STOPS[-1][1]
        return int(r * dim), int(g * dim), int(b * dim)

    def spark_color(self, t: float, dim: float = 1.0) -> str:
        r, g, b = self.spark_rgb(t, dim)
        return f'\033[38;2;{r};{g};{b}m'

    def gradient_rgb(self, t: float, dim: float = 1.0) -> tuple[int, int, int]:
        t = max(0.0, min(1.0, t))
        for i in range(len(self.GRAD_STOPS) - 1):
            t0, c0 = self.GRAD_STOPS[i]
            t1, c1 = self.GRAD_STOPS[i + 1]
            if t <= t1:
                u = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
                r = int((c0[0] + (c1[0] - c0[0]) * u) * dim)
                g = int((c0[1] + (c1[1] - c0[1]) * u) * dim)
                b = int((c0[2] + (c1[2] - c0[2]) * u) * dim)
                return r, g, b
        r, g, b = self.GRAD_STOPS[-1][1]
        return int(r * dim), int(g * dim), int(b * dim)

    def gradient_color(self, t: float, dim: float = 1.0) -> str:
        r, g, b = self.gradient_rgb(t, dim)
        return f'\033[38;2;{r};{g};{b}m'

    def grad_at(self, col: int, width: int, dim: float = 1.0, fill: float = 1.0) -> str:
        denom = max(1, width - 1)
        t = col / denom
        if fill <= 0:
            return self.BORDER_OFF
        fade = self.FADE
        if t <= fill - fade:
            return self.gradient_color(t, dim)
        if t >= fill + fade:
            return self.BORDER_OFF
        er, eg, eb = self.gradient_rgb(min(t, fill), dim)
        gr, gg, gb = self.GREY_RGB
        u = max(0.0, min(1.0, (t - (fill - fade)) / (2 * fade)))
        r = int(er + (gr - er) * u)
        g = int(eg + (gg - eg) * u)
        b = int(eb + (gb - eb) * u)
        return f'\033[38;2;{r};{g};{b}m'

    def gradient_bar(self, filled: int, bar_w: int) -> str:
        if filled <= 0 or bar_w <= 0:
            return ''
        denom = max(1, bar_w - 1)
        parts = []
        for i in range(filled):
            r, g, b = self.gradient_rgb(i / denom)
            parts.append(f'\033[48;2;{r};{g};{b}m ')
        if filled <= bar_w:
            parts.append(f'\033[49m{self.gradient_color(filled / denom)}{BarChars.MID}')
        return ''.join(parts)

    def sparkline_1row(self, history: list[int], live: bool = False) -> str:
        """Single-row block-element sparkline.

        Each value maps to a level in [0, 8] by ``round(ratio * 8)`` against the
        window peak, indexing ``' ▁▂▃▄▅▆▇█'`` (a leading blank for zero, then the
        eight rising block elements U+2581–U+2588). Each cell is coloured by that
        same ratio via :meth:`spark_color`. ``history`` is drawn left-to-right in
        index order, so the *first* (leftmost) cell is the live/in-flight bucket
        and is the one dimmed when ``live`` — callers that want the newest sample
        on the left feed the bucket history newest-first. Returns ``''`` for
        empty history.
        """
        if not history:
            return ''
        peak  = max(history) or 1
        blocks = ' ' + self.SPARK_CHARS  # index 0 = blank, 1..8 = U+2581..U+2588
        parts = []
        for i, v in enumerate(history):
            ratio = v / peak
            level = min(8, max(0, round(ratio * 8)))
            dim   = LIVE_DIM if (live and i == 0) else 1.0
            parts.append(f'{self.spark_color(ratio, dim=dim)}{blocks[level]}{RESET}')
        return ''.join(parts)
