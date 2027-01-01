"""Resolve the auto-compact window: the denominator of Claude Code's own
`context_window.used_percentage` and of `/context`."""

from __future__ import annotations

import json
import os

from yas.constants import (
    AUTO_COMPACT_DEFAULT_WINDOW,
    AUTO_COMPACT_FULL_WINDOW_MIN_PCT,
    AUTO_COMPACT_OVERFLOW_TOKENS,
    AUTO_COMPACT_PCT_TOLERANCE,
    AUTO_COMPACT_WINDOW_ENV,
    AUTO_COMPACT_WINDOW_STEP,
    settings_path,
)

SETTING_KEY = 'autoCompactWindow'


def _positive_int(value: object) -> int:
    'Return `value` as a positive int, or 0 when it is not one (bool and "auto" included).'
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else 0
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return 0


def _setting_window(model_id: str) -> int:
    'Numeric `autoCompactWindow` from the user settings file, or 0.'
    try:
        data = json.loads(settings_path().read_text())
    except (OSError, ValueError):
        return 0
    if not isinstance(data, dict):
        return 0
    per_model = data.get('modelSettings')
    entry     = per_model.get(model_id) if isinstance(per_model, dict) else None
    if isinstance(entry, dict) and SETTING_KEY in entry:
        return _positive_int(entry[SETTING_KEY])
    return _positive_int(data.get(SETTING_KEY))


def _near(window: int, tokens: int, used_percentage: float) -> bool:
    'True when `tokens` of `window` is within the tolerance of `used_percentage`.'
    return abs(tokens * 100 / window - used_percentage) < AUTO_COMPACT_PCT_TOLERANCE


def _rounds_to(window: int, tokens: int, used_percentage: float) -> bool:
    'True when `tokens` of `window`, rounded to a whole percent, is `used_percentage`.'
    return window * (2 * used_percentage - 1) <= 200 * tokens < window * (2 * used_percentage + 1)


def _inferred_window(context_window_size: int, tokens: int, used_percentage: float) -> int:
    '''The window that Claude Code's `used_percentage` was computed against.

    In order: the default when it is near the percentage; the whole
    `context_window_size` when that is near; the only multiple of
    `AUTO_COMPACT_WINDOW_STEP` that rounds to it; else the default. A window
    other than the default is only accepted from a minimum percentage
    (`AUTO_COMPACT_FULL_WINDOW_MIN_PCT` for the whole window, `W / step + 3`
    for a multiple): below it, rounding leaves several windows possible and the
    choice would change back and forth as the token count rises.
    '''
    if tokens <= 0 or used_percentage <= 0 or _near(AUTO_COMPACT_DEFAULT_WINDOW, tokens, used_percentage):
        return AUTO_COMPACT_DEFAULT_WINDOW
    if _near(context_window_size, tokens, used_percentage):
        window, min_pct = context_window_size, AUTO_COMPACT_FULL_WINDOW_MIN_PCT
    else:
        steps   = range(AUTO_COMPACT_WINDOW_STEP, context_window_size, AUTO_COMPACT_WINDOW_STEP)
        matches = [w for w in steps if _rounds_to(w, tokens, used_percentage)]
        if len(matches) != 1:
            return AUTO_COMPACT_DEFAULT_WINDOW
        window  = matches[0]
        min_pct = window // AUTO_COMPACT_WINDOW_STEP + 3
    if used_percentage < min_pct:
        return AUTO_COMPACT_DEFAULT_WINDOW
    return window


def choose_window(
    context_window_size: int,
    tokens: int,
    used_percentage: float | None,
    explicit_window: int,
) -> int:
    """The window in tokens, from values already read.

    A positive `explicit_window` wins, reduced to `context_window_size`. With
    none (`auto`), a model window of up to `AUTO_COMPACT_DEFAULT_WINDOW` is used
    whole. A larger one is worked out from `used_percentage` (see
    `_inferred_window`), and is `AUTO_COMPACT_DEFAULT_WINDOW` until usage is
    high enough to tell. With no `used_percentage` it is the default, or the
    whole window once `tokens` is clearly past the default. `tokens` is the
    context token count (input + cache creation + cache read).
    """
    if explicit_window > 0:
        return min(explicit_window, context_window_size) if context_window_size > 0 else explicit_window
    if context_window_size <= AUTO_COMPACT_DEFAULT_WINDOW:
        return context_window_size
    if used_percentage is None:
        past_default = tokens > AUTO_COMPACT_DEFAULT_WINDOW + AUTO_COMPACT_OVERFLOW_TOKENS
        return context_window_size if past_default else AUTO_COMPACT_DEFAULT_WINDOW
    return _inferred_window(context_window_size, tokens, used_percentage)


def auto_compact_window(
    context_window_size: int,
    model_id: str = '',
    tokens: int = 0,
    used_percentage: float | None = None,
) -> int:
    """Auto-compact window in tokens.

    Precedence: env `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, then numeric
    `autoCompactWindow` in the user settings (`modelSettings.<model id>` first,
    then top level), then the `auto` window (see `choose_window`). Never exceeds
    `context_window_size` when that is positive.
    Project settings are deliberately not read (untrusted, see
    `Workspace.plugins`).
    """
    explicit = (
        _positive_int(os.environ.get(AUTO_COMPACT_WINDOW_ENV, ''))
        or _setting_window(model_id)
    )
    return choose_window(context_window_size, tokens, used_percentage, explicit)
