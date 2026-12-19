"""Resolve the auto-compact window: the denominator of Claude Code's own
`context_window.used_percentage` and of `/context`."""

from __future__ import annotations

import json
import os

from yas.constants import AUTO_COMPACT_WINDOW_DEFAULTS, AUTO_COMPACT_WINDOW_ENV, settings_path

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


def auto_compact_window(context_window_size: int, model_id: str = '') -> int:
    """Auto-compact window in tokens.

    Precedence: env `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, then numeric
    `autoCompactWindow` in the user settings (`modelSettings.<model id>` first,
    then top level), then the per-size default (`"auto"` or absent), then the
    full window. Never exceeds `context_window_size` when that is positive.
    Project settings are deliberately not read (untrusted, see
    `Workspace.plugins`).
    """
    window = (
        _positive_int(os.environ.get(AUTO_COMPACT_WINDOW_ENV, ''))
        or _setting_window(model_id)
        or AUTO_COMPACT_WINDOW_DEFAULTS.get(context_window_size, context_window_size)
    )
    if context_window_size > 0:
        return min(window, context_window_size)
    return window
