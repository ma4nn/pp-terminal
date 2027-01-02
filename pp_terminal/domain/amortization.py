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

from dataclasses import dataclass
import math

import numpy as np
import pandas as pd
from pandera.typing import DataFrame

from pp_terminal.domain.schemas import Money, Percent, TaxLotSellSchema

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
    lots: DataFrame[TaxLotSellSchema]  # held at the start, their exempt rate applies to future gains as well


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


def taxable_gains(lots: DataFrame[TaxLotSellSchema], start_capital: Money, sold: np.ndarray, gross: np.ndarray) -> np.ndarray:
    """Taxable gain of each withdrawal (a row of `gross` with a column per market path). A withdrawal sells the same
    fraction of every holding (securities account and security), oldest lots first; `sold` is the fraction of the
    holdings sold after each withdrawal. Gains and losses are netted within a holding only, like in a sale order.
    The rest of the start capital is cash, whose growth is taxed in full."""
    sold = np.concatenate([[0.0], sold])
    lots = lots.sort_index(level='date')
    lots = lots.assign(adjustedCostBasis=lots['grossProceeds'] - lots['capitalGain'] + lots['deemedIncome'])
    cash = start_capital - lots['grossProceeds'].sum()
    holdings = [(cash, 1.0, cash * np.diff(sold))]
    for _, holding in lots.groupby(level=['accountId', 'securityId'], sort=False):
        market_value = holding['grossProceeds'].sum()
        if market_value > 0:
            lot_ends = np.concatenate([[0.0], holding['grossProceeds'].cumsum() / market_value])
            cost = np.diff(np.interp(sold, lot_ends, np.concatenate([[0.0], holding['adjustedCostBasis'].cumsum()])))
            holdings.append((market_value, 1 - holding['exemptRate'].iloc[0] / 100, cost))

    taxable = np.zeros(gross.shape)
    for market_value, taxable_share, cost in holdings:
        if market_value > 0:
            gain = gross * (market_value / start_capital) - cost[:, None]
            taxable += np.maximum(gain, 0, out=gain) * taxable_share

    return taxable


def _annual_growth(market: MarketAssumption, shape: tuple[int, int], seed: int) -> np.ndarray:
    # lognormal, with the arithmetic mean and standard deviation of the market assumption
    mean_growth = 1 + market.expected_return / 100
    log_variance = math.log1p((market.volatility / 100 / mean_growth) ** 2)
    shocks = np.random.default_rng(seed).standard_normal(shape)
    return np.exp(math.log(mean_growth) - log_variance / 2 + math.sqrt(log_variance) * shocks)


def simulate_amortization(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        start_capital: Money,
        years: float,
        amortization_rate: Percent,
        market: MarketAssumption,
        tax: TaxAssumption,
        paths: int,
        seed: int = 0,
) -> AmortizationPaths:
    withdrawals = max(math.floor(years + 0.5), 1)  # the horizon is rounded to whole withdrawals
    growth = _annual_growth(market, (withdrawals, paths), seed)
    factors = np.array([amortization_factor(amortization_rate / 100, withdrawals - year) for year in range(withdrawals)])

    capital = np.full(paths, float(start_capital))
    result = AmortizationPaths(factors * 100, np.empty((withdrawals, paths)), np.empty((withdrawals, paths)))
    gross = np.empty((withdrawals, paths))
    for year in range(withdrawals):
        result.capital[year] = capital
        gross[year] = capital * factors[year]
        capital = (capital - gross[year]) * growth[year]

    taxable = taxable_gains(tax.lots, start_capital, 1 - np.cumprod(1 - factors), gross)
    result.net[:] = gross - np.maximum(taxable - tax.allowance, 0) * tax.rate / 100
    return result


def shortfall_rate(net: np.ndarray, minimum_net: Money) -> Percent:
    return Percent(float((net < minimum_net).mean() * 100))


def worst_net_change(net: np.ndarray) -> np.ndarray:
    """Largest cut of the net withdrawal from one year to the next on each market path, in percent."""
    changes: np.ndarray = (net[1:] / net[:-1] - 1).min(axis=0, initial=0) * 100
    return changes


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
