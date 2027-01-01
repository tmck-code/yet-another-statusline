"""Bash tool calls still in flight in one transcript.

A Bash `tool_use` is in flight from the moment it is written until its
`tool_result` arrives. A background shell (a `run_in_background` call, or a
result carrying `toolUseResult.backgroundTaskId`) keeps running after its
immediate result, so it stays in flight until its completion
`<task-notification>` arrives or a TaskStop / KillShell call names it. The state is a JSON-serialisable
`{tool_use_id: [command, timestamp, background, background_task_id]}` dict,
advanced line by line so it can ride along an existing incremental transcript
fold. Entries cached before the task id was tracked have three items.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from yas.constants import _sanitize

MAX_INFLIGHT = 50

# `Any`: each value is a positional, mixed-type JSON row; narrowing every index would only add noise.
InflightState = dict[str, list[Any]]

_NOTIF_BLOCK_RE = re.compile(r'<task-notification>(.*?)</task-notification>', re.DOTALL)
_NOTIF_TASK_RE = re.compile(r'<task-id>([^<]+)</task-id>')
_NOTIF_TOOL_RE = re.compile(r'<tool-use-id>([^<]+)</tool-use-id>')


def normalise(command: str) -> str:
    'Command text in the same form `ShellCommand.command` uses.'
    return _sanitize(' '.join(command.split()))


def _epoch(ts: object) -> float:
    try:
        return datetime.fromisoformat(str(ts).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0.0


_STOP_TOOLS = {'TaskStop': 'task_id', 'KillShell': 'shell_id'}


def fold_line(state: InflightState, ln: str) -> float:
    '''Advance `state` over one decoded transcript line.

    Returns the line's timestamp when it ended a background call (a completion
    notice, TaskStop or KillShell), else 0.0. Callers keep the maximum as "when
    the last background command ended".

    Tool calls and results are read only from `assistant` / `user` records.
    An `api-request-blob` record repeats earlier `tool_use` blocks and would
    bring a finished call back. A completion notice may also arrive as a
    `queue-operation` or `attachment` record, so those are read for notices.
    '''
    if '"tool_use"' not in ln and '"tool_result"' not in ln and '<task-notification>' not in ln:
        return 0.0
    try:
        d = json.loads(ln)
    except ValueError:
        return 0.0
    if not isinstance(d, dict):
        return 0.0
    before = _background_count(state)
    kind = d.get('type')
    if kind in ('assistant', 'user'):
        msg = d.get('message')
        content = msg.get('content') if isinstance(msg, dict) else None
        if isinstance(content, list):
            note_uses(state, d, content)
            note_results(state, d, content)
    if kind in ('user', 'queue-operation', 'attachment') and '<task-notification>' in ln:
        resolve_background(state, ln)
    return _epoch(d.get('timestamp', '')) if _background_count(state) < before else 0.0


def _background_count(state: InflightState) -> int:
    return sum(1 for e in state.values() if e[2])


def note_results(state: InflightState, d: dict[str, object], content: list[object]) -> None:
    '''Apply the `tool_result` blocks of one record.

    A result carrying `toolUseResult.backgroundTaskId` means the shell now runs
    in the background (an explicit `run_in_background` call, or one moved there
    after a timeout), so its entry stays and records the task id. Any other
    result ends a foreground call.
    '''
    tur = d.get('toolUseResult')
    bg_id = tur.get('backgroundTaskId') if isinstance(tur, dict) else None
    for item in content:
        if not isinstance(item, dict) or item.get('type') != 'tool_result':
            continue
        tid = str(item.get('tool_use_id'))
        entry = state.get(tid)
        if entry is None:
            continue
        if isinstance(bg_id, str) and bg_id:
            entry[2] = True
            entry[3:] = [bg_id]
        elif not entry[2]:
            del state[tid]


def stop_background(state: InflightState, target: str) -> None:
    'Drop the background entries a TaskStop / KillShell call named by task or tool-use id.'
    for key in [k for k, e in state.items() if e[2] and (k == target or (len(e) > 3 and e[3] == target))]:
        del state[key]


def resolve_background(state: InflightState, ln: str) -> None:
    'Drop the background entries whose shell completion notice is on this line.'
    for block in _NOTIF_BLOCK_RE.findall(ln):
        task_m = _NOTIF_TASK_RE.search(block)
        tool_m = _NOTIF_TOOL_RE.search(block)
        task_id = task_m.group(1).strip() if task_m else ''
        tool_id = tool_m.group(1).strip() if tool_m else ''
        for key in [
            k for k, e in state.items()
            if e[2] and ((tool_id and k == tool_id) or (task_id and len(e) > 3 and e[3] == task_id))
        ]:
            del state[key]


def note_uses(state: InflightState, d: dict[str, object], content: list[object]) -> None:
    msg = d.get('message')
    msg_id = msg.get('id', '') if isinstance(msg, dict) else ''
    ts = _epoch(d.get('timestamp', ''))
    for n, item in enumerate(content):
        if not isinstance(item, dict) or item.get('type') != 'tool_use':
            continue
        inp = item.get('input')
        if not isinstance(inp, dict):
            continue
        stop_key = _STOP_TOOLS.get(str(item.get('name')))
        if stop_key is not None:
            target = inp.get(stop_key) or inp.get('task_id') or inp.get('shell_id')
            if isinstance(target, str) and target:
                stop_background(state, target)
            continue
        if item.get('name') != 'Bash':
            continue
        cmd = inp.get('command')
        if not isinstance(cmd, str):
            continue
        key = str(item.get('id') or f'{msg_id}:{n}')
        if key in state:
            continue
        state[key] = [normalise(cmd), ts, inp.get('run_in_background') is True, '']
    while len(state) > MAX_INFLIGHT:
        # Evict the oldest foreground call first; a background shell is the
        # evidence that an agent is waiting, so it goes last.
        victim = next((k for k, e in state.items() if not e[2]), None)
        del state[victim if victim is not None else next(iter(state))]


def has_background(state: InflightState) -> bool:
    'True while a background shell has not been resolved.'
    return any(e[2] for e in state.values())


def background_texts(state: InflightState) -> tuple[str, ...]:
    'Command texts of the background calls that have not been resolved.'
    return tuple(e[0] for e in state.values() if e[2])


def inflight(state: InflightState) -> tuple[tuple[str, float], ...]:
    'In-flight `(command, timestamp)` pairs, oldest first.'
    return tuple((e[0], e[1]) for e in state.values())
