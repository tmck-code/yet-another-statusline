"""Workflow workers finish via the StructuredOutput tool, never end_turn."""
import json

from yas.info.subagents import parse_transcript


def _line(ts, content, stop='tool_use', mid='m1'):
    return json.dumps({
        'type': 'assistant', 'timestamp': ts,
        'message': {'id': mid, 'role': 'assistant', 'stop_reason': stop, 'content': content,
                    'usage': {'input_tokens': 1, 'output_tokens': 1}},
    })


def _end_ts(tmp_path, lines):
    p = tmp_path / 'agent-x.jsonl'
    p.write_text('\n'.join(lines) + '\n')
    return parse_transcript(p)[6]


def test_structured_output_marks_done(tmp_path):
    so = [{'type': 'tool_use', 'id': 't', 'name': 'StructuredOutput', 'input': {}}]
    assert _end_ts(tmp_path, [_line('2026-05-22T18:00:00Z', so)]) > 0


def test_ordinary_tool_use_not_done(tmp_path):
    bash = [{'type': 'tool_use', 'id': 't', 'name': 'Bash', 'input': {}}]
    assert _end_ts(tmp_path, [_line('2026-05-22T18:00:00Z', bash)]) == 0


def test_later_turn_clears_structured_output(tmp_path):
    so = [{'type': 'tool_use', 'id': 't', 'name': 'StructuredOutput', 'input': {}}]
    bash = [{'type': 'tool_use', 'id': 'u', 'name': 'Bash', 'input': {}}]
    lines = [_line('2026-05-22T18:00:00Z', so), _line('2026-05-22T18:00:05Z', bash, mid='m2')]
    assert _end_ts(tmp_path, lines) == 0
