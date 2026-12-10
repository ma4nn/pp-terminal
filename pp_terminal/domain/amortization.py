"""
    Copyright (C) 2025-26 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de>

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

from dataclasses import dataclass
import math

import numpy as np
import pandas as pd

from pp_terminal.domain.schemas import Money, Percent

LOW_QUANTILE = 0.1
HIGH_QUANTILE = 0.9


@dataclass(frozen=True)
class MarketAssumption:
    expected_return: Percent  # arithmetic mean of the annual real return
    volatility: Percent


@dataclass(frozen=True)
class TaxAssumption:
    rate: Percent
    allowance: Money
    taxable_gain: Money  # taxable gain contained in the start capital, after the partial exemption
    exemption_rate: Percent = 0.0  # Teilfreistellung, applied to future gains as well


@dataclass(frozen=True)
class AmortizationPaths:
    gross_rate: np.ndarray
    capital: np.ndarray
    net: np.ndarray


def amortization_factor(rate: float, years: float) -> float:
    """Annuity-due factor: the capital fraction to withdraw at the start of each year so it hits zero after `years` years at return `rate`."""
    if years <= 1:  # less than one withdrawal period left: take out everything
        return 1.0
    if rate == 0:
        return 1 / years
    return rate / (1 - math.pow(1 + rate, -years)) / (1 + rate)


def _annual_growth(market: MarketAssumption, shape: tuple[int, int], seed: int) -> np.ndarray:
    # lognormal, with the arithmetic mean and standard deviation of the market assumption
    mean_growth = 1 + market.expected_return / 100
    log_variance = math.log1p((market.volatility / 100 / mean_growth) ** 2)
    shocks = np.random.default_rng(seed).standard_normal(shape)
    return np.exp(math.log(mean_growth) - log_variance / 2 + math.sqrt(log_variance) * shocks)


def simulate_amortization(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        start_capital: Money,
        years: float,
        amortization_rate: Percent,
        market: MarketAssumption,
        tax: TaxAssumption,
        paths: int,
        seed: int = 0,
) -> AmortizationPaths:
    withdrawals = max(math.floor(years + 0.5), 1)  # the horizon is rounded to whole withdrawals
    taxable_share = 1 - tax.exemption_rate / 100
    gain = min(tax.taxable_gain / taxable_share, start_capital) if taxable_share > 0 else 0.0
    growth = _annual_growth(market, (withdrawals, paths), seed)

    capital = np.full(paths, float(start_capital))
    cost_basis = np.full(paths, float(start_capital - gain))
    result = AmortizationPaths(np.empty(withdrawals), np.empty((withdrawals, paths)), np.empty((withdrawals, paths)))

    for year in range(withdrawals):
        factor = amortization_factor(amortization_rate / 100, withdrawals - year)
        gross = capital * factor
        gain_share = np.divide(capital - cost_basis, capital, out=np.zeros(paths), where=capital > 0).clip(0, 1)

        result.gross_rate[year] = factor * 100
        result.capital[year] = capital
        result.net[year] = gross - np.maximum(gross * gain_share * taxable_share - tax.allowance, 0) * tax.rate / 100

        cost_basis = np.maximum(cost_basis - gross * (1 - gain_share), 0)
        capital = (capital - gross) * growth[year]

    return result


def shortfall_rate(net: np.ndarray, minimum_net: Money) -> Percent:
    return Percent(float((net < minimum_net).mean() * 100))


def summarize_paths_per_year(simulation: AmortizationPaths, minimum_net: Money | None = None) -> pd.DataFrame:
    net = np.quantile(simulation.net, [LOW_QUANTILE, 0.5, HIGH_QUANTILE], axis=1)
    capital = np.quantile(simulation.capital, [LOW_QUANTILE, 0.5, HIGH_QUANTILE], axis=1)
    summary = pd.DataFrame({
        'year': range(1, len(simulation.gross_rate) + 1),
        'grossRate': simulation.gross_rate,
        'netP10': net[0], 'netMedian': net[1], 'netP90': net[2],
        'capitalP10': capital[0], 'capitalMedian': capital[1], 'capitalP90': capital[2],
    })
    if minimum_net is not None:
        summary['shortfallRate'] = (simulation.net < minimum_net).mean(axis=1) * 100

    return summary
