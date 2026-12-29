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

from collections.abc import Sequence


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
