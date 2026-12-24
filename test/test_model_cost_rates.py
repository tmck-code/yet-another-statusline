import pytest
from yas.session import Model


class TestModelCostRates:
    def test_opus_rates(self) -> None:
        m = Model(id='claude-opus-4-7', display_name='Opus 4.7')
        assert m.cost_rates == (5.00, 25.00, 0.50)

    # https://platform.claude.com/docs/en/about-claude/pricing
    @pytest.mark.parametrize(('model_id', 'rates'), [
        ('claude-fable-5-2', (8, 40, 0.20)),
        ('claude-fable-5-1', (10, 50, 0.25)),
        ('claude-fable-5', (10, 50, 1.00)),
        ('claude-mythos-5-2', (8, 40, 0.20)),
        ('claude-mythos-5-1', (10, 50, 0.25)),
        ('claude-opus-5-6', (4, 20, 0.20)),
        ('claude-opus-5-5', (4, 20, 0.20)),
        ('claude-opus-5', (5, 25, 0.50)),
        ('claude-opus-4-8', (5, 25, 0.50)),
        ('claude-opus-4-8[1m]', (5, 25, 0.50)),
        ('claude-opus-4-6', (5, 25, 0.50)),
        ('claude-opus-4-5-20251101', (5, 25, 0.50)),
        ('us.anthropic.claude-opus-4-5-20251101-v1:0', (5, 25, 0.50)),
        ('claude-opus-4-1-20250805', (15, 75, 1.50)),
        ('claude-opus-4-20250514', (15, 75, 1.50)),
        ('claude-3-opus-20240229', (15, 75, 1.50)),
        ('claude-sonnet-5-6', (2, 10, 0.10)),
        ('claude-sonnet-5-5', (2, 10, 0.10)),
        ('claude-sonnet-5', (2, 10, 0.20)),
        ('claude-sonnet-4-6', (3, 15, 0.30)),
        ('claude-sonnet-4-5-20250929', (3, 15, 0.30)),
        ('claude-sonnet-4@20250514', (3, 15, 0.30)),
        ('claude-3-7-sonnet-20250219', (3, 15, 0.30)),
        ('claude-haiku-5-5', (0.10, 0.50, 0.01)),
        ('claude-haiku-4-5-20251001', (1, 5, 0.10)),
        ('claude-3-5-haiku-20241022', (0.80, 4, 0.08)),
    ])
    def test_rates_by_version(self, model_id: str, rates: tuple[float, float, float]) -> None:
        assert Model(id=model_id).cost_rates == rates

    def test_version_from_id_when_display_name_has_none(self) -> None:
        m = Model(id='claude-opus-5-5', display_name='Opus')
        assert m.cost_rates == (4.00, 20.00, 0.20)

    def test_haiku_rates_via_id(self) -> None:
        m = Model(id='claude-haiku-4-5-20251001', display_name='')
        assert m.cost_rates == (1.00, 5.00, 0.10)

    def test_sonnet_rates(self) -> None:
        m = Model(id='claude-sonnet-4-6')
        assert m.cost_rates == (3.00, 15.00, 0.30)

    def test_fable_rates(self) -> None:
        m = Model(id='claude-fable-5')
        assert m.cost_rates == (10.00, 50.00, 1.00)

    def test_mythos_rates(self) -> None:
        m = Model(id='claude-mythos-5')
        assert m.cost_rates == (10.00, 50.00, 1.00)

    def test_unknown_model_default_rates(self) -> None:
        m = Model(id='gpt-5')
        assert m.cost_rates == (3.00, 15.00, 0.30)

    # ---------------------------------------------------------------------------
    # 4.2  display_name is preferred over id for matching
    # ---------------------------------------------------------------------------

    def test_display_name_preferred_over_id(self) -> None:
        # id says 'haiku' but display_name says 'Opus' → opus rates
        m = Model(id='claude-haiku-3', display_name='Opus 3')
        assert m.cost_rates == (15.00, 75.00, 1.50)

    def test_display_name_empty_falls_back_to_id(self) -> None:
        # display_name empty → id used for matching
        m = Model(id='claude-haiku-4-5', display_name='')
        assert m.cost_rates == (1.00, 5.00, 0.10)

    def test_case_insensitive_opus(self) -> None:
        m = Model(id='CLAUDE-OPUS-4', display_name='')
        assert m.cost_rates == (15.00, 75.00, 1.50)

    def test_case_insensitive_haiku(self) -> None:
        m = Model(id='', display_name='HAIKU 4.5')
        assert m.cost_rates == (1.00, 5.00, 0.10)

    def test_case_insensitive_fable(self) -> None:
        m = Model(id='', display_name='FABLE 5')
        assert m.cost_rates == (10.00, 50.00, 1.00)

    def test_case_insensitive_mythos(self) -> None:
        m = Model(id='', display_name='MYTHOS 5')
        assert m.cost_rates == (10.00, 50.00, 1.00)
