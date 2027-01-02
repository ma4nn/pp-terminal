"""
    Copyright (C) 2025 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de> and contributors

    This file is part of pp-terminal.

    pp-terminal is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    pp-terminal is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with pp-terminal. If not, see <http://www.gnu.org/licenses/>.
"""

from typing import cast

import numpy as np
import pandas as pd
import pytest
from pandera.typing import DataFrame

from pp_terminal.domain.amortization import (
    MarketAssumption, TaxAssumption, amortization_factor, shortfall_rate, simulate_amortization, summarize_paths_per_year,
    worst_net_change,
)
from pp_terminal.domain.schemas import TaxLotSellSchema

from tests.helpers import held_lots

_NO_TAX = TaxAssumption(rate=0.0, allowance=0.0, lots=held_lots())


def test_without_volatility_the_plan_pays_a_constant_amount_and_depletes_the_capital() -> None:
    simulation = simulate_amortization(100000.0, 30, 4.0, MarketAssumption(4.0, 0.0), _NO_TAX, paths=3)

    assert simulation.net.shape == (30, 3)
    assert simulation.net == pytest.approx(100000.0 * amortization_factor(0.04, 30))
    assert simulation.capital[0] == pytest.approx(100000.0)
    assert simulation.capital[-1] == pytest.approx(simulation.net[-1])  # the final year takes out what is left
    assert simulation.gross_rate[-1] == pytest.approx(100.0)


def test_market_below_the_assumed_return_lowers_later_withdrawals() -> None:
    simulation = simulate_amortization(100000.0, 30, 4.0, MarketAssumption(1.0, 0.0), _NO_TAX, paths=1)

    assert np.all(np.diff(simulation.net[:, 0]) < 0)
    assert simulation.net[-1, 0] > 0  # the withdrawal shrinks, the capital is never depleted early


def test_horizon_is_rounded_to_whole_withdrawals_of_equal_size() -> None:
    market = MarketAssumption(0.0, 0.0)
    shorter = simulate_amortization(100000.0, 2.4, 0.0, market, _NO_TAX, paths=1)
    longer = simulate_amortization(100000.0, 2.6, 0.0, market, _NO_TAX, paths=1)

    assert shorter.net[:, 0] == pytest.approx([100000.0 / 2] * 2)
    assert longer.net[:, 0] == pytest.approx([100000.0 / 3] * 3)


@pytest.mark.parametrize('years', [1.6, 2.49, 3.49, 29.51])
def test_fractional_horizon_does_not_inflate_the_final_withdrawal(years: float) -> None:
    simulation = simulate_amortization(100000.0, years, 4.0, MarketAssumption(4.0, 0.0), _NO_TAX, paths=1)

    assert simulation.net[:, 0] == pytest.approx(simulation.net[0, 0])
    assert simulation.gross_rate[-1] == pytest.approx(100.0)


def test_leap_day_in_the_horizon_adds_no_extra_withdrawal() -> None:
    simulation = simulate_amortization(100000.0, 1827 / 365.25, 4.0, MarketAssumption(4.0, 0.0), _NO_TAX, paths=1)

    assert simulation.net.shape == (5, 1)
    assert simulation.net[:, 0] == pytest.approx(100000.0 * amortization_factor(0.04, 5), rel=5e-3)


def test_tax_applies_to_the_gain_share_above_the_allowance() -> None:
    tax = TaxAssumption(rate=25.0, allowance=500.0, lots=held_lots((100000.0, 40000.0)))
    simulation = simulate_amortization(100000.0, 10, 0.0, MarketAssumption(0.0, 0.0), tax, paths=1)

    # 10000 gross per year with a constant 40% gain share: (4000 - 500) * 25% tax
    assert simulation.net[:, 0] == pytest.approx(10000.0 - 875.0)


def test_partial_exemption_applies_to_future_gains_as_well() -> None:
    tax = TaxAssumption(rate=25.0, allowance=0.0, lots=held_lots((100000.0, 40000.0), exempt_rate=30.0))
    simulation = simulate_amortization(100000.0, 2, 0.0, MarketAssumption(10.0, 0.0), tax, paths=1)

    # year 1: 50000 gross with a 40% gain share; year 2: 55000 gross of which 20000 + 5000 is gain; 70% of it is taxable
    assert simulation.net[:, 0] == pytest.approx([50000.0 - 20000.0 * 0.7 * 0.25, 55000.0 - 25000.0 * 0.7 * 0.25])


def test_full_exemption_leaves_the_withdrawals_untaxed() -> None:
    tax = TaxAssumption(rate=25.0, allowance=0.0, lots=held_lots((100000.0, 0.0), exempt_rate=100.0))
    simulation = simulate_amortization(100000.0, 2, 0.0, MarketAssumption(10.0, 0.0), tax, paths=1)

    assert simulation.net[:, 0] == pytest.approx([50000.0, 55000.0])


def _net_without_growth(lots: DataFrame[TaxLotSellSchema], withdrawals: int, start_capital: float = 100000.0) -> list[float]:
    tax = TaxAssumption(rate=25.0, allowance=0.0, lots=lots)
    return list(simulate_amortization(start_capital, withdrawals, 0.0, MarketAssumption(0.0, 0.0), tax, paths=1).net[:, 0])


def test_withdrawals_sell_the_oldest_lots_first() -> None:
    lots = held_lots((50000.0, 40000.0), (50000.0, 0.0))

    assert _net_without_growth(lots, 2) == pytest.approx([50000.0 - 40000.0 * 0.25, 50000.0])


def test_lots_are_sold_by_their_date_whatever_their_order() -> None:
    lots = held_lots((50000.0, 40000.0), (50000.0, 0.0))

    assert _net_without_growth(cast(DataFrame[TaxLotSellSchema], lots.iloc[::-1]), 2) == pytest.approx([50000.0 - 40000.0 * 0.25, 50000.0])


def test_deemed_income_already_taxed_lowers_the_taxable_gain() -> None:
    lots = held_lots((100000.0, 40000.0), deemed_income=10000.0)

    assert _net_without_growth(lots, 2) == pytest.approx([50000.0 - 15000.0 * 0.25] * 2)


def test_loss_of_a_lot_not_yet_sold_does_not_lower_the_tax() -> None:
    lots = held_lots((50000.0, 20000.0), (50000.0, -20000.0))

    assert _net_without_growth(lots, 2) == pytest.approx([50000.0 - 20000.0 * 0.25, 50000.0])


def test_lots_of_a_holding_sold_in_the_same_withdrawal_are_netted() -> None:
    lots = held_lots((50000.0, 20000.0), (50000.0, -20000.0))

    assert _net_without_growth(lots, 1) == pytest.approx([100000.0])


def test_loss_of_a_holding_does_not_offset_the_gain_of_another() -> None:
    lots = pd.concat([held_lots((50000.0, 20000.0)), held_lots((50000.0, -20000.0), security_id='sec-2')])

    assert _net_without_growth(cast(DataFrame[TaxLotSellSchema], lots), 1) == pytest.approx([100000.0 - 20000.0 * 0.25])


def test_cash_is_withdrawn_along_with_the_holdings_without_a_gain() -> None:
    lots = held_lots((100000.0, 40000.0))

    # 20000 gross per year, half of it from the holding with a 40% gain share
    assert _net_without_growth(lots, 10, start_capital=200000.0) == pytest.approx([20000.0 - 4000.0 * 0.25] * 10)


def test_growth_of_the_cash_is_taxed_in_full() -> None:
    tax = TaxAssumption(rate=25.0, allowance=0.0, lots=held_lots((100000.0, 0.0), exempt_rate=30.0))
    simulation = simulate_amortization(200000.0, 2, 0.0, MarketAssumption(10.0, 0.0), tax, paths=1)

    # year 2: 110000 gross with a gain of 5000 each from the holding (70% taxable) and from the cash
    assert simulation.net[:, 0] == pytest.approx([100000.0, 110000.0 - (5000.0 * 0.7 + 5000.0) * 0.25])


def test_gain_share_rises_when_the_capital_grows() -> None:
    tax = TaxAssumption(rate=25.0, allowance=0.0, lots=held_lots((100000.0, 0.0)))
    simulation = simulate_amortization(100000.0, 2, 0.0, MarketAssumption(10.0, 0.0), tax, paths=1)

    # year 1: 50000 gross without gain; year 2: 55000 gross of which 5000 is gain
    assert simulation.net[:, 0] == pytest.approx([50000.0, 55000.0 - 1250.0])


def test_market_paths_match_the_assumed_mean_and_volatility() -> None:
    simulation = simulate_amortization(1.0, 2, 0.0, MarketAssumption(5.0, 20.0), _NO_TAX, paths=200000, seed=1)
    growth = simulation.capital[1] / 0.5

    assert growth.mean() == pytest.approx(1.05, abs=0.005)
    assert growth.std() == pytest.approx(0.20, abs=0.005)


def test_same_seed_reproduces_the_paths() -> None:
    market = MarketAssumption(5.0, 15.0)
    first = simulate_amortization(100000.0, 20, 3.0, market, _NO_TAX, paths=50, seed=7)
    second = simulate_amortization(100000.0, 20, 3.0, market, _NO_TAX, paths=50, seed=7)
    other = simulate_amortization(100000.0, 20, 3.0, market, _NO_TAX, paths=50, seed=8)

    assert np.array_equal(first.net, second.net)
    assert not np.array_equal(first.net, other.net)


def test_volatility_never_depletes_the_capital_before_the_final_year() -> None:
    simulation = simulate_amortization(100000.0, 40, 6.0, MarketAssumption(4.0, 25.0), _NO_TAX, paths=2000, seed=3)

    assert np.all(simulation.net > 0)
    assert np.all(simulation.capital > 0)


def test_shortfall_rate_counts_withdrawals_below_the_minimum() -> None:
    net = np.array([[100.0, 50.0], [20.0, 30.0]])

    assert shortfall_rate(net, 40.0) == pytest.approx(50.0)
    assert shortfall_rate(net, 10.0) == pytest.approx(0.0)


def test_worst_net_change_is_the_largest_cut_between_two_years_per_path() -> None:
    net = np.array([[100.0, 100.0], [80.0, 110.0], [60.0, 120.0]])

    assert worst_net_change(net) == pytest.approx([-25.0, 0.0])
    assert worst_net_change(net[:1]) == pytest.approx([0.0, 0.0])


def test_summarize_paths_per_year_reports_quantiles_and_shortfall() -> None:
    simulation = simulate_amortization(100000.0, 20, 4.0, MarketAssumption(4.0, 20.0), _NO_TAX, paths=1000, seed=5)

    summary = summarize_paths_per_year(simulation, minimum_net=5000.0)

    assert list(summary['year']) == list(range(1, 21))
    assert np.all(summary['netP10'] <= summary['netMedian'])
    assert np.all(summary['netMedian'] <= summary['netP90'])
    assert summary.loc[0, 'capitalMedian'] == pytest.approx(100000.0)
    assert summary.loc[0, 'shortfallRate'] == 0.0
    assert summary['shortfallRate'].iloc[-1] > 0
    assert 'shortfallRate' not in summarize_paths_per_year(simulation).columns
