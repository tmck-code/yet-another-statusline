from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from claude.mon.layout import _centre_line, _pad_or_clip
from helper import strip_ansi
from yas.render.text import _visible_width

RED   = '\033[31m'
RESET = '\033[0m'


@pytest.mark.parametrize('text', ['ab\U0001F600cd', '\u6f22\u5b57\u6f22\u5b57', f'{RED}\u6f22\u5b57{RESET}ab'])
@pytest.mark.parametrize('width', range(10))
@pytest.mark.parametrize('fit', [_pad_or_clip, _centre_line])
def test_wide_text_fills_exact_width(fit, width, text):
    out = fit(text, width)
    assert _visible_width(out) == width
    assert '\x1b' not in strip_ansi(out)


@pytest.mark.parametrize(
    'text, width, expected',
    [
        ('a\U0001F600b',           2, f'a{RESET} '),
        ('\u6f22\u5b57',           3, f'\u6f22{RESET} '),
        (f'{RED}\u6f22\u5b57{RESET}', 3, f'{RED}\u6f22{RESET} '),
        (f'{RED}abcd{RESET}',      2, f'{RED}ab{RESET}'),
        ('abcdef',                 4, f'abcd{RESET}'),
        ('ab',                     4, 'ab  '),
        ('\ue0b0ab',               4, '\ue0b0ab '),
    ],
)
def test_pad_or_clip_output(text, width, expected):
    assert _pad_or_clip(text, width) == expected


@pytest.mark.parametrize(
    'text, width, expected',
    [
        ('\u6f22\u5b57',      7, ' \u6f22\u5b57  '),
        ('\u6f22\u5b57',      3, '\u6f22 '),
        (f'{RED}ab{RESET}',   6, f'  {RED}ab{RESET}  '),
        ('abc',               8, '  abc   '),
        ('abcdef',            4, 'abcd'),
    ],
)
def test_centre_line_output(text, width, expected):
    assert _centre_line(text, width) == expected
