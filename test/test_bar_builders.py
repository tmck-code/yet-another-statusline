import yas.renderer as renderer
from yas.constants import BarChars
from helper import strip_ansi


_r = renderer.Renderer()


def test_spec_gradient_bar_idx_wraps() -> None:
    palette_len = len(renderer.Renderer.SPEC_GRADIENTS)
    result_zero = strip_ansi(_r.spec_gradient_bar(3, 30, idx=0))
    result_wrap = strip_ansi(_r.spec_gradient_bar(3, 30, idx=palette_len))
    assert result_zero == result_wrap


def test_spec_gradient_bar_content_is_heavy_glyphs() -> None:
    # After stripping ANSI, should be 3 HEAVY glyphs
    stripped = strip_ansi(_r.spec_gradient_bar(3, 30, idx=0))
    assert stripped == BarChars.HEAVY * 3
