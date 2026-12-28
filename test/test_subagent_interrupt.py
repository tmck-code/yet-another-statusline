"""A subagent whose transcript ends in the interrupt marker is terminal."""
import json
import time
from pathlib import Path

import pytest

from helper import iso_ts
from test_running_subagents import (
    PROJECT_DIR,
    SESSION_ID,
    _assistant_line,
    _subagents_dir,
    _write_agent,
)
from test_workflow_cohort import _session_root, _write_workflow_agent
from yas.info.parsecache import TranscriptCache, cache_path
from yas.info.subagents import RunningSubagent, RunningSubagents
from yas.info.workflows import RunningWorkflows

MARKER = '[Request interrupted by user for tool use]'


def _user_line(content: object, ts: float) -> str:
    return json.dumps({'type': 'user', 'timestamp': iso_ts(ts), 'message': {'role': 'user', 'content': content}}) + '\n'


def _marker_line(ts: float, text: str = MARKER) -> str:
    return _user_line([{'type': 'text', 'text': text}], ts)


def _bash_line(ts: float, **inp: object) -> str:
    tool = {'type': 'tool_use', 'id': 'toolu_1', 'name': 'Bash', 'input': {'command': 'sleep 99', **inp}}
    return _assistant_line('m1', output_tokens=5, timestamp=iso_ts(ts), content=[tool])


def _load(tmp_home: Path, lines: list[str], now: float, cache: TranscriptCache | None = None) -> RunningSubagent:
    _write_agent(_subagents_dir(tmp_home), 'agent-x', jsonl_lines=lines, mtime=now)
    return RunningSubagents.from_session(SESSION_ID, PROJECT_DIR, now=now, cache=cache).subagents[0]


@pytest.mark.parametrize('text', [MARKER, '[Request interrupted by user]'], ids=['tool-use', 'plain'])
def test_trailing_interrupt_marker_is_stopped(tmp_home: Path, text: str) -> None:
    now = int(time.time())
    sub = _load(tmp_home, [_bash_line(now - 20), _marker_line(now - 10, text)], now)

    assert (sub.status, sub.end_ts, sub.is_done) == ('stopped', now - 10, True)


def test_interrupted_agent_retires_after_linger(tmp_home: Path) -> None:
    now = int(time.time())
    _write_agent(
        _subagents_dir(tmp_home), 'agent-x',
        jsonl_lines=[_bash_line(now - 20), _marker_line(now - 10)], mtime=now - 10,
    )
    result = RunningSubagents.from_session(SESSION_ID, PROJECT_DIR, now=now)

    assert len(result.visible(now, None)) == 1
    assert result.visible(now + RunningSubagents.COHORT_GRACE_SECONDS, None) == []


def test_interrupted_agent_with_background_shell_is_not_revived(tmp_home: Path) -> None:
    now = int(time.time())
    sub = _load(tmp_home, [_bash_line(now - 20, run_in_background=True), _marker_line(now - 10)], now)

    assert (sub.status, sub.waiting) == ('stopped', False)


@pytest.mark.parametrize(
    'later',
    [
        lambda ts: _assistant_line('m2', output_tokens=1, timestamp=iso_ts(ts)),
        lambda ts: _user_line('carry on', ts),
    ],
    ids=['assistant', 'user'],
)
def test_resumed_after_interrupt_is_running(tmp_home: Path, later) -> None:
    now = int(time.time())
    sub = _load(tmp_home, [_marker_line(now - 20), later(now - 10)], now)

    assert (sub.status, sub.end_ts) == ('running', 0.0)


@pytest.mark.parametrize(
    'line',
    [
        lambda ts: _user_line([{'type': 'tool_result', 'tool_use_id': 't', 'content': MARKER}], ts),
        lambda ts: _user_line([{'type': 'tool_result', 'tool_use_id': 't', 'content': [{'type': 'text', 'text': MARKER}]}], ts),
        lambda ts: _assistant_line('m2', timestamp=iso_ts(ts), content=[{'type': 'text', 'text': MARKER}]),
        lambda ts: _user_line([{'type': 'text', 'text': f'the log said {MARKER}'}], ts),
    ],
    ids=['tool-result', 'tool-result-blocks', 'assistant-text', 'mid-text'],
)
def test_quoted_marker_is_not_an_interrupt(tmp_home: Path, line) -> None:
    now = int(time.time())
    sub = _load(tmp_home, [line(now - 10)], now)

    assert (sub.status, sub.end_ts) == ('running', 0.0)


def test_incremental_fold_matches_full_parse(tmp_home: Path) -> None:
    now   = int(time.time())
    cache = TranscriptCache.load(cache_path(SESSION_ID))
    steps = [_bash_line(now - 30), _marker_line(now - 20), _user_line('carry on', now - 10), _marker_line(now - 5)]

    for n in range(1, len(steps) + 1):
        warm = _load(tmp_home, steps[:n], now, cache)
        cold = _load(tmp_home, steps[:n], now)
        assert (warm.status, warm.end_ts) == (cold.status, cold.end_ts)
    assert (warm.status, warm.end_ts) == ('stopped', now - 5)


def test_interrupted_workflow_worker_is_stopped(tmp_home: Path) -> None:
    now = int(time.time())
    _write_workflow_agent(_session_root(tmp_home), 'run-1', 'w1', jsonl_lines=[_bash_line(now - 20), _marker_line(now - 10)], mtime=now)

    agent = RunningWorkflows.from_session(SESSION_ID, PROJECT_DIR).workflows[0].agents[0]

    assert (agent.status, agent.end_ts) == ('stopped', now - 10)
