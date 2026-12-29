"""RunningSubagent and RunningSubagents — active sub-agent discovery.

This module contains per-render transcript parsers and tail-cache readers.
The module-level tail caches (_notif_tail_cache, _tool_result_tail_cache) hold
process-local state across renders; per-session persistent tail state is available
via yas.info.parsecache.TranscriptCache for warm-start across process restarts.
When a TranscriptCache is provided, tail readers load from and persist to the cache,
enabling a render in a fresh process to reuse the tail offset and findings from
the previous render without rescanning the whole transcript."""

from __future__ import annotations

import copy
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from yas.constants import PARSE_FOLD_VERSION, _sanitize, last_prompt_path, projects_dir, subagent_is_terminal, subagent_status
from yas.info.bash_inflight import (
    background_texts as bash_background_texts, fold_line as bash_fold_line, has_background as bash_has_background,
    inflight as bash_inflight,
)
from yas.info.parsecache import fold_file

if TYPE_CHECKING:
    from yas.info.parsecache import TranscriptCache


def read_last_prompt_ts(session_id: str) -> float | None:
    '''Return the last UserPromptSubmit timestamp for session_id, or None.

    Reads the last-prompt.json signal file (a JSON map of session_id →
    float epoch seconds) at yas.constants.last_prompt_path().  Returns None
    when the file is missing, unreadable, contains invalid JSON, or does not
    include an entry for session_id.  Never raises.
    '''
    try:
        state = last_prompt_path()
        text = state.read_text()
        data = json.loads(text)
        if not isinstance(data, dict):
            return None
        val = data.get(session_id)
        if val is None:
            return None
        return float(val)
    except Exception:
        return None


def _calls_structured_output(msg: dict[str, Any]) -> bool:
    """True when an assistant message calls the terminal StructuredOutput tool."""
    content = msg.get('content')
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get('type') == 'tool_use' and b.get('name') == 'StructuredOutput'
        for b in content
    )


def _parse_iso_to_epoch(ts: str) -> float:
    try:
        if ts.endswith('Z'):
            ts = ts[:-1] + '+00:00'
        return datetime.fromisoformat(ts).timestamp()
    except (ValueError, TypeError):
        return 0.0


# Closed enum confirmed across a real-world sample of 2974 <task-notification>
# records. An unrecognised status string (or no notification at all) MUST be
# treated as still-running — never as done — per the bias rule: prose/absence
# is never a completion signal, only this structured tag is.
_TERMINAL_STATUSES = frozenset(('completed', 'killed', 'failed', 'stopped'))

# Bash-family tool calls whose in-flight process can be shown as a live
# command preview. Only a CURRENT call from this family may be replaced by an
# owned live process; other tools (Read/Write/Edit/…) stay visible even while
# the agent still owns a background Bash process.
BASH_TOOL_NAMES = frozenset(('Bash', 'BashOutput', 'KillBash'))

_TASK_NOTIF_RE      = re.compile(r'<task-notification>(.*?)</task-notification>', re.DOTALL)
_TASK_ID_TAG_RE      = re.compile(r'<task-id>(.*?)</task-id>', re.DOTALL)
_TOOL_USE_ID_TAG_RE  = re.compile(r'<tool-use-id>(.*?)</tool-use-id>', re.DOTALL)
_STATUS_TAG_RE       = re.compile(r'<status>(.*?)</status>', re.DOTALL)

class _TailCacheEntry(NamedTuple):
    '''One cached tail-read state: (mtime, size, byte-offset consumed, notifications found).'''
    mtime:         float
    size:          int
    offset:        int
    notifications: list['_Notification']


# Tail-read cache for notification scanning, keyed by absolute path string.
# Transcripts only ever grow, so an unchanged (mtime, size) pair means "no new
# notifications possible" — return the cached list with zero I/O. This runs
# on every statusline render, so re-parsing whole transcripts each time would
# be far too slow; only the bytes appended since the last read are scanned.
_notif_tail_cache: dict[str, _TailCacheEntry] = {}


class _Notification:
    '''One parsed <task-notification> occurrence.'''
    __slots__ = ('task_id', 'tool_use_id', 'status', 'ts')

    def __init__(self, task_id: str, tool_use_id: str, status: str, ts: float) -> None:
        self.task_id     = task_id
        self.tool_use_id = tool_use_id
        self.status      = status
        self.ts          = ts


def _extract_notifications(line: str) -> list[_Notification]:
    '''Extract zero or more <task-notification> blocks from one JSONL line.

    Handles both confirmed record shapes: a top-level
    ``{"type":"queue-operation","content":"<task-notification>..."}`` record,
    and a ``{"type":"user","message":{"content":"<task-notification>..."}}``
    record whose message content is a plain string (not the usual
    content-block list) carrying the same XML fragment. Falls back to a raw
    substring scan of the line when the JSON doesn't parse cleanly or doesn't
    match either known shape, so a notification embedded in some other record
    shape is never silently dropped.
    '''
    out: list[_Notification] = []
    text_blob: str | None = None
    ts = 0.0
    try:
        d = json.loads(line)
    except (ValueError, TypeError):
        d = None
    if isinstance(d, dict):
        ts_raw = d.get('timestamp', '')
        if ts_raw:
            ts = _parse_iso_to_epoch(str(ts_raw))
        rtype = d.get('type')
        if rtype == 'queue-operation':
            content = d.get('content')
            if isinstance(content, str):
                text_blob = content
        elif rtype == 'user':
            msg_raw = d.get('message')
            msg = msg_raw if isinstance(msg_raw, dict) else {}
            content = msg.get('content')
            if isinstance(content, str):
                text_blob = content
    if text_blob is None and '<task-notification>' in line:
        text_blob = line
    if text_blob is None or '<task-notification>' not in text_blob:
        return out
    for block in _TASK_NOTIF_RE.findall(text_blob):
        tid_m    = _TASK_ID_TAG_RE.search(block)
        tool_m   = _TOOL_USE_ID_TAG_RE.search(block)
        status_m = _STATUS_TAG_RE.search(block)
        task_id     = tid_m.group(1).strip()    if tid_m    else ''
        tool_use_id = tool_m.group(1).strip()   if tool_m   else ''
        status      = status_m.group(1).strip() if status_m else ''
        if task_id:
            out.append(_Notification(task_id, tool_use_id, status, ts))
    return out


def _tail_read_notifications(path: Path, cache: TranscriptCache | None = None) -> list[_Notification]:
    '''Read new <task-notification> records from path since it was last seen.

    Cached by (path, mtime, size): an unchanged file returns the cached list
    with no I/O. A changed file is read only from the previously recorded
    byte offset onward — never the whole transcript — and the offset only
    ever advances to a completed line boundary, so a line still being
    streamed mid-write is re-read whole on the next call rather than parsed
    partially. Never raises; an unreadable file yields whatever was already
    cached (or nothing, on first sight).

    When cache is not None, per-session persistent tail state may be loaded
    and stored to enable warm-start across renders.
    '''
    key = str(path)
    # Seed the module-level cache from persistent storage if available.
    if cache is not None and key not in _notif_tail_cache:
        cached_state = cache.get_notif(key)
        if cached_state is not None:
            mtime, size, offset, items = cached_state
            _notif_tail_cache[key] = _TailCacheEntry(mtime, size, offset, items)

    try:
        st = path.stat()
    except OSError:
        cached = _notif_tail_cache.get(key)
        return cached.notifications if cached else []

    cached = _notif_tail_cache.get(key)
    if cached is not None and cached.mtime == st.st_mtime and cached.size == st.st_size:
        return cached.notifications

    # A shrunk file (rotated/truncated) can't be tailed sanely — rescan from 0.
    reusable    = cached is not None and cached.size <= st.st_size
    prev_offset = cached.offset if reusable and cached is not None else 0
    notifications = list(cached.notifications) if reusable and cached is not None else []

    try:
        with path.open('rb') as fh:
            fh.seek(prev_offset)
            chunk = fh.read()
    except OSError:
        _notif_tail_cache[key] = _TailCacheEntry(st.st_mtime, st.st_size, prev_offset, notifications)
        if cache is not None:
            cache.put_notif(key, st.st_mtime, st.st_size, prev_offset, notifications)
        return notifications

    last_nl = chunk.rfind(b'\n')
    if last_nl == -1:
        # No complete line has arrived since the last read; leave the offset
        # put so the still-growing partial line is re-read whole next time.
        # Note: we deliberately store prev_offset (not new_offset) here, so the
        # still-partial line is re-read whole on the next call.
        _notif_tail_cache[key] = _TailCacheEntry(st.st_mtime, st.st_size, prev_offset, notifications)
        if cache is not None:
            cache.put_notif(key, st.st_mtime, st.st_size, prev_offset, notifications)
        return notifications

    new_offset = prev_offset + last_nl + 1
    for raw_line in chunk[:last_nl].split(b'\n'):
        if b'<task-notification>' not in raw_line:
            continue
        notifications.extend(_extract_notifications(raw_line.decode('utf-8', errors='ignore')))

    _notif_tail_cache[key] = _TailCacheEntry(st.st_mtime, st.st_size, new_offset, notifications)
    if cache is not None:
        cache.put_notif(key, st.st_mtime, st.st_size, new_offset, notifications)
    return notifications


class _ToolResultCacheEntry(NamedTuple):
    '''One cached tail-read state for toolUseResult scanning: (mtime, size,
    byte-offset consumed, tool_use_id -> (status, ts) map found so far).'''
    mtime:   float
    size:    int
    offset:  int
    results: dict[str, tuple[str, float]]


# Tail-read cache for toolUseResult scanning, keyed by absolute path string.
# Same rationale as _notif_tail_cache: transcripts only grow, so re-scanning
# whole files on every render would be too slow.
_tool_result_tail_cache: dict[str, _ToolResultCacheEntry] = {}


def _extract_tool_results(line: str) -> list[tuple[str, str, float]]:
    '''Extract zero or more (tool_use_id, status, ts) triples from one JSONL line.

    Looks for a top-level ``toolUseResult`` field — a sibling of ``message``,
    not nested inside it — on a ``type: "user"`` record whose
    ``message.content`` carries the matching ``tool_result`` block. This is
    written by Claude Code core itself for every resolved Agent/Task tool
    call, independent of whether a ``<task-notification>`` was ever emitted.
    See the subagent-completion-signals investigation for the confirmed shape.
    '''
    out: list[tuple[str, str, float]] = []
    try:
        d = json.loads(line)
    except (ValueError, TypeError):
        return out
    if not isinstance(d, dict) or d.get('type') != 'user':
        return out
    tur = d.get('toolUseResult')
    if not isinstance(tur, dict):
        return out
    status = tur.get('status')
    if not isinstance(status, str) or not status:
        return out
    msg = d.get('message')
    content = msg.get('content') if isinstance(msg, dict) else None
    if not isinstance(content, list):
        return out
    ts_raw = d.get('timestamp') or tur.get('timestamp') or ''
    ts = _parse_iso_to_epoch(str(ts_raw)) if ts_raw else 0.0
    for item in content:
        if isinstance(item, dict) and item.get('type') == 'tool_result':
            tool_use_id = str(item.get('tool_use_id', '') or '')
            if tool_use_id:
                out.append((tool_use_id, status, ts))
    return out


def _tail_read_tool_results(path: Path, cache: TranscriptCache | None = None) -> dict[str, tuple[str, float]]:
    '''Read new tool_use_id -> (status, ts) pairs from path's toolUseResult
    sibling fields since it was last seen.

    Same tail-cache shape as _tail_read_notifications: an unchanged (mtime,
    size) pair skips all I/O; a changed file is read only from the previously
    recorded byte offset onward, never re-parsing the whole transcript.

    When cache is not None, per-session persistent tail state may be loaded
    and stored to enable warm-start across renders.
    '''
    key = str(path)
    # Seed the module-level cache from persistent storage if available.
    if cache is not None and key not in _tool_result_tail_cache:
        cached_state = cache.get_tool_results(key)
        if cached_state is not None:
            mtime, size, offset, results = cached_state
            _tool_result_tail_cache[key] = _ToolResultCacheEntry(mtime, size, offset, results)

    try:
        st = path.stat()
    except OSError:
        cached = _tool_result_tail_cache.get(key)
        return cached.results if cached else {}

    cached = _tool_result_tail_cache.get(key)
    if cached is not None and cached.mtime == st.st_mtime and cached.size == st.st_size:
        return cached.results

    reusable    = cached is not None and cached.size <= st.st_size
    prev_offset = cached.offset if reusable and cached is not None else 0
    results     = dict(cached.results) if reusable and cached is not None else {}

    try:
        with path.open('rb') as fh:
            fh.seek(prev_offset)
            chunk = fh.read()
    except OSError:
        _tool_result_tail_cache[key] = _ToolResultCacheEntry(st.st_mtime, st.st_size, prev_offset, results)
        if cache is not None:
            cache.put_tool_results(key, st.st_mtime, st.st_size, prev_offset, results)
        return results

    last_nl = chunk.rfind(b'\n')
    if last_nl == -1:
        # No complete line has arrived since the last read; leave the offset
        # put so the still-growing partial line is re-read whole next time.
        # Note: we deliberately store prev_offset (not new_offset) here, so the
        # still-partial line is re-read whole on the next call.
        _tool_result_tail_cache[key] = _ToolResultCacheEntry(st.st_mtime, st.st_size, prev_offset, results)
        if cache is not None:
            cache.put_tool_results(key, st.st_mtime, st.st_size, prev_offset, results)
        return results

    new_offset = prev_offset + last_nl + 1
    for raw_line in chunk[:last_nl].split(b'\n'):
        if b'"toolUseResult"' not in raw_line:
            continue
        for tool_use_id, status, ts in _extract_tool_results(raw_line.decode('utf-8', errors='ignore')):
            results[tool_use_id] = (status, ts)

    _tool_result_tail_cache[key] = _ToolResultCacheEntry(st.st_mtime, st.st_size, new_offset, results)
    if cache is not None:
        cache.put_tool_results(key, st.st_mtime, st.st_size, new_offset, results)
    return results


# Every logical <task-notification> is written TWICE to the transcript, ~20-25ms
# apart: once as a "queue-operation" record (no uuid) and once as a "user"
# record (has a uuid) carrying the identical <task-notification> block for the
# same task-id/tool-use-id (confirmed against real session data: 26
# queue-operation + matching user records, paired ~20-25ms apart, for the same
# task-ids). Left un-deduped, every notification is double-counted: run_count
# comes out at 2x the real run count, which both mislabels a never-resumed
# agent as resumed (run_count > 1) and — worse — makes a terminal-resumed
# run_start_ts bracket anchor on the queue-operation twin of the SAME
# notification (a ~20ms window) instead of one run earlier, collapsing a
# finished, resumed agent's duration to ~0:00. A timestamp-window dedupe
# (rather than filtering on record `type`) is used as the discriminator: it
# doesn't require trusting an inferred, undocumented record-shape distinction
# (this module already tracks two known notification record shapes — see
# _extract_notifications — and doesn't carry the record `type` into
# _Notification at all), and it is naturally robust to the notification's two
# twins landing in EITHER the top-level session .jsonl or a
# subagents/agent-*.jsonl (or split across both) since dedup runs on the
# merged by-task-id list after both sources are absorbed. 1.0 second is
# comfortably above the observed ~20-25ms twin gap and comfortably below any
# realistic distinct-run gap (observed real runs are minutes apart).
NOTIF_DEDUPE_WINDOW_SECONDS = 1.0


def _dedupe_notifications(notes: list['_Notification']) -> list['_Notification']:
    '''Collapse same-task-id notifications written within
    NOTIF_DEDUPE_WINDOW_SECONDS of each other into one logical notification,
    keeping the LATER twin (matches the real "user" record — the actual
    transcript entry with a uuid — arriving after its "queue-operation"
    counterpart). Input need not be sorted; output is ts-ascending.
    '''
    if len(notes) <= 1:
        return list(notes)
    ordered = sorted(notes, key=lambda n: n.ts)
    deduped = [ordered[0]]
    for note in ordered[1:]:
        if note.ts - deduped[-1].ts <= NOTIF_DEDUPE_WINDOW_SECONDS:
            deduped[-1] = note
        else:
            deduped.append(note)
    return deduped


class _NotifLookup(NamedTuple):
    '''Aggregated notification state for one task-id: latest status/ts, the
    PREVIOUS notification's ts (0.0 if there is none), and total occurrence
    count.

    ``prev_ts`` exists for the terminal-and-resumed run_start_ts case: the
    run being DISPLAYED for a finished, resumed agent is bracketed by the
    second-to-last notification (its start) and the last one (its end) — the
    last notification alone collapses the anchor onto the end, understating
    duration to ~0. See ``RunningSubagents.from_session``.
    '''
    status:       str
    ts:           float
    prev_ts:      float
    notif_count:  int


def _collect_task_notifications(
    session_jsonl: Path, subagents_dir: Path, cache: TranscriptCache | None = None
) -> dict[str, _NotifLookup]:
    '''Build a ``{task_id: _NotifLookup(status, ts, prev_ts, count)}`` map for one session tree.

    Scans the top-level session ``.jsonl`` AND every ``subagents/agent-*.jsonl``
    — a nested agent's completion notification lands in its PARENT AGENT's own
    transcript, not necessarily in the top-level session file, so every
    transcript in the tree must be scanned. Aggregates every
    ``<task-notification>`` seen per task-id, first deduping the
    queue-operation/user twin pair each logical notification is written as
    (see ``_dedupe_notifications``/``NOTIF_DEDUPE_WINDOW_SECONDS``): the
    occurrence with the latest timestamp decides ``status``/``ts`` (so a
    later re-notification of a resumed agent wins), the occurrence with the
    SECOND-latest timestamp (if any) gives ``prev_ts``, and ``count`` is the
    number of DISTINCT (deduped) notifications observed for that task-id —
    the real run count, not the raw record count (a resumed agent notifies
    more than once).

    When cache is not None, per-session persistent tail state enables warm-start.
    '''
    by_task: dict[str, list[_Notification]] = {}

    def _absorb(path: Path) -> None:
        for note in _tail_read_notifications(path, cache=cache):
            if note.task_id:
                by_task.setdefault(note.task_id, []).append(note)

    if session_jsonl.is_file():
        _absorb(session_jsonl)
    if subagents_dir.is_dir():
        try:
            for jsonl in subagents_dir.glob('agent-*.jsonl'):
                _absorb(jsonl)
        except OSError:
            pass

    result: dict[str, _NotifLookup] = {}
    for task_id, notes in by_task.items():
        # A notification with no usable timestamp (e.g. a copy embedded in an
        # api-request-blob record) is not a run boundary: it would count as an
        # extra run and anchor prev_ts at 0.
        notes = [n for n in notes if n.ts > 0]
        if not notes:
            continue
        by_ts   = _dedupe_notifications(notes)
        latest  = by_ts[-1]
        prev_ts = by_ts[-2].ts if len(by_ts) >= 2 else 0.0
        result[task_id] = _NotifLookup(
            status=latest.status, ts=latest.ts, prev_ts=prev_ts, notif_count=len(by_ts),
        )
    return result


class Activity(NamedTuple):
    'Last activity of a transcript.'
    kind: str                  # 'tool_use' | 'text' | 'thinking' | 'waiting' | ''
    name: str                  # tool name for 'tool_use', first line for 'text'
    inp:  dict[str, object]    # tool input for 'tool_use'


class ParseResult(NamedTuple):
    'Metrics of one transcript (see parse_transcript).'
    billed_in:        int
    cache_read_in:    int
    output:           int
    first_ts:         float
    model:            str
    last_activity:    Activity
    end_ts:           float
    run_start_ts:     float
    last_activity_ts: float


_EMPTY_PARSE = ParseResult(0, 0, 0, 0.0, '', Activity('', '', {}), 0.0, 0.0, 0.0)


# Text Claude Code writes, as a `user` record, when a run is stopped (user
# interrupt, or `TaskStop` on a parent). No notification follows for a child.
_INTERRUPT_MARKER = '[Request interrupted by user'


def _is_interrupt_record(d: dict[str, Any]) -> bool:
    """True when a parsed `user` record's own text block starts with the marker.

    Tool results (and assistant text) can quote the marker, so only a
    top-level text block of a user record counts.
    """
    msg     = d.get('message')
    content = msg.get('content') if isinstance(msg, dict) else None
    return d.get('type') == 'user' and isinstance(content, list) and any(
        isinstance(item, dict) and item.get('type') == 'text'
        and str(item.get('text', '')).startswith(_INTERRUPT_MARKER)
        for item in content
    )


def _fold_interrupt(interrupted_ts: float, ln: str) -> float:
    """The interrupt timestamp after one transcript line (0.0 = not interrupted).

    Any later `user` or `assistant` record means the agent was resumed. Lines
    are only JSON-parsed when they could set or clear the value.
    """
    if not interrupted_ts and _INTERRUPT_MARKER not in ln:
        return interrupted_ts
    try:
        d = json.loads(ln)
        if not isinstance(d, dict) or d.get('type') not in ('user', 'assistant'):
            return interrupted_ts
        return _parse_iso_to_epoch(d.get('timestamp', '')) if _is_interrupt_record(d) else 0.0
    except (ValueError, TypeError, AttributeError):
        return interrupted_ts


def _parse_init(resume_after: float) -> dict[str, Any]:
    """Fresh walk state for parse_transcript's fold (JSON-serialisable).

    ``usage`` maps message id -> [billed_in, cache_read_in, output] in
    first-seen order (JSON objects keep it); a repeat write replaces the value
    in place, so the LAST-inserted id holds the run totals. ``cur`` is the
    message-scoped activity accumulator: ``tool`` is ``[name, input]`` or None,
    ``text`` the first-line snippet of the last text block or None, and ``ts``
    the timestamp of the first line of the current message (the moment a
    thinking block began).
    """
    return {
        'resume_after': resume_after,
        'usage':        {},
        'first_ts':     0.0,
        'run_start_ts': 0.0,
        'end_ts':       0.0,
        'model':        '',
        'bash':         {},
        'bg_done_ts':   0.0,
        'interrupted_ts': 0.0,
        'cur': {'mid': '', 'tool': None, 'text': None, 'has_content': False, 'ts': 0.0},
    }


def _parse_fold(state: dict[str, Any], lines: list[bytes]) -> dict[str, Any]:
    """Advance parse_transcript's walk state over complete transcript lines."""
    resume_after = state['resume_after']
    usage_by_id  = state['usage']
    cur          = state['cur']
    for raw in lines:
        ln = raw.decode('utf-8', errors='ignore')
        state['bg_done_ts'] = max(state.get('bg_done_ts', 0.0), bash_fold_line(state['bash'], ln))
        state['interrupted_ts'] = _fold_interrupt(state['interrupted_ts'], ln)
        # Keep reading timestamped lines past the first one only while a
        # resume boundary was supplied and its run_start_ts is not yet found.
        need_run_start = resume_after > 0.0 and state['run_start_ts'] == 0.0
        if ('"timestamp"' in ln) and (state['first_ts'] == 0.0 or need_run_start):
            try:
                d = json.loads(ln)
                ts_raw = d.get('timestamp', '')
                if ts_raw:
                    parsed = _parse_iso_to_epoch(ts_raw)
                    if state['first_ts'] == 0.0:
                        state['first_ts'] = parsed
                    if need_run_start and parsed > resume_after:
                        state['run_start_ts'] = parsed
            except (ValueError, TypeError, AttributeError):
                pass
        if '"usage"' not in ln or '"assistant"' not in ln:
            continue
        try:
            d = json.loads(ln)
        except (ValueError, TypeError):
            continue
        if not isinstance(d, dict):
            continue
        msg = d.get('message') or {}
        mid = msg.get('id')
        # Terminal-state check runs on EVERY assistant+usage line, independent
        # of message-id dedup. Last-write-wins: a later end_turn overwrites an
        # earlier end_ts, and a later non-terminal line clears it (a warm
        # agent can be resumed after its turn ends).
        try:
            stop    = msg.get('stop_reason')
            ts_raw  = d.get('timestamp', '')
            line_ts = _parse_iso_to_epoch(ts_raw) if ts_raw else 0.0
            # Workflow workers never emit end_turn: they finish by calling the
            # StructuredOutput tool (stop_reason tool_use), which is terminal.
            if (stop == 'end_turn' or _calls_structured_output(msg)) and line_ts:
                state['end_ts'] = line_ts
            elif stop != 'end_turn' and not _calls_structured_output(msg):
                state['end_ts'] = 0.0
        except (ValueError, TypeError, AttributeError):
            line_ts = 0.0
        if not mid:
            continue
        first_sight = mid not in usage_by_id
        # Last-line-wins per id: streamed usage counters grow across writes.
        u = msg.get('usage') or {}
        usage_by_id[mid] = [
            (u.get('input_tokens', 0) or 0) + (u.get('cache_creation_input_tokens', 0) or 0),
            u.get('cache_read_input_tokens', 0) or 0,
            u.get('output_tokens', 0) or 0,
        ]
        # Activity is message-scoped: accumulate across streamed writes of the
        # same id (tool_use > text > thinking), reset when the id changes.
        if mid != cur['mid']:
            cur.update(mid=mid, tool=None, text=None, has_content=False, ts=0.0)
        if not cur.get('ts') and line_ts:
            # First line of this message: for a thinking block this is when
            # the model started thinking.
            cur['ts'] = line_ts
        for item in (msg.get('content') or []):
            if not isinstance(item, dict):
                continue
            cur['has_content'] = True
            kind = item.get('type', '')
            if kind == 'tool_use':
                raw_inp = item.get('input') or {}
                inp = {
                    k: _sanitize(v) if isinstance(v, str) else v
                    for k, v in raw_inp.items()
                } if isinstance(raw_inp, dict) else {}
                cur['tool'] = [_sanitize(str(item.get('name', '') or '')), inp]
            elif kind == 'text':
                snippet = ''
                for line in str(item.get('text', '') or '').splitlines():
                    stripped = line.strip()
                    if stripped:
                        snippet = _sanitize(stripped)
                        break
                cur['text'] = snippet
        if first_sight and not state['model']:
            state['model'] = msg.get('model') or ''
    return state


def _parse_result(state: dict[str, Any], totals_only: bool) -> ParseResult:
    """Derive the ParseResult from a walk state."""
    usage_by_id = state['usage']
    # Each usage block is the CUMULATIVE prompt for that turn, so the
    # last-inserted id already carries the totals; never sum across turns.
    billed_in, cache_read_in, output = (
        next(reversed(usage_by_id.values())) if usage_by_id else (0, 0, 0)
    )
    model         = ''
    last_activity = Activity('', '', {})
    last_activity_ts = 0.0
    if not totals_only:
        model = state['model']
        cur   = state['cur']
        last_activity_ts = float(cur.get('ts', 0.0) or 0.0)
        # Prefer the last tool_use (a trailing narration must not mask it),
        # then the last text block's first non-empty line, then thinking.
        if cur['tool'] is not None:
            last_activity = Activity('tool_use', cur['tool'][0], cur['tool'][1])
        elif cur['text'] is not None:
            last_activity = Activity('text', cur['text'], {})
        elif cur['has_content']:
            last_activity = Activity('thinking', '', {})
    return ParseResult(
        billed_in, cache_read_in, output, state['first_ts'], model,
        last_activity, state['end_ts'], state['run_start_ts'], last_activity_ts,
    )


def parse_transcript_state(
    jsonl: Path,
    resume_after: float = 0.0,
    *,
    cache: TranscriptCache | None = None,
    st: os.stat_result | None = None,
) -> dict[str, Any] | None:
    """The fold state behind parse_transcript, or None when the file cannot be stat'd.

    Besides the metric walk it carries the in-flight Bash calls (`bash`), so one
    read of the transcript serves both the metrics and the process attribution.
    """
    if cache is not None and st is None:
        try:
            st = jsonl.stat()
        except OSError:
            return None
    return fold_file(
        cache, str(jsonl), st, 'parse', repr(float(resume_after)),
        lambda: _parse_init(resume_after), _parse_fold, PARSE_FOLD_VERSION,
    )


def parse_transcript(
    jsonl: Path,
    resume_after: float = 0.0,
    *,
    cache: TranscriptCache | None = None,
    st: os.stat_result | None = None,
    totals_only: bool = False,
) -> ParseResult:
    """Parse one agent-*.jsonl transcript into the subagent metrics.

    Module-level so the workflow cohort reader (info/workflows.py) can call the
    identical token/activity/Done logic without duplicating it.

    ``resume_after``, when positive, is the caller's resume-boundary timestamp
    (typically the last-seen ``<task-notification>`` before the run being
    displayed). ``run_start_ts`` is then the timestamp of the FIRST line that
    postdates it, or ``0.0`` when ``resume_after`` is ``0.0`` or no later line
    exists. Never raises; an unreadable transcript yields zeroes.

    The walk is an incremental fold (see parsecache.fold_file): with a cache
    the walk state is stored per (path, resume_after) and only newly appended
    complete lines are folded on the next call. The result always equals a
    full parse of the same file. ``totals_only`` shares the same state and
    blanks ``model`` and ``last_activity`` in the result.
    """
    state = parse_transcript_state(jsonl, resume_after, cache=cache, st=st)
    return _EMPTY_PARSE if state is None else _parse_result(state, totals_only)


def _build_tree_index(
    subs: list[RunningSubagent],
) -> tuple[dict[int, list[RunningSubagent]], list[RunningSubagent]]:
    '''Build the parent→children map and root list shared by the tree helpers.

    Matches each ``sub.parent_id`` against a sibling's ``agent_id`` (with or
    without the ``agent-`` filename prefix); an agent whose parent is unknown
    or not present in ``subs`` becomes a root. Returns ``(children, roots)``
    where ``children`` is keyed by ``id(parent)`` — the shared traversal
    primitive behind ``tree_order``, ``group_trees``, and (transitively)
    ``cap_tree_groups``.
    '''
    by_id: dict[str, RunningSubagent] = {}
    for sub in subs:
        if sub.agent_id:
            by_id[sub.agent_id] = sub
            by_id[sub.agent_id.removeprefix('agent-')] = sub
    children: dict[int, list[RunningSubagent]] = {}
    roots: list[RunningSubagent] = []
    for sub in subs:
        parent = by_id.get(sub.parent_id) if sub.parent_id else None
        if parent is not None and parent is not sub:
            children.setdefault(id(parent), []).append(sub)
        else:
            roots.append(sub)
    return children, roots


def _agent_has_live_signal(sub: RunningSubagent) -> bool:
    'True when the subagent has no terminal signal or still has an in-flight Bash call.'
    return sub.end_ts == 0 or bool(sub.bash_inflight)


def _agent_is_live(sub: RunningSubagent) -> bool:
    'True while a subagent is still running, has no terminal signal, or has an in-flight Bash call.'
    return subagent_status(sub) == 'running' or _agent_has_live_signal(sub)


def _waiting_starts(subs: list[RunningSubagent]) -> dict[int, float]:
    '''Latest start time of a live child, keyed by ``id(parent)``.

    A parent whose transcript is silent because it is blocked on a child uses
    this as the start of its waiting timer, so the timer tracks the age of the
    worker it is waiting for rather than the parent's own last write.
    '''
    children, _roots = _build_tree_index(subs)
    starts: dict[int, float] = {}
    for parent_id, kids in children.items():
        live_starts = [
            kid.run_start_ts or kid.first_timestamp
            for kid in kids
            if _agent_is_live(kid)
        ]
        if live_starts:
            starts[parent_id] = max(live_starts)
    return starts


def tree_order(subs: list[RunningSubagent]) -> list[tuple[RunningSubagent, int, bool]]:
    '''Order a visible cohort parent-first for the tree view.

    Returns ``(sub, depth, is_last_child)`` triples in depth-first order:
    children group directly under their parent (matched by ``parent_id``
    against the parent's ``agent_id``, with or without the ``agent-`` filename
    prefix), siblings keep first_timestamp order, and an agent whose parent is
    unknown or not in ``subs`` renders as a top-level root (depth 0,
    is_last_child False). Pure ordering — no ANSI, no glyphs.
    '''
    children, roots = _build_tree_index(subs)
    out: list[tuple[RunningSubagent, int, bool]] = []

    def walk(sub: RunningSubagent, depth: int, last: bool) -> None:
        out.append((sub, depth, last))
        kids = children.get(id(sub), [])
        for i, kid in enumerate(kids):
            walk(kid, depth + 1, i == len(kids) - 1)

    for root in roots:
        walk(root, 0, False)
    return out


def _subtree_has_active(sub: RunningSubagent, children: dict[int, list[RunningSubagent]]) -> bool:
    '''True if ``sub`` itself is still running, or any transitive descendant is.

    Used to decide tree-connector colour (bright white vs grey) — a column
    stays white as long as it can still lead a viewer's eye to a live agent.
    '''
    if not subagent_is_terminal(subagent_status(sub)):
        return True
    return any(_subtree_has_active(kid, children) for kid in children.get(id(sub), []))


def tree_order_full(
    subs: list[RunningSubagent],
) -> list[tuple[RunningSubagent, int, bool, bool, tuple[bool, ...], tuple[bool, ...], bool]]:
    '''Like ``tree_order``, plus the extra shape info the box-drawing prefix
    needs: whether the node itself has children, and — for each ancestor
    between this node and the (implicit, never-rendered) main thread —
    whether that ancestor still has siblings following it below (the
    classic ``tree``-command rule for when an ancestor column keeps drawing
    ``│`` vs goes blank).

    Top-level agents (depth 0) branch directly off the main thread, which
    is itself an implicit parent that's never rendered as a row — so
    depth-0 agents are treated as siblings of each other (ordered the same
    way ``_build_tree_index`` returns ``roots``) exactly like any other
    sibling group, and DO get their own elbow/branch glyph. Only the main
    thread itself contributes no prefix column.

    Returns ``(sub, depth, is_last_child, has_children, ancestor_continues,
    ancestor_active, own_active)`` tuples. ``is_last_child`` is real at every
    depth, including 0 (True iff this is the last visible top-level agent).
    ``ancestor_continues`` has one entry per ancestor level from depth 0 up to
    (not including) this node's own depth. Entry ``k`` (0-indexed, ancestor at
    depth ``k``) is ``True`` when that ancestor is *not* its own parent's/
    siblings-group's last child (so the vertical line must keep running past
    that depth to reach a later sibling).

    ``ancestor_active`` mirrors ``ancestor_continues`` one-for-one: entry
    ``k`` is ``True`` when the vertical run at that ancestor level still has
    a *running* agent somewhere ahead of it (a later, not-yet-visited sibling
    subtree at that level, or a live descendant reached through this row's
    own path) — so the connector column should paint bright white instead of
    grey. ``own_active`` is ``True`` when this node itself, or any of its own
    descendants, is still running — the colour for this row's own elbow +
    branch glyph. Where a column is shared by multiple rows (the classic
    tree "trunk"), active wins: it only takes one live descendant anywhere
    under that column to keep the whole run white.
    '''
    children, roots = _build_tree_index(subs)
    out: list[tuple[RunningSubagent, int, bool, bool, tuple[bool, ...], tuple[bool, ...], bool]] = []

    def walk(
        sub: RunningSubagent,
        depth: int,
        last: bool,
        own_later_active: bool,
        ancestors: tuple[bool, ...],
        ancestors_active: tuple[bool, ...],
    ) -> None:
        kids = children.get(id(sub), [])
        own_active = _subtree_has_active(sub, children)
        out.append((sub, depth, last, bool(kids), ancestors, ancestors_active, own_active))
        # This node's own continuation (not-last) becomes an ancestor column
        # for its children, at every depth — including depth 0, since
        # top-level agents now draw their own elbow too. The colour of that
        # column, for a given child `i`, is TWO conditions OR'd: (a) does
        # `sub` have a later CHILD (after `i`) with a live descendant — the
        # original "shared trunk, active wins" case a sibling fork needs; or
        # (b) does `sub` ITSELF have a later SIBLING (in `sub`'s own group)
        # with a live descendant, i.e. `own_later_active` — a fixed property
        # of `sub`'s own position, computed once by the caller below. Using
        # only (a) left a vertical spine dashed under `sub`'s LAST child even
        # though the branch `sub` belongs to continues on, active, via a
        # later sibling of `sub` itself — the column has to answer BOTH
        # "more active children below `sub`" and "more active content below
        # `sub`'s own row", since both draw through the same column.
        child_ancestors = ancestors + (not last,)
        for i, kid in enumerate(kids):
            kid_later_active   = any(_subtree_has_active(sib, children) for sib in kids[i + 1:])
            column_active      = kid_later_active or own_later_active
            child_ancestors_active = ancestors_active + (column_active,)
            walk(kid, depth + 1, i == len(kids) - 1, kid_later_active, child_ancestors, child_ancestors_active)

    for i, root in enumerate(roots):
        root_later_active = any(_subtree_has_active(r, children) for r in roots[i + 1:])
        walk(root, 0, i == len(roots) - 1, root_later_active, (), ())
    return out


def group_trees(subs: list[RunningSubagent]) -> list[list[RunningSubagent]]:
    '''Group a candidate cohort into parent-rooted trees.

    Each group is a root (an agent whose parent isn't in ``subs``) plus every
    transitive descendant, linked the same way as ``tree_order`` (matched by
    ``parent_id`` against ``agent_id``, with or without the ``agent-``
    prefix). Within a group, members appear in discovery order (root first,
    then each child's own subtree); groups are returned in root
    ``first_timestamp`` order (the order ``subs`` arrives in).
    '''
    children, roots = _build_tree_index(subs)

    def collect(sub: RunningSubagent, out: list[RunningSubagent]) -> None:
        out.append(sub)
        for kid in children.get(id(sub), []):
            collect(kid, out)

    groups: list[list[RunningSubagent]] = []
    for root in roots:
        group: list[RunningSubagent] = []
        collect(root, group)
        groups.append(group)
    return groups


def cap_tree_groups(subs: list[RunningSubagent], cap: int) -> list[RunningSubagent]:
    '''Cap a visible cohort for tree mode without splitting a parent from a
    still-active child.

    Groups ``subs`` into parent-rooted trees (``group_trees``) and evicts
    whole groups — fully-finished groups first (lowest max ``end_ts``
    evicted first), then still-active groups (lowest max ``mtime`` evicted
    first) — until the total entry count is <= ``cap``. Eviction always
    removes a complete group, so a parent with a still-running descendant
    is never separated from it; only entirely-finished groups are dropped
    ahead of any group containing a live agent. A group is never evicted
    down to zero: whole-group eviction stops once a single group remains,
    and if that last group alone still exceeds ``cap``, it is trimmed in
    place (root kept, only its most-recently-active ``cap - 1`` descendants
    kept) rather than dropped entirely.
    '''
    groups = group_trees(subs)
    total = sum(len(g) for g in groups)
    if total <= cap:
        return subs

    finished = sorted(
        (g for g in groups if all(sub.end_ts > 0 for sub in g)),
        key=lambda g: max(sub.end_ts for sub in g),
    )
    active = sorted(
        (g for g in groups if any(sub.end_ts == 0 for sub in g)),
        key=lambda g: max(sub.mtime for sub in g),
    )

    kept = groups[:]
    for g in finished:
        if total <= cap or len(kept) == 1:
            break
        kept.remove(g)
        total -= len(g)
    if total > cap:
        for g in active:
            if total <= cap or len(kept) == 1:
                break
            kept.remove(g)
            total -= len(g)

    kept_ids = {id(g) for g in kept}
    ordered = [g for g in groups if id(g) in kept_ids]

    if total > cap and len(ordered) == 1:
        # A single group survives eviction but still exceeds cap on its own
        # (e.g. one root plus more live children than fit). Trim within it
        # instead of dropping it wholesale: keep the root, plus the
        # most-recently-active cap - 1 descendants, in original order.
        # Live members outrank finished ones here regardless of recency: a
        # finished row lingering out its retention window must never displace
        # a still-running sibling. Among equals, most-recently-active wins,
        # which for finished members is oldest-finished-evicted-first.
        root, *descendants = ordered[0]
        keep_ids = {
            id(sub) for sub in
            sorted(
                descendants,
                key=lambda sub: (sub.end_ts == 0, sub.mtime if sub.end_ts == 0 else sub.end_ts),
                reverse=True,
            )[:cap - 1]
        }
        trimmed = [root] + [sub for sub in descendants if id(sub) in keep_ids]
        return trimmed

    return [sub for g in ordered for sub in g]


def revive_background_owner(sub: RunningSubagent) -> None:
    """Keep a finished agent that owns a live background process running.

    `RunningSubagents._revive_waiting` does this from the transcript alone and
    only within `ABANDONED_HORIZON_SECONDS`; a live process proves the shell
    still runs, so the agent stays (as waiting) for as long as it does.
    """
    if sub.status == 'completed' and sub.bg_shell:
        sub.status = 'running'
        sub.end_ts = 0.0
        sub.waiting = True


class RunningSubagent:
    __slots__ = (
        'agent_type', 'description', 'billed_in', 'output', 'first_timestamp',
        'model', 'cache_read_in', 'total_input', '_last_activity', 'end_ts',
        'mtime', 'agent_id', 'jsonl_path', 'parent_id', 'spawn_depth',
        'status', 'run_count', 'is_fork', 'resumed', 'run_start_ts', 'bash_inflight',
        'last_activity_ts', 'log_text', 'waiting', 'bg_shell', 'log_suffix', 'bg_commands',
        'bg_end_ts',
    )

    def __init__(
        self,
        agent_type:      str,
        description:     str,
        billed_in:       int,
        output:          int,
        first_timestamp: float,  # epoch seconds; baseline for live duration
        model:           str = '',
        cache_read_in:   int = 0,
        total_input:     int = 0,
        last_activity:   tuple[str, str, dict[str, object]] | None = None,
        end_ts:          float = 0.0,  # authoritative <task-notification> ts; 0 while running
        mtime:           float = 0.0,  # transcript last-modified time (st_mtime)
        agent_id:        str = '',     # transcript filename stem; matches run-JSON agentId (workflow cohort)
        jsonl_path:      str = '',     # absolute path to this agent's transcript (for tool-count rescan)
        parent_id:       str = '',     # meta.json parentAgentId — spawner's agent id ('' → top-level)
        spawn_depth:     int = 0,      # meta.json spawnDepth (1 = spawned by main; 0 when absent)
        status:          str = 'running',  # "running"|"completed"|"killed"|"failed"|"stopped"
        run_count:       int = 0,      # <task-notification> occurrences seen for this agent; 0 while never finished
        is_fork:         bool = False,  # meta.json "isFork" (equivalently agentType == "fork")
        resumed:         bool = False,  # a later notification/activity postdates the last-seen notification
        run_start_ts:    float | None = None,  # start of the CURRENT run; see subagent_dur_str
        bash_inflight:   tuple[tuple[str, float], ...] = (),  # (normalised command, tool_use ts) of Bash calls still running
        last_activity_ts: float = 0.0,  # ts of the first line of the current activity (thinking start)
        log_text:        str = '',     # pre-formatted log-column text, overriding last_activity
        waiting:         bool = False,  # turn ended reported `completed`, but a background shell is still live
        bg_shell:        bool = False,  # an unresolved background shell is in `bash_inflight`
        log_suffix:      str = '',     # trailing part of `log_text` (e.g. ' +2') that truncation must keep
        bg_commands:     tuple[str, ...] = (),  # normalised texts of the unresolved background Bash calls
        bg_end_ts:       float = 0.0,  # when the last background call of this agent was resolved; 0 if never
    ) -> None:
        self.agent_type      = agent_type
        self.description      = description
        self.billed_in        = billed_in
        self.output           = output
        self.first_timestamp  = first_timestamp
        self.model            = model
        self.cache_read_in    = cache_read_in
        self.total_input      = total_input
        self.last_activity    = last_activity if last_activity is not None else Activity('', '', {})
        self.end_ts           = end_ts
        self.mtime            = mtime
        self.agent_id         = agent_id
        self.jsonl_path       = jsonl_path
        self.parent_id        = parent_id
        self.spawn_depth      = spawn_depth
        self.status           = status
        self.run_count        = run_count
        self.is_fork          = is_fork
        self.resumed          = resumed
        self.bash_inflight    = bash_inflight
        self.last_activity_ts = last_activity_ts
        self.log_text         = log_text
        self.waiting          = waiting
        self.bg_shell         = bg_shell
        self.log_suffix       = log_suffix
        self.bg_commands      = bg_commands
        self.bg_end_ts        = bg_end_ts
        # Per-run start anchor for duration display: the start of the CURRENT
        # run, not the agent's original spawn. Equals first_timestamp when
        # unset (never-resumed agents, and callers like info/workflows.py
        # that don't track resumption at all) — see subagent_dur_str.
        self.run_start_ts     = run_start_ts if run_start_ts is not None else first_timestamp

    @property
    def last_activity(self) -> Activity:
        return self._last_activity

    @last_activity.setter
    def last_activity(self, value: tuple[str, str, dict[str, object]]) -> None:
        # Callers may assign a plain tuple.
        self._last_activity = Activity(*value)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, RunningSubagent):
            return NotImplemented
        return self._key() == other._key()

    def _key(self) -> tuple[object, ...]:
        return (
            self.agent_type, self.description, self.billed_in, self.output,
            self.first_timestamp, self.model, self.cache_read_in, self.total_input,
            self.last_activity, self.end_ts, self.mtime, self.agent_id,
            self.jsonl_path, self.parent_id, self.spawn_depth,
            self.status, self.run_count, self.is_fork, self.resumed,
            self.run_start_ts, self.bash_inflight, self.last_activity_ts,
            self.log_text, self.waiting, self.bg_shell, self.log_suffix, self.bg_commands,
            self.bg_end_ts,
        )

    __hash__ = None  # type: ignore[assignment]

    @property
    def finished_ts(self) -> float:
        '''When the row's expiry clock starts: the agent's end, or later when its last
        background command ended. An unresolved background call whose process is gone
        has no end record, so the transcript's last write stands in for it.'''
        if self.end_ts <= 0:
            return 0.0
        return max(self.end_ts, self.bg_end_ts, self.mtime if self.bg_shell else 0.0)

    @property
    def is_done(self) -> bool:
        '''Derived, not stored: true once an authoritative end_ts is set.'''
        return self.end_ts > 0

    def __repr__(self) -> str:
        return (f'RunningSubagent(agent_type={self.agent_type!r}, description={self.description!r}, '
                f'billed_in={self.billed_in}, output={self.output}, first_timestamp={self.first_timestamp}, '
                f'model={self.model!r}, cache_read_in={self.cache_read_in}, total_input={self.total_input}, '
                f'last_activity={self.last_activity!r}, end_ts={self.end_ts}, mtime={self.mtime}, '
                f'agent_id={self.agent_id!r}, jsonl_path={self.jsonl_path!r}, '
                f'parent_id={self.parent_id!r}, spawn_depth={self.spawn_depth}, '
                f'status={self.status!r}, run_count={self.run_count}, is_fork={self.is_fork}, '
                f'resumed={self.resumed}, run_start_ts={self.run_start_ts}, '
                f'last_activity_ts={self.last_activity_ts}, log_text={self.log_text!r})')


class RunningSubagents:
    __slots__ = ('subagents', 'totals_only_ids')

    def __init__(self, subagents: list[RunningSubagent] | None = None, totals_only_ids: dict[str, float] | None = None) -> None:
        self.subagents = subagents if subagents is not None else []
        # Map of agent_id -> boundary_ts for agents parsed in totals_only mode.
        # Used by visible() to re-parse full versions when transitioning from
        # cache-fast to cache-miss. Empty frozenset by default; stored as dict
        # with boundary_ts values to enable clean re-parse calls.
        self.totals_only_ids = totals_only_ids if totals_only_ids is not None else {}

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, RunningSubagents):
            return NotImplemented
        return self.subagents == other.subagents

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f'RunningSubagents(subagents={self.subagents!r})'

    # Cohort grace: seconds after the last end_ts before a fully-Done section
    # retires. Default only: ``[agents] finished_display_seconds``, passed as
    # visible(linger_seconds=), overrides this and FINISHED_DISPLAY_SECONDS.
    # Kept equal to FINISHED_DISPLAY_SECONDS (and to the layout layer's
    # constants.SUBAGENT_RETENTION_SECONDS) so a fully-done cohort doesn't
    # retire sooner than a finished member of a still-dirty cohort would.
    COHORT_GRACE_SECONDS = 30
    # Janitor horizon: total-silence threshold to sweep a dirty cohort (no end_turn);
    # also the recency-window fallback when no prompt-marker is available
    JANITOR_HORIZON_SECONDS = 60
    # Abandoned horizon: silence threshold applied to a still-running member
    # (end_ts == 0) before the janitor sweep treats it as orphaned rather than
    # merely quiet. A genuinely-alive subagent can go transcript-silent for
    # well over a minute (long tool call, extended thinking); only a much
    # longer gap is real evidence of a crashed/abandoned agent-*.jsonl.
    ABANDONED_HORIZON_SECONDS = 1800
    # Liveness window: silence threshold for "still writing" vs "idle/done" (straggler keep)
    LIVENESS_WINDOW_SECONDS = 30
    # Finished-member linger: how long a Done member of a still-dirty cohort
    # stays visible after its end_ts. Matches constants.SUBAGENT_RETENTION_SECONDS
    # so the info layer no longer retires a finished row an entire minute before
    # the layout's own retention horizon would. It is a MAXIMUM, not a
    # guarantee — cap_tree_groups still evicts finished rows early (oldest
    # end_ts first) whenever live members need the room.
    FINISHED_DISPLAY_SECONDS = 30
    # Terminal-signal skew: how far a transcript write may postdate a terminal
    # status/end_ts and still be attributed to clock skew between the writer of
    # the signal and the writer of the transcript. Beyond it, the write is
    # proof the agent outlived the signal (see from_session's invalidation).
    TERMINAL_SKEW_SECONDS = 5
    # Keep the old name as an alias so existing code that references it still works
    STALE_SECONDS = LIVENESS_WINDOW_SECONDS

    @classmethod
    def from_session(
        cls,
        session_id: str,
        project_dir: str,
        now: float | None = None,
        *,
        cache: TranscriptCache | None = None,
        linger_seconds: float | None = None,
    ) -> RunningSubagents:
        if not session_id or not project_dir:
            return cls()
        # now is injectable for tests; defaults to wall-clock time so the
        # ABANDONED_HORIZON_SECONDS fallback below is deterministic under test.
        if now is None:
            now = time.time()
        # Match Claude Code's projects/ dir convention: replace every non-
        # alphanumeric character with '-'. Works on both Unix
        # ('/home/user/my-project' -> '-home-user-my-project') and Windows
        # ('C:\\Users\\desal\\Project' -> 'C--Users-desal-Project'). The old
        # logic was Unix-only because it normalized only '/' and relied on a
        # leading slash producing the '-' prefix that Claude Code uses on
        # Unix; on Windows paths start with a drive letter (no leading '-'
        # in CC's dir name) so the f-string prefix gave a wrong path.
        project_slug = re.sub(r'[^A-Za-z0-9]', '-', project_dir)
        session_dir = projects_dir() / project_slug / session_id
        subagents_dir = session_dir / 'subagents'
        if not subagents_dir.is_dir():
            return cls()
        # Authoritative completion source (never prose): scan the top-level
        # session .jsonl AND every subagents/agent-*.jsonl for structured
        # <task-notification> records, keyed by task-id == agent-<id>.jsonl
        # filename stem minus the "agent-" prefix. See _collect_task_notifications.
        session_jsonl = projects_dir() / project_slug / f'{session_id}.jsonl'
        notif_map = _collect_task_notifications(session_jsonl, subagents_dir, cache=cache)
        subagents: list[RunningSubagent] = []
        totals_only_ids: dict[str, float] = {}
        try:
            for meta in subagents_dir.glob('*.meta.json'):
                agent_type = ''
                description = ''
                parent_id = ''
                spawn_depth = 0
                is_fork = False
                meta_model = ''
                tool_use_id = ''
                try:
                    data = json.loads(meta.read_text())
                    agent_type = _sanitize(data.get('agentType', '') or '')
                    description = _sanitize(data.get('description', '') or '')
                    # Parentage (tree view): parentAgentId names the spawning
                    # agent's id; spawnDepth is 1 for main-spawned agents. Both
                    # are absent in older metas → top-level fallback.
                    parent_id = str(data.get('parentAgentId', '') or '')
                    raw_depth = data.get('spawnDepth', 0)
                    spawn_depth = int(raw_depth) if isinstance(raw_depth, (int, float)) else 0
                    is_fork = bool(data.get('isFork', False)) or agent_type == 'fork'
                    meta_model = str(data.get('model', '') or '')
                    # toolUseId names the Agent/Task tool_use that spawned this
                    # agent — the join key for the tier-1 toolUseResult signal
                    # below (found in the spawning transcript's tool_result).
                    tool_use_id = str(data.get('toolUseId', '') or '')
                except Exception:
                    continue
                # The spawning transcript: top-level session file when there's
                # no parentAgentId, else the parent agent's own transcript
                # (a nested spawn's tool_result lands in ITS spawner's file,
                # same locality rule <task-notification> scanning documents).
                parent_jsonl = subagents_dir / f'agent-{parent_id}.jsonl' if parent_id else session_jsonl

                jsonl = meta.with_suffix('').with_suffix('.jsonl')
                if not jsonl.is_file():
                    continue
                try:
                    st = jsonl.stat()
                    mtime = st.st_mtime
                except OSError:
                    continue

                # Authoritative status, checked in priority order:
                #
                # Tier 1 (preferred): the SPAWNING transcript's own tool_result
                # record for the Agent/Task tool_use that created this agent —
                # a structured `toolUseResult.status` field written by Claude
                # Code core itself, not agent-authored prose. It fires even
                # when no <task-notification> was ever emitted. Only a
                # confirmed 'completed' status is trusted here; other values
                # haven't been observed in the wild yet (see the
                # subagent-completion-signals investigation), so anything else
                # falls through to the tiers below rather than risk a false
                # positive.
                #
                # Tiers 1 and 2 are resolved BEFORE the transcript parse below
                # (moved up from their old post-parse position) so notif_ts/
                # prev_notif_ts are available to pick the parse's resume-
                # boundary argument — letting the same streaming pass locate
                # run_start_ts instead of a second whole-file re-read. Tier 3
                # (below the parse call) still needs the parse's own
                # the parsed end_ts and is unaffected by this reordering: it
                # only ever fires when tiers 1/2 left status=='running', in
                # which case boundary_ts is computed from that same 'running'
                # state either way.
                status        = 'running'
                run_count     = 0
                notif_ts      = 0.0
                prev_notif_ts = 0.0
                end_ts        = 0.0
                if tool_use_id and parent_jsonl.is_file():
                    tool_result = _tail_read_tool_results(parent_jsonl, cache=cache).get(tool_use_id)
                    if tool_result is not None and tool_result[0] == 'completed':
                        status = 'completed'
                        end_ts = tool_result[1] if tool_result[1] > 0 else mtime

                # Tier 2: <task-notification> scan. Always consulted for
                # run_count/resumed bookkeeping (a same-task-id notifying more
                # than once is the resume signal, independent of tier 1), but
                # only overrides `status` while tier 1 hasn't already resolved
                # it — an unrecognised or missing notification NEVER means
                # done on its own (bias rule).
                task_id = jsonl.stem.removeprefix('agent-')
                lookup = notif_map.get(task_id) or notif_map.get(jsonl.stem)
                if lookup is not None:
                    run_count     = lookup.notif_count
                    notif_ts      = lookup.ts
                    prev_notif_ts = lookup.prev_ts
                    raw_status = lookup.status
                    if status == 'running' and raw_status in _TERMINAL_STATUSES:
                        status = raw_status
                        end_ts = notif_ts
                # Resumed: more than one notification seen, or the transcript
                # kept being written after the last-seen notification (a
                # resumed agent appends more turns to the same jsonl).
                resumed = run_count > 1 or (notif_ts > 0 and mtime > notif_ts)

                # Terminal-signal invalidation, moved up from its original
                # post-tier-3 position: it depends only on mtime (already
                # stat'd above) and end_ts as tiers 1/2 left it, never on the
                # transcript parse below, and tier 3 (below the parse call)
                # only ever assigns end_ts = mtime exactly when it fires — so
                # `mtime - end_ts` is trivially 0 there and this check is
                # unconditionally a no-op for it either way. Evaluating it
                # here lets boundary_ts (below) see the FINAL running/
                # terminal verdict before the transcript is even parsed, so a
                # stale terminal notification whose transcript kept being
                # written doesn't collapse run_start_ts onto the notification
                # instead of the live resume boundary. A terminal signal is
                # only believable while the transcript agrees with it: a
                # stall watchdog can emit <status>failed</status> for an
                # agent that is in fact still working, and a transcript write
                # postdating the signal by more than the skew tolerance
                # proves it outlived the signal. `resumed` is computed above
                # and deliberately survives this.
                if end_ts > 0 and mtime - end_ts > cls.TERMINAL_SKEW_SECONDS:
                    status = 'running'
                    end_ts = 0.0

                # Per-run start boundary for duration display (subagent_dur_str),
                # resolved from tiers 1/2 + the invalidation verdict above
                # (tier 3 below never changes this pick: it only ever fires
                # when status is STILL 'running' here, i.e. no notification
                # matched at all, so boundary_ts is 0.0 in that branch either
                # way):
                #  - still running (no terminal signal, or one just
                #    invalidated above): the run in progress started right
                #    after the LATEST notification (the end of the previous
                #    run) — or, if never notified, there's no notification
                #    boundary at all (0.0 -> first_timestamp below).
                #  - finished with more than one notification seen: the
                #    DISPLAYED run is bracketed by the SECOND-TO-LAST
                #    notification (its start) and the last one (its end,
                #    already end_ts) — anchoring on the latest notification
                #    here would collapse run_start_ts onto end_ts itself
                #    (~0:00 duration on a real multi-minute run).
                #  - finished with at most one notification: no resume
                #    bracket exists; 0.0 -> first_timestamp below.
                if status == 'running':
                    boundary_ts = notif_ts
                elif run_count > 1:
                    boundary_ts = prev_notif_ts if prev_notif_ts > 0 else notif_ts
                else:
                    boundary_ts = 0.0

                # Decide whether to use totals_only mode: when cache is available,
                # the agent is conclusively retired, and not yet cached as terminal.
                use_totals_only = False
                if cache is not None and _conclusively_retired(now, status, end_ts, mtime, linger_seconds):
                    if not cache.is_terminal(str(jsonl), st):
                        use_totals_only = True
                        totals_only_ids[jsonl.stem] = boundary_ts

                walk = parse_transcript_state(jsonl, boundary_ts, cache=cache, st=st)
                parsed = _EMPTY_PARSE if walk is None else _parse_result(walk, use_totals_only)
                bash_calls = bash_inflight(walk.get('bash', {})) if walk is not None else ()
                bg_shell = walk is not None and bash_has_background(walk.get('bash', {}))
                bg_texts = bash_background_texts(walk.get('bash', {})) if walk is not None else ()
                bg_end_ts = float(walk.get('bg_done_ts', 0.0)) if walk is not None else 0.0

                # An interrupted or TaskStop-cascaded child gets no
                # notification; its own transcript is the only terminal signal.
                # `stopped` is not `completed`, so _revive_waiting and
                # revive_background_owner leave it finished.
                interrupted_ts = float(walk.get('interrupted_ts', 0.0)) if walk is not None else 0.0
                if status == 'running' and interrupted_ts > 0:
                    status = 'stopped'
                    end_ts = interrupted_ts

                # Mark as terminal in cache if conclusively retired.
                if cache is not None and _conclusively_retired(now, status, end_ts, mtime, linger_seconds):
                    cache.mark_terminal(str(jsonl))

                model = meta_model or parsed.model

                run_start_ts = (
                    (parsed.run_start_ts if parsed.run_start_ts > 0 else boundary_ts)
                    if boundary_ts > 0 else parsed.first_ts
                )

                # Tier 3 (last resort): lost-notification staleness fallback.
                # Neither tier 1 nor tier 2 ever fired — an upstream
                # event-emission gap — but the agent's own last assistant line
                # already carries a terminal stop_reason (end_turn, via
                # parse_transcript's end_ts) AND the transcript has
                # gone silent for the full ABANDONED_HORIZON_SECONDS — the same
                # long horizon visible() already uses to sweep orphaned
                # end_ts==0 members. Gating on both conditions (not stop_reason
                # alone) is what keeps this from reintroducing the reverted
                # end_turn-only false positive described in parse_transcript's
                # NOTE: a normal fast-finishing agent is still well within the
                # horizon and keeps waiting for a real tier-1/tier-2 signal.
                if status == 'running' and parsed.end_ts > 0 and now - mtime > cls.ABANDONED_HORIZON_SECONDS:
                    status = 'completed'
                    end_ts = mtime

                subagents.append(RunningSubagent(
                    agent_type      = agent_type,
                    description     = description,
                    billed_in       = parsed.billed_in,
                    output          = parsed.output,
                    first_timestamp = parsed.first_ts,
                    model           = model,
                    cache_read_in   = parsed.cache_read_in,
                    total_input     = parsed.billed_in + parsed.cache_read_in,
                    last_activity   = parsed.last_activity,
                    end_ts          = end_ts,
                    mtime           = mtime,
                    agent_id        = jsonl.stem,
                    jsonl_path      = str(jsonl),
                    parent_id       = parent_id,
                    spawn_depth     = spawn_depth,
                    status          = status,
                    run_count       = run_count,
                    is_fork         = is_fork,
                    resumed         = resumed,
                    run_start_ts    = run_start_ts,
                    bash_inflight   = bash_calls,
                    last_activity_ts = parsed.last_activity_ts,
                    bg_shell        = bg_shell,
                    bg_commands     = bg_texts,
                    bg_end_ts       = bg_end_ts,
                ))
        except OSError:
            pass
        cls._revive_waiting(subagents, now)
        subagents.sort(key=lambda s: s.first_timestamp)
        return cls(subagents=subagents, totals_only_ids=totals_only_ids)

    @classmethod
    def _revive_waiting(cls, subs: list[RunningSubagent], now: float) -> None:
        '''Turn a `completed` agent that holds a background shell back into a running one.

        Claude Code reports `completed` when an agent's turn ends, even while
        it waits on a background shell. Only the agent that holds the shell is
        revived (`bg_shell`: an unresolved background entry, dropped once the
        shell's own completion notice or a TaskStop is seen). Its parents are
        not marked waiting; `_live_ancestors` keeps them visible, shown as
        finished. Only `completed` is revived (never killed/failed/stopped), and
        only while its transcript is within ABANDONED_HORIZON_SECONDS.
        '''
        for sub in subs:
            if (
                sub.status == 'completed' and sub.end_ts > 0 and sub.bg_shell
                and now - sub.mtime <= cls.ABANDONED_HORIZON_SECONDS
            ):
                sub.status = 'running'
                sub.end_ts = 0.0
                sub.waiting = True

    @classmethod
    def _live_ancestors(cls, subs: list[RunningSubagent], now: float) -> set[int]:
        '''ids of the agents that have a still-writing descendant.

        An agent is live when it carries no terminal signal (end_ts == 0) and
        its transcript was written within LIVENESS_WINDOW_SECONDS. Walking up
        each live agent's parent chain marks the whole branch above it, keyed
        by ``id(sub)`` to match _build_tree_index's identity convention.
        '''
        by_id: dict[str, RunningSubagent] = {}
        for sub in subs:
            if sub.agent_id:
                by_id[sub.agent_id] = sub
                by_id[sub.agent_id.removeprefix('agent-')] = sub
        ancestors: set[int] = set()
        for sub in subs:
            if sub.end_ts > 0:
                continue
            # A waiting shell holder is silent by design, so it stays live for
            # the whole revival horizon rather than the short writing window.
            window = cls.ABANDONED_HORIZON_SECONDS if sub.waiting else cls.LIVENESS_WINDOW_SECONDS
            if now - sub.mtime > window:
                continue
            parent = by_id.get(sub.parent_id) if sub.parent_id else None
            # The membership guard also terminates on a parent_id cycle.
            while parent is not None and parent is not sub and id(parent) not in ancestors:
                ancestors.add(id(parent))
                parent = by_id.get(parent.parent_id) if parent.parent_id else None
        return ancestors

    def with_activity(
        self,
        now: float,
        usage: dict[str, Any] | None = None,
        *,
        usage_attribution: bool = True,
    ) -> RunningSubagents:
        """Rewrite each agent's activity to describe what it is doing now.

        A live Bash command replaces its tool call; a running parent with no
        command but a live child becomes ``waiting``; a Bash call with no live
        process becomes ``thinking`` only when ``usage_attribution`` is on (no
        process data was gathered otherwise). Other tool calls and text keep
        the transcript activity, even while the agent owns a background Bash
        process.
        """
        live = usage or {}
        waiting_starts = _waiting_starts(self.subagents)
        out: list[RunningSubagent] = []
        for sub in self.subagents:
            u = live.get(sub.agent_id)
            command = getattr(u, 'command', '')
            last = sub.last_activity.kind
            name = sub.last_activity.name
            if u is not None and command and last == 'tool_use' and name in BASH_TOOL_NAMES:
                clone = copy.copy(sub)
                clone.last_activity = Activity('tool_use', 'Bash', {'command': command})
                clone.last_activity_ts = sub.mtime
                out.append(clone)
                continue
            waiting_since = waiting_starts.get(id(sub))
            if waiting_since is None and sub.waiting:
                waiting_since = sub.mtime
            if waiting_since is not None and u is None and subagent_status(sub) == 'running':
                clone = copy.copy(sub)
                clone.last_activity = Activity('waiting', '', {})
                clone.last_activity_ts = waiting_since
                out.append(clone)
                continue
            if (
                usage_attribution
                and subagent_status(sub) == 'running'
                and u is None
                and last == 'tool_use'
                and name in BASH_TOOL_NAMES
            ):
                clone = copy.copy(sub)
                clone.last_activity = Activity('thinking', '', {})
                clone.last_activity_ts = sub.mtime
                out.append(clone)
                continue
            out.append(sub)
        return RunningSubagents(out, self.totals_only_ids)

    def visible(
        self, now: float, last_prompt_ts: float | None, linger_seconds: float | None = None,
    ) -> list[RunningSubagent]:
        '''Compute the turn-scoped cohort visible in the statusline.

        When last_prompt_ts is provided (from the prompt-boundary hook), an
        agent is a candidate if it started this turn (first_timestamp >=
        last_prompt_ts) OR it is still being written (transcript written within
        LIVENESS_WINDOW_SECONDS), which keeps stragglers from the previous turn
        that haven't finished yet, OR it has a live descendant (a supervising
        parent is transcript-silent while it waits on its children). A
        still-running agent (end_ts == 0) or one with an in-flight Bash call is
        always included regardless of transcript silence: a long tool call or
        thinking block writes nothing, so mtime alone cannot prove it stopped.

        When last_prompt_ts is None (hook unavailable), fall back to the
        JANITOR_HORIZON_SECONDS recency window: include any agent written within
        60 s, or still running (end_ts == 0).

        After computing candidates, retirement rules apply:
        - If all candidates are Done (end_ts > 0): hide once
          now - max(end_ts) > COHORT_GRACE_SECONDS (30 s clean-retire by default).
        - Otherwise (dirty cohort): hide once every member's transcript has
          been silent for JANITOR_HORIZON_SECONDS (60 s janitor sweep).
        '''
        live_parents = self._live_ancestors(self.subagents, now)
        if last_prompt_ts is not None:
            # Turn-scoped membership (Tasks 3.2 + 3.3), plus the supervising-
            # parent keep: a parent blocked in a long wait loop writes nothing
            # while its children work, so mtime alone would evict it and
            # re-root its live children at the top level. A running agent (or
            # one with an in-flight Bash call) is also kept regardless of mtime:
            # a long tool call / thinking block can be transcript-silent for
            # far longer than the liveness window.
            candidates = [
                sub for sub in self.subagents
                if sub.first_timestamp >= last_prompt_ts
                or now - sub.mtime <= self.LIVENESS_WINDOW_SECONDS
                or id(sub) in live_parents
                or _agent_has_live_signal(sub)
            ]
        else:
            # No-marker fallback (Task 3.4): recency window
            candidates = [
                sub for sub in self.subagents
                if now - sub.mtime <= self.JANITOR_HORIZON_SECONDS
                or id(sub) in live_parents
                or _agent_has_live_signal(sub)
            ]

        if not candidates:
            return []

        # Retirement logic (Task 3.3), applied per member — not all-or-
        # nothing. A single still-active sibling in the same turn-scoped
        # cohort must not keep a long-finished member visible forever; each
        # candidate is independently dropped once IT satisfies the horizon
        # for its own state. Aggregate counts ("N active") that read
        # visible() see the smaller live set as a result, which is correct.
        all_done = all(sub.end_ts > 0 for sub in candidates)

        def _retired(sub: RunningSubagent) -> bool:
            # A live Bash call is hard evidence a *still-running* agent is
            # working, even when a stale end_ts or a silent transcript says
            # otherwise. A Done agent still retires on its own horizon: a
            # background call stays in `bash_inflight` forever, so treating it
            # as live would pin the row forever.
            if sub.bash_inflight and sub.end_ts == 0:
                return False
            # A finished ancestor stays (shown finished) while a descendant
            # is live, so the tree stays connected.
            if sub.end_ts > 0 and id(sub) in live_parents:
                return False
            if sub.end_ts > 0:
                # Done member: a fully-clean cohort retires on
                # COHORT_GRACE_SECONDS; a done member sitting inside a
                # still-dirty cohort lingers for FINISHED_DISPLAY_SECONDS so it
                # doesn't vanish mid-turn while a sibling is still working.
                # The two constants are equal by design (both 30s by default, matching
                # the layout layer's SUBAGENT_RETENTION_SECONDS) but this is
                # a select, not a sum: a candidate never accumulates both
                # horizons, so raising one doesn't compound with the other.
                if linger_seconds is not None:
                    horizon = linger_seconds
                else:
                    horizon = self.COHORT_GRACE_SECONDS if all_done else self.FINISHED_DISPLAY_SECONDS
                return now - sub.finished_ts > horizon
            # Still-running (end_ts == 0): no terminal signal at all, so
            # silence alone under an hour is not evidence it is dead -- it
            # may just be mid long-tool-call or extended thinking. Require
            # the much longer ABANDONED_HORIZON_SECONDS before sweeping.
            return now - sub.mtime > self.ABANDONED_HORIZON_SECONDS

        visible_list = [sub for sub in candidates if not _retired(sub)]

        # Task 3.10: Re-parse agents that were cached in totals_only mode.
        # When a cache hit exists for a totals_only parse (because the agent
        # was conclusively retired on an earlier render), we have blanked fields
        # (model='', last_activity=('', '', {})). If the agent is still visible,
        # re-run a full parse to restore real values and keep them in sync with
        # the cached tail state. This re-parse is idempotent (re-entering visible()
        # must not re-parse again) because the boundary_ts comes from the stored
        # totals_only_ids dict, which was populated at from_session time and never
        # changes; the cache itself detects the miss and returns None for a full
        # parse, triggering a re-read and re-store.
        if self.totals_only_ids:
            reparsed_subs = {}
            for sub in visible_list:
                if sub.agent_id in self.totals_only_ids:
                    boundary_ts = self.totals_only_ids[sub.agent_id]
                    jsonl = Path(sub.jsonl_path)
                    try:
                        parsed = parse_transcript(jsonl, boundary_ts, totals_only=False)
                        # Rebuild the agent with the full-fidelity values.
                        # Every other field (bash_inflight, bg_*, waiting, log_*) carries over.
                        sub_rebuilt = RunningSubagent(**{
                            **{slot.lstrip('_'): getattr(sub, slot.lstrip('_')) for slot in RunningSubagent.__slots__},
                            'billed_in':        parsed.billed_in,
                            'output':           parsed.output,
                            'first_timestamp':  parsed.first_ts,
                            'model':            parsed.model,
                            'cache_read_in':    parsed.cache_read_in,
                            'total_input':      parsed.billed_in + parsed.cache_read_in,
                            'last_activity':    parsed.last_activity,
                            'run_start_ts':     parsed.run_start_ts if parsed.run_start_ts > 0 else boundary_ts if boundary_ts > 0 else parsed.first_ts,
                            'last_activity_ts': parsed.last_activity_ts,
                        })
                        reparsed_subs[id(sub)] = sub_rebuilt
                    except OSError:
                        pass

            # Replace reparsed agents in both self.subagents and the returned list.
            if reparsed_subs:
                self.subagents = [reparsed_subs.get(id(s), s) for s in self.subagents]
                visible_list = [reparsed_subs.get(id(s), s) for s in visible_list]
                # Clear totals_only_ids to prevent re-parsing on next visible() call.
                self.totals_only_ids.clear()

        return visible_list

    @staticmethod
    def _parse_transcript(
        jsonl: Path, resume_after: float = 0.0,
    ) -> ParseResult:
        # Thin delegator to the module-level parse_transcript, kept so existing
        # callers/tests referencing RunningSubagents._parse_transcript still work.
        return parse_transcript(jsonl, resume_after)


def _conclusively_retired(
    now: float, status: str, end_ts: float, mtime: float, linger_seconds: float | None = None,
) -> bool:
    '''Conservative predicate: True only when an agent is provably permanently done.

    Returns True when ALL of:
    - status is terminal (in _TERMINAL_STATUSES)
    - end_ts > 0 (authoritative completion signal received)
    - now - end_ts > max(FINISHED_DISPLAY_SECONDS, COHORT_GRACE_SECONDS) + TERMINAL_SKEW_SECONDS
      (the agent ended long enough ago to survive clock-skew reconciliation and
      cohort-retirement grace periods combined)
    - now - mtime > ABANDONED_HORIZON_SECONDS + TERMINAL_SKEW_SECONDS (the transcript
      has gone silent for long enough that we can be confident no resume will land)

    This is a conservative predicate: false negatives (returning False when an agent
    is actually conclusively retired) are free and harmless — the agent stays
    listed a bit longer. False positives (returning True for a live agent) would be
    caught and corrected by task 3.10's re-parse logic in visible(), but avoiding
    them here keeps the cache work minimal.

    Used to determine when to cache a transcript as conclusively terminal
    (cache.mark_terminal) and whether to do a fast totals_only parse instead of
    a full parse.
    '''
    return (
        status in _TERMINAL_STATUSES
        and end_ts > 0
        and now - end_ts > (
            max(RunningSubagents.FINISHED_DISPLAY_SECONDS, RunningSubagents.COHORT_GRACE_SECONDS)
            if linger_seconds is None else linger_seconds
        ) + RunningSubagents.TERMINAL_SKEW_SECONDS
        and now - mtime > RunningSubagents.ABANDONED_HORIZON_SECONDS + RunningSubagents.TERMINAL_SKEW_SECONDS
    )
