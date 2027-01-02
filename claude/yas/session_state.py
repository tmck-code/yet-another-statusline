'''The one per-session state file, written once per render.

A JSON object with three keys: `payload` (the raw stdin payload, read by `mon`),
`cpu_samples` (shell CPU samples for the next render) and `render_ms` (the
previous render's wall-clock duration).
'''

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from yas.constants import session_state_path
from yas.filelock import atomic_write_text

if TYPE_CHECKING:  # a runtime import would be circular through yas.info
    from yas.info.shell_commands import CpuSamples


@dataclass(frozen=True)
class SessionState:
    'What the previous render of a session left for this one.'
    cpu_samples: CpuSamples   = field(default_factory=dict)
    render_ms:   float | None = None

    @classmethod
    def load(cls, session_id: str) -> SessionState:
        'Read the previous state; a missing or malformed file gives the empty state.'
        try:
            data = json.loads(session_state_path(session_id).read_text())
        except (OSError, ValueError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        samples = data.get('cpu_samples')
        ms      = data.get('render_ms')
        return cls(
            cpu_samples = samples if isinstance(samples, dict) else {},
            render_ms   = float(ms) if isinstance(ms, (int, float)) else None,
        )


def write_session_state(
    session_id: str,
    payload: dict[str, object],
    cpu_samples: CpuSamples,
    render_ms: float | None,
) -> None:
    'Atomically replace the session\'s state file; best effort.'
    state = {'payload': payload, 'cpu_samples': cpu_samples, 'render_ms': render_ms}
    try:
        atomic_write_text(session_state_path(session_id), json.dumps(state))
    except OSError:
        pass
