"""Context-state word: map a context-fill percentage to a named state label.

Ported from Dumbometer (https://github.com/MaximoCorrea1/dumbometer), MIT,
(c) Maximo Correa Rosas — specifically the level model in ``src/config.js`` and
the label-selection logic (``computeState``) in ``src/state.js``. The mapping is
reproduced here in Python.

One deliberate difference from upstream Dumbometer: the bands start at token
positions (see ``default_context_positions``), not at percentages of the full
window. The context bar's markers and band colours use the same positions, so
the word and the bar agree.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import NamedTuple


class BarTextPlacement(NamedTuple):
    'Where the context bar draws its texts, as cell indexes.'
    amount:    str
    amount_at: int
    word_at:   int | None


def _free_runs(run_w: int, bar_w: int, blocked: Collection[int]) -> list[int]:
    'Starts of the unblocked ``run_w``-cell runs that leave one cell at each bar end.'
    return [s for s in range(1, bar_w - run_w) if not any(s <= b < s + run_w for b in blocked)]


def place_bar_text(
    bar_w:          int,
    marks:          Collection[int],
    amounts:        Sequence[str],
    word_w:         int = 0,
    word_preferred: int = 1,
) -> BarTextPlacement:
    """Place the amount text, then the state word, so that no marker is covered.

    ``amounts`` are the ASCII forms of the amount, longest first; the first one
    that is clear of ``marks`` when right-aligned is used. Otherwise the last
    form goes as far right as a gap allows. If no gap fits it, it is
    right-aligned over the markers: the one case where text covers a marker.

    The word takes the free run nearest ``word_preferred`` (on a tie, the one to
    the right) that does not touch the amount. ``word_at`` is None when no run
    fits or ``word_w`` is 0.
    """
    for amount in amounts:
        at = max(0, bar_w - len(amount) - 1)
        if not any(at <= m < at + len(amount) for m in marks):
            break
    else:
        at = max(_free_runs(len(amount), bar_w, marks), default=at)

    word_at = None
    if word_w:
        blocked = {*marks, *range(at - 1, at + len(amount) + 1)}
        word_at = min(
            _free_runs(word_w, bar_w, blocked),
            key=lambda s: (abs(s - word_preferred), s < word_preferred),
            default=None,
        )
    return BarTextPlacement(amount, at, word_at)


def default_context_positions(soft_limit: int, scale: int) -> tuple[int, ...]:
    """The four band starts in tokens, ascending.

    ``scale`` is the token count at the context bar's right end. The named
    positions are not ascending for every ``soft_limit``/``scale`` pair, and two
    of them can coincide.
    """
    half_soft_limit      = soft_limit // 2
    half_scale           = scale // 2
    three_quarters_scale = scale * 3 // 4
    return tuple(sorted((half_soft_limit, soft_limit, half_scale, three_quarters_scale)))


def context_state(used: int, labels: Sequence[str], positions: Sequence[int]) -> str:
    """Return the state label whose band contains ``used`` tokens.

    ``positions`` is N ascending token counts, the start of each band after the
    first; ``labels`` is the N+1 band names. Boundaries are inclusive on the
    lower edge (``>=``), matching Dumbometer's ``computeState``. Coincident
    positions make a zero-width band, which is skipped.

    An empty ``labels`` returns ``''``. The selected index is clamped to the last
    label, so a malformed labels/positions pairing (more positions than
    labels-1) can never index out of range.
    """
    if not labels:
        return ''
    return labels[min(context_state_index(used, positions), len(labels) - 1)]


def context_state_index(used: int, positions: Sequence[int]) -> int:
    'How many of the ascending band starts in ``positions`` ``used`` has reached.'
    return sum(used >= p for p in positions)
