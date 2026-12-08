import datetime
import re

_ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')


def strip_ansi(s: str) -> str:
    return _ANSI_RE.sub('', s)


def iso_ts(epoch: float) -> str:
    '''An epoch as the UTC ISO-8601 string Claude Code writes into transcripts.

    Fixture timestamps must be derived from the fixture's own clock: a
    hardcoded literal paired with a wall-clock st_mtime makes the transcript
    look like it was written days after the terminal signal, which
    RunningSubagents treats (correctly) as a stale signal.
    '''
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def touching_labels(plain: str, texts: list[str]) -> list[tuple[str, str]]:
    '''Pairs of header labels that meet with no border cell between them.

    `plain` is an ANSI-stripped border row; `texts` the plain label texts that
    were requested for it (abbreviated forms are matched too).
    '''
    from yas.constants import LABEL_ABBREVIATIONS
    from yas.render.text import superscript
    spans = []
    for text in dict.fromkeys(texts):
        for form in (superscript(text), superscript(LABEL_ABBREVIATIONS.get(text, text))):
            i = plain.find(form)
            if i >= 0:
                spans.append((i, i + len(form), text))
                break
    return [(a[2], b[2]) for a in spans for b in spans if a[1] == b[0]]
