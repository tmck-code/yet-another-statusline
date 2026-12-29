"""Text measurement and formatting helpers."""

from __future__ import annotations
import bisect
import functools
import os

from yas.constants import (
    _ANSI_RE,
    ARROWS_C_FIRST,
    ARROWS_C_LAST,
    ASCII_TRANSLATE,
    DEFAULT_MAX_WIDTH,
    ELLIPSIS,
    EMOJI_FIRST,
    EMOJI_LAST,
    GITHUB_TRANSLATE,
    MIDDLE_DOT,
    RESET,
    STRIKE,
    UNICODE_TRANSLATE,
    UNSTRIKE,
    WIDE_FIRSTS,
    WIDE_RANGES,
    terminal_width_path,
)


def terminal_width() -> int:
    # Deferred: only sessions running under tmux pay the subprocess import +
    # fork/exec; a plain terminal never touches subprocess at all.
    if 'TMUX_PANE' in os.environ:
        import subprocess
        try:
            w = int(subprocess.run([
                "tmux", "display-message", "-p", "-t", f"{os.environ['TMUX_PANE']}", "'#{pane_width}'"
            ], capture_output=True, text=True, timeout=0.2).stdout.strip().replace("'", ""))
            if w > 0:
                return w
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass

    try:
        w = int(terminal_width_path().read_text().strip())
        if w > 0:
            return w
    except (OSError, ValueError):
        pass

    try:
        cols = int(os.environ.get('COLUMNS', '0'))
        if cols > 0:
            return cols
    except ValueError:
        pass

    # os.get_terminal_size (stdout) replaces shutil.get_terminal_size: same
    # probe minus the COLUMNS check already done above, and it avoids pulling
    # shutil -> bz2/lzma/zlib at import time.
    try:
        w = os.get_terminal_size().columns
    except OSError:
        w = 0
    if w > 0:
        return w

    for fd in (2, 1, 0):
        try:
            return os.get_terminal_size(fd).columns
        except OSError:
            pass

    try:
        tty_fd = os.open('/dev/tty', os.O_RDONLY)
        try:
            return os.get_terminal_size(tty_fd).columns
        finally:
            os.close(tty_fd)
    except OSError:
        pass

    return DEFAULT_MAX_WIDTH


def _replaced_in_single_width(ch: str) -> bool:
    'True for the emoji that single-width mode swaps for a placeholder.'
    cp = ord(ch)
    return EMOJI_FIRST <= cp <= EMOJI_LAST and not ARROWS_C_FIRST <= cp <= ARROWS_C_LAST


@functools.cache
def _is_wide(ch: str) -> bool:
    'True when ``ch`` occupies 2 terminal columns.'
    # The table covers CJK, fullwidth forms and BMP emoji. Nerd Font PUA and
    # Supplemental Arrows-C are not in it, so they stay narrow.
    if _replaced_in_single_width(ch):
        return True
    cp = ord(ch)
    i = bisect.bisect_right(WIDE_FIRSTS, cp) - 1
    return i >= 0 and cp <= WIDE_RANGES[i][1]


def _visible_width(s: str) -> int:
    plain = _ANSI_RE.sub('', s) if '\x1b' in s else s
    # U+1100 is the first wide codepoint, so text below it is its own width.
    if plain.isascii() or max(plain) < '\u1100':
        return len(plain)
    return len(plain) + sum(map(_is_wide, plain))


def cut_width(s: str, w: int) -> str:
    """Longest prefix of escape-free ``s`` that fits in ``w`` columns.

    A wide char that would straddle the limit is dropped, so the result can be
    one column short of ``w``.
    """
    head = s[:max(0, w)]  # every char is at least one column
    if head.isascii():
        return head
    used = 0
    for i, ch in enumerate(head):
        used += 2 if _is_wide(ch) else 1
        if used > w:
            return head[:i]
    return head


def pad_right(s: str, w: int) -> str:
    'Column-aware ``str.ljust``.'
    return s + ' ' * max(0, w - _visible_width(s))


def pad_left(s: str, w: int) -> str:
    'Column-aware ``str.rjust``.'
    return ' ' * max(0, w - _visible_width(s)) + s


def _ansi_byte_offset(ansi: str, plain_idx: int) -> int:
    """Str index in ``ansi`` of visible position ``plain_idx``, ANSI escapes skipped whole (clamped to ``len(ansi)``)."""
    pos = 0
    vis = 0
    while pos < len(ansi) and vis < plain_idx:
        m = _ANSI_RE.match(ansi, pos)
        if m:
            pos = m.end()
            continue
        pos += 1
        vis += 1
    return pos


def clip_visible(s: str, w: int) -> str:
    """Clip ``s`` to ``w`` visible columns, appending ``ELLIPSIS`` + ``RESET`` if it overflows.

    ``s`` returned unchanged when it already fits. Cuts on a visible-column
    boundary via ``_ansi_byte_offset`` so embedded ANSI escapes survive intact.
    ``w <= 0`` returns ``''`` -- there is no room for even the ellipsis itself,
    so emitting one would make the result 1 column wider than the budget
    (the caller's divider/border lands one column short).

    When it does clip (``w >= 2``), the LAST column is always reserved as a
    blank pad, not spent on the ellipsis -- every other cell in this row ends
    ``' │'`` (a pad column before the divider/border), and a clipped cell
    that ran its ellipsis flush to that column would end ``'…│'`` instead,
    one column tighter than its neighbours (and, since ``ELLIPSIS`` is
    East-Asian-ambiguous width, rendered 2 cols wide by some terminals --
    doubly reason not to let it sit flush against a border). At ``w == 1``
    there is no room for both the ellipsis and the pad, so the ellipsis alone
    is returned.
    """
    if w <= 0:
        return ''
    if _visible_width(s) <= w:
        return s
    if w == 1:
        return f'{ELLIPSIS}{RESET}'
    kept = cut_width(_ANSI_RE.sub('', s), w - 2)
    cut  = _ansi_byte_offset(s, len(kept))
    gap  = ' ' * (w - 1 - _visible_width(kept))  # 2 when a wide char was dropped
    return f'{s[:cut]}{ELLIPSIS}{RESET}{gap}'


def strike(s: str) -> str:
    """Wrap ``s``'s non-blank core in SGR 9 (strikethrough), padding excluded.

    Used to mark every text field of a finished subagent. Leading/trailing
    spaces are left OUTSIDE the escape so a right-justified or ljust-padded
    field doesn't draw a rule across its own padding cells, and an all-blank
    field (a shed lines/tok column) is returned untouched. SGR 9/29 are
    zero-width and stripped by ``_visible_width``, so this never moves a
    column; it must therefore be applied only at paint time, after the width
    math has measured the raw text.
    """
    core = s.strip(' ')
    if not core:
        return s
    lead  = len(s) - len(s.lstrip(' '))
    trail = len(s) - len(s.rstrip(' '))
    return f'{" " * lead}{STRIKE}{core}{UNSTRIKE}{" " * trail}'


def to_ascii(s: str) -> str:
    """Replace every Nerd Font PUA glyph with its single-char ASCII fallback.

    Width-preserving (1 PUA col -> 1 ASCII col), so applying it to a finished
    render leaves every border/elbow column exactly where it was."""
    return s.translate(ASCII_TRANSLATE)


# Narrow glyph plus a pad: 2 columns, like the emoji it replaces.
SINGLEWIDTH_PLACEHOLDER = f'{MIDDLE_DOT} '


def to_singlewidth(s: str) -> str:
    """Replace every emoji in ``s`` with ``SINGLEWIDTH_PLACEHOLDER``.

    Width-preserving: it runs on a finished render, so a shorter replacement
    would pull that row's right border out of line. Other wide characters (CJK,
    fullwidth forms) are kept and measure 2 columns, as in normal mode."""
    if s.isascii():
        return s
    return ''.join(SINGLEWIDTH_PLACEHOLDER if _replaced_in_single_width(ch) else ch for ch in s)


def apply_glyph_mode(s: str, mode: str) -> str:
    """Apply the selected glyph mode as a single final pass over a finished render.

    nerdfont -> identity (no pass); ascii -> PUA+frame ASCII fallback table;
    unicode -> PUA-only non-PUA Unicode table; github -> browser-wide+PUA fold to
    EAW-narrow/ASCII (paste-safe). An unknown mode is treated as nerdfont
    (identity) — defensive; config already validates the value upstream.
    Single-width mode is orthogonal (see ``apply_glyphs``)."""
    if mode == 'ascii':
        return s.translate(ASCII_TRANSLATE).translate(_SUPERSCRIPT_TO_ASCII)
    if mode == 'unicode':
        return s.translate(UNICODE_TRANSLATE)
    if mode == 'github':
        return s.translate(GITHUB_TRANSLATE).translate(_SUPERSCRIPT_TO_ASCII)
    return s


def apply_glyphs(s: str, mode: str, single_width: bool) -> str:
    """Combine the glyph ``mode`` with the orthogonal ``single_width`` replacement.

    Runs ``apply_glyph_mode`` first, then replaces emoji when ``single_width``
    is set, so the replacement can pair with any mode."""
    out = apply_glyph_mode(s, mode)
    if single_width:
        out = to_singlewidth(out)
    return out


def _middle_ellipsis(text: str, max_w: int) -> str:
    if max_w <= 1:
        return ELLIPSIS
    if _visible_width(text) <= max_w:
        return text
    left_vis  = (max_w - 1) // 2
    right_vis = max_w - 1 - left_vis

    # Escape-free text (the common case: long prompt lines) needs no
    # tokeniser; both ends are cut by column width.
    if '\x1b' not in text:
        suffix_s = cut_width(text[::-1], right_vis)[::-1]
        return cut_width(text, left_vis) + ELLIPSIS + suffix_s

    # Tokenise into (is_escape, string) pairs to preserve ANSI across the cut.
    tokens: list[tuple[bool, str]] = []
    i = 0
    while i < len(text):
        m = _ANSI_RE.match(text, i)
        if m:
            tokens.append((True, m.group()))
            i = m.end()
        else:
            tokens.append((False, text[i]))
            i += 1

    def _take(toks: list[tuple[bool, str]], n: int) -> list[str]:
        out: list[str] = []
        seen = 0
        for is_esc, tok in toks:
            if is_esc:
                out.append(tok)
            else:
                seen += 2 if _is_wide(tok) else 1
                if seen > n:
                    break
                out.append(tok)
        return out

    prefix = _take(tokens, left_vis)
    suffix = _take(list(reversed(tokens)), right_vis)
    suffix.reverse()

    return ''.join(prefix) + ELLIPSIS + ''.join(suffix)


# ASCII -> Unicode superscript glyphs for section labels. Every glyph is a
# non-PUA, width-1 character (modifier letters + the superscript block), so
# `_visible_width(superscript(s)) == len(s)` holds. Characters with no standard
# superscript form (e.g. 'q', and capitals F/Q/S/X/Y/Z) are intentionally
# absent and pass through unchanged — substituting a wrong-letter or wide glyph
# would break the width-equals-length invariant the label overlay relies on.
# 'C' uses U+A7F2 MODIFIER LETTER CAPITAL C (Latin Extended-D) — the only
# standard superscript-style capital C; it is not in the Private Use Area, so
# it is exempt from the PUA hoist rule, but it's still narrow (width 1).
_SUPERSCRIPT = {
    'a': 'ᵃ', 'b': 'ᵇ', 'c': 'ᶜ', 'd': 'ᵈ', 'e': 'ᵉ', 'f': 'ᶠ', 'g': 'ᵍ',
    'h': 'ʰ', 'i': 'ⁱ', 'j': 'ʲ', 'k': 'ᵏ', 'l': 'ˡ', 'm': 'ᵐ', 'n': 'ⁿ',
    'o': 'ᵒ', 'p': 'ᵖ', 'r': 'ʳ', 's': 'ˢ', 't': 'ᵗ', 'u': 'ᵘ', 'v': 'ᵛ',
    'w': 'ʷ', 'x': 'ˣ', 'y': 'ʸ', 'z': 'ᶻ',
    'A': 'ᴬ', 'B': 'ᴮ', 'C': 'ꟲ', 'D': 'ᴰ', 'E': 'ᴱ', 'G': 'ᴳ', 'H': 'ᴴ', 'I': 'ᴵ',
    'J': 'ᴶ', 'K': 'ᴷ', 'L': 'ᴸ', 'M': 'ᴹ', 'N': 'ᴺ', 'O': 'ᴼ', 'P': 'ᴾ',
    'R': 'ᴿ', 'T': 'ᵀ', 'U': 'ᵁ', 'V': 'ⱽ', 'W': 'ᵂ',
    '0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶',
    '7': '⁷', '8': '⁸', '9': '⁹',
    '+': '⁺', '/': 'ᐟ', '(': '⁽', ')': '⁾', ' ': ' ',
}


def superscript(s: str) -> str:
    # Map each character to its superscript glyph, passing unmapped characters
    # through unchanged. Every mapped glyph is width-1, so the result keeps the
    # same visible column width as the input.
    return ''.join(_SUPERSCRIPT.get(ch, ch) for ch in s)


# Inverse of _SUPERSCRIPT: fold the wide-layout section-label superscripts back to
# plain ASCII for the paste-safe glyph modes. The superscript/modifier-letter block
# is non-ASCII (so `ascii` mode would leak it) and partly EAW-ambiguous/browser-wide
# (e.g. ⁿ U+207F, so `github` mode would render it double-width). Every value is a
# distinct width-1 glyph, so this {codepoint: ascii} map is a clean width-preserving
# str.translate table. `unicode` mode keeps the superscripts — they render fine there.
_SUPERSCRIPT_TO_ASCII = {ord(v): k for k, v in _SUPERSCRIPT.items()}


def _token_offsets(plain: str) -> list[int]:
    """0-indexed start positions of each whitespace-separated run in `plain`.

    Used to anchor section labels over the value they name: the caller strips
    ANSI from a rendered content string, finds the value token's start here, and
    adds the section's absolute start column. The glyphs that precede/compose the
    measured values (Nerd-Font PUA icons, arrows) are all width-1, so a codepoint
    position equals a column position for the content this is used on."""
    offs: list[int] = []
    i, n = 0, len(plain)
    while i < n:
        if plain[i] != ' ':
            offs.append(i)
            while i < n and plain[i] != ' ':
                i += 1
        else:
            i += 1
    return offs


def fmt_tok(n: int) -> str:
    # Promote at the rounding boundary (>= 999.95 rounds to 1000.0 at .1f) so the
    # result never exceeds 6 visible chars ("999.9B") and stays within the token
    # column budget (IN_W/CACHE_W/OUT_W = 6). Without the billions tier, a
    # multi-billion day total renders as "4660.5M" (7 chars) and pushes that
    # row's dividers one cell out of alignment.
    if n >= 999_950_000:
        return f'{n/1_000_000_000:.1f}B'
    if n >= 999_950:
        return f'{n/1_000_000:.1f}M'
    if n >= 1000:
        return f'{n/1000:.1f}K'
    return str(n)


def fmt_tok_fixed(n: int) -> str:
    """3-significant-figure `fmt_tok` variant for constant-width subagent-row columns.

    `fmt_tok` always uses 1 decimal ('.1f'), so a single-digit mantissa ('7.5M')
    and a double-digit one ('56.8K') land at different visible widths once the
    unit suffix is added. Subagent-row columns (the tok/share cluster and the
    lines-read/-written pair) stack many rows in a cohort and need every value
    at the SAME width so the trailing '%'/unit glyphs line up — this variant
    fixes that by using 2 decimals when the mantissa has 1 digit and 0 when it
    has 3, so every value renders at 3 significant figures.

    Deliberately NOT used by the session-level input/cache/output row or day
    totals (`fmt_tok` unchanged there) — only per-subagent columns need
    cross-row alignment; a single session/day row has nothing to align against.
    """
    if n >= 999_950_000:
        div, suf = 1_000_000_000, 'B'
    elif n >= 999_950:
        div, suf = 1_000_000, 'M'
    elif n >= 1000:
        div, suf = 1_000, 'K'
    else:
        return str(n)
    val = n / div
    for decimals in (2, 1, 0):
        s = f'{val:.{decimals}f}'
        if len(s.split('.')[0]) == 3 - decimals:
            return f'{s}{suf}'
    return f'{val:.0f}{suf}'  # defensive fallback; every n above should hit the loop


def sparkline_width(terminal_width: int) -> int:
    if terminal_width >= 130:
        return 30
    if terminal_width >= 110:
        return 20
    if terminal_width >= 90:
        return 10
    return 0
