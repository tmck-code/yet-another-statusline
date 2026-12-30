"""Resolve the auto-compact window: the denominator of Claude Code's own
`context_window.used_percentage` and of `/context`."""

from __future__ import annotations

import json
import os

from yas.constants import (
    AUTO_COMPACT_DEFAULT_WINDOW,
    AUTO_COMPACT_PCT_TOLERANCE,
    AUTO_COMPACT_WINDOW_ENV,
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


def _reproduces(window: int, tokens: int, used_percentage: float) -> bool:
    'True when `tokens` of `window` gives the reported percentage.'
    return abs(tokens * 100 / window - used_percentage) < AUTO_COMPACT_PCT_TOLERANCE


def choose_window(
    context_window_size: int,
    tokens: int,
    used_percentage: float | None,
    explicit_window: int,
) -> int:
    """The window in tokens, from values already read.

    A positive `explicit_window` wins, reduced to `context_window_size`. With
    none (`auto`), a model window of up to `AUTO_COMPACT_DEFAULT_WINDOW` is used
    whole. A larger one gives `AUTO_COMPACT_DEFAULT_WINDOW`, unless only the
    whole window reproduces `used_percentage` (older Claude Code, or a session
    resumed past the default). `tokens` is the context token count
    (input + cache creation + cache read).
    """
    if explicit_window > 0:
        return min(explicit_window, context_window_size) if context_window_size > 0 else explicit_window
    if context_window_size <= AUTO_COMPACT_DEFAULT_WINDOW:
        return context_window_size
    if (
        used_percentage is not None
        and _reproduces(context_window_size, tokens, used_percentage)
        and not _reproduces(AUTO_COMPACT_DEFAULT_WINDOW, tokens, used_percentage)
    ):
        return context_window_size
    return AUTO_COMPACT_DEFAULT_WINDOW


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
