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

from datetime import datetime

import pandas as pd
from _pytest.fixtures import TopRequest
from pandas.testing import assert_frame_equal
from pandera.typing import DataFrame
import pytest

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import TransactionType, AccountType, Percent, Money, VapResultSchema, SecuritySchema
from pp_terminal.domain.vap import calculate_vap, calculate_vap_by_security, calculate_vap_of_account, get_base_rate_for_year, vap_period_snapshots
from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from tests.conftest import TAX_RATE


@pytest.fixture(name='sample_securities')
def provide_sample_securities() -> DataFrame[SecuritySchema]:
    securities = pd.DataFrame([['Some Share', 'A23432', 'EUR']], columns=['name', 'wkn', 'currency'], index=['1234567890'])
    securities.index.name = 'securityId'

    return SecuritySchema.validate(securities)


@pytest.fixture(name='sample_prices')
def provide_sample_prices() -> pd.DataFrame:
    return (pd.DataFrame([
        [datetime(2017, 12, 30), '1234567890', 200.0],
        [datetime(2018, 1, 10), '1234567890', 246.66],
    ], columns=['date', 'securityId', 'price'])
            .set_index(['date', 'securityId']))


def _exempt_rates(portfolio: Portfolio, exempt_rate: Percent) -> pd.Series:
    """Every security of the portfolio as a fund with the given exempt rate."""
    return pd.Series(exempt_rate, index=portfolio.securities.index)


def test_calculate_empty_if_no_security_prices(sample_accounts: pd.DataFrame, sample_transactions: pd.DataFrame, sample_securities: pd.DataFrame, sample_prices: pd.DataFrame) -> None:
    sample_prices = sample_prices.drop(sample_prices.index)
    sample_transactions = sample_transactions.drop(sample_transactions.index)

    portfolio = Portfolio(sample_accounts, sample_transactions, sample_securities, sample_prices)

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2022, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2022, 12, 31))

    result = calculate_vap(snapshot_begin, snapshot_end, 2.29, TAX_RATE)

    assert result.empty


def test_inyear_buy(sample_accounts: pd.DataFrame, sample_transactions: pd.DataFrame, sample_securities: pd.DataFrame, sample_prices: pd.DataFrame) -> None:
    portfolio = Portfolio(sample_accounts, sample_transactions, sample_securities, sample_prices)
    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2018, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2018, 12, 31))

    expected_df = DataFrame[VapResultSchema]([['A23432', 'Some Share', 'EUR', 1.76]], columns=['wkn', 'name', 'currency', 'Testdepot'], index=['1234567890'])
    expected_df.index.name = 'securityId'
    expected_df = VapResultSchema.validate(expected_df)

    result = calculate_vap(snapshot_begin, snapshot_end, 2.29, TAX_RATE)

    assert not result.empty
    assert_frame_equal(expected_df, result.round(2))

def _single_buy_portfolio(sample_accounts: pd.DataFrame, sample_securities: pd.DataFrame, buy_date: datetime, dividends: list[list[object]] | None = None) -> Portfolio:
    prices = pd.DataFrame([
        [datetime(2023, 12, 5), '1234567890', 50.0],
        [datetime(2024, 12, 31), '1234567890', 62.5],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    transactions = pd.DataFrame([
        [buy_date, TransactionType.BUY.value, 100_000.0, 2000.0, '1234567890', '1', AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        *(dividends or []),
    ], columns=['date', 'type', 'amount', 'shares', 'securityId', 'accountId', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])

    return Portfolio(sample_accounts, transactions, sample_securities, prices)


def _vap_2024(portfolio: Portfolio) -> DataFrame[VapResultSchema]:
    return calculate_vap(
        PortfolioSnapshot(portfolio, datetime(2024, 1, 2)),
        PortfolioSnapshot(portfolio, datetime(2024, 12, 31)),
        base_rate_percent=2.29,
        tax_rate_percent=TAX_RATE,
        exempt_rates=_exempt_rates(portfolio, 30.0))


def test_buy_on_january_first_is_not_double_counted(sample_accounts: pd.DataFrame, sample_securities: pd.DataFrame) -> None:
    result_held_from_prior_year = _vap_2024(_single_buy_portfolio(sample_accounts, sample_securities, datetime(2023, 12, 6)))
    result_bought_january_first = _vap_2024(_single_buy_portfolio(sample_accounts, sample_securities, datetime(2024, 1, 1)))

    assert result_held_from_prior_year.loc['1234567890', 'Testdepot'] == pytest.approx(295.95, abs=0.01)
    assert_frame_equal(result_held_from_prior_year, result_bought_january_first)


def test_december_buy_counts_one_twelfth(sample_accounts: pd.DataFrame, sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_single_buy_portfolio(sample_accounts, sample_securities, datetime(2024, 12, 6)))

    assert result.loc['1234567890', 'Testdepot'] == pytest.approx(295.95 / 12, abs=0.01)


@pytest.mark.parametrize('first_price_date, warned', [(datetime(2024, 1, 2), False), (datetime(2024, 6, 3), True)])
def test_fund_without_price_at_the_beginning_of_the_year_is_based_on_its_first_price_with_a_warning(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        sample_accounts: pd.DataFrame, sample_transactions: pd.DataFrame, sample_securities: pd.DataFrame, caplog: pytest.LogCaptureFixture, first_price_date: datetime, warned: bool
) -> None:
    prices = pd.DataFrame([
        [first_price_date, '1234567890', 200.0],
        [datetime(2024, 12, 30), '1234567890', 250.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    portfolio = Portfolio(sample_accounts, sample_transactions, sample_securities, prices)

    result = calculate_vap(*vap_period_snapshots(portfolio, 2024), base_rate_percent=2.29, tax_rate_percent=100)

    assert result.loc['1234567890', 'Testdepot'] == pytest.approx(5 * 200 * 0.7 * 0.0229)
    assert ('No price of Some Share at the beginning of 2024' in caplog.text) is warned


# @see https://github.com/MStrecke/vorabpauschale/blob/master/test.ini
# @see https://www.justetf.com/de/news/etf/etf-und-steuern-das-neue-investmentsteuergesetz-ab-2018.html
samples = [
    (0.0, 0, 10_000, 10_300, 0, TAX_RATE),  # zero base rate
    (0.0, 0, 10_000, 10_300, -1.29, TAX_RATE),  # negative base rate
    (295.95, 0, 100_000, 125_000, 2.29, TAX_RATE),
    (0.0, 300, 10_000, 9750, 2.53, TAX_RATE),  # justetf Steuer-Beispiel 1.1: Ausschüttender ETF mit kleinem Gewinn
    (0.0, 0, 10_000, 9750, 2.53, TAX_RATE),  # justetf Steuer-Beispiel 1.1 mit Verlust ohne Ausschüttung
    (9.23, 0, 10_000, 10_050, 2.53, TAX_RATE),  # justetf Steuer-Beispiel 1.2: Thesaurierender ETF mit kleinem Gewinn
    (0.0, 300, 10_000, 10_700, 2.53, TAX_RATE),  # justetf Steuer-Beispiel 2.1: Ausschüttender ETF mit hohem Gewinn
    (32.70, 0, 10_000, 11_000, 2.53, TAX_RATE),  # justetf Steuer-Beispiel 2.2: Thesaurierender ETF mit hohem Gewinn
    (14.22, 0, 10_000, 10_700, 1.1, TAX_RATE),
    (1.18, 0.1, 100, 102, 2.55, 100),  # https://www.consorsbank.de/web/Wissen/FAQ/steuer/Berechnung-Vorabpauschale
    (234.66, 500, 100_000, 110_000, 2.53, TAX_RATE),  # https://www.smart-rechner.de/vorabpauschale/beispiel.php
    (18.46, 0, 10_000, 10_100, 2.53, TAX_RATE),  # https://www.umweltbank.de/magazin/finanzwissen/investieren/vorabpauschale/
]


@pytest.mark.parametrize("expected_tax_value, payout, value_begin, value_end, base_rate_percent, tax_rate_percent", samples)
def test_single_security_buy_only(   # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        sample_accounts: pd.DataFrame,
        sample_securities: pd.DataFrame,
        expected_tax_value: Money,
        payout: Money,
        value_begin: Money,
        value_end: Money,
        base_rate_percent: Percent,
        tax_rate_percent: Percent
) -> None:
    share_price_begin = 50
    shares = value_begin/share_price_begin

    prices = pd.DataFrame([
        [datetime(2023, 12, 1), '1234567890', 46.54],
        [datetime(2023, 12, 5), '1234567890', share_price_begin],
        [datetime(2024, 2, 1), '1234567890', 52.01],
        [datetime(2024, 6, 1), '1234567890', 60.4222],
        [datetime(2024, 12, 31), '1234567890', value_end / shares],
        [datetime(2023, 12, 1), '1234567890', 46.54],
        [datetime(2025, 1, 2), '1234567890', 45.302],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    transactions = pd.DataFrame([
        [datetime(2023, 12, 6), TransactionType.BUY.value, float(value_begin), shares, '1234567890', '1', AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        [datetime(2024, 6, 4), TransactionType.DIVIDENDS.value, float(payout), shares, '1234567890', '2', AccountType.DEPOSIT.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'type', 'amount', 'shares', 'securityId', 'accountId', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])

    portfolio = Portfolio(sample_accounts, transactions, sample_securities, prices)

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2024, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2024, 12, 31))

    expected_df = DataFrame[VapResultSchema]([['A23432', 'Some Share', 'EUR', expected_tax_value]], columns=['wkn', 'name', 'currency', 'Testdepot'], index=['1234567890'])
    expected_df.index.name = 'securityId'
    expected_df = VapResultSchema.validate(expected_df)

    result = calculate_vap(
        snapshot_begin,
        snapshot_end,
        base_rate_percent=base_rate_percent,
        tax_rate_percent=tax_rate_percent,
        exempt_rates=_exempt_rates(snapshot_end.portfolio, 30.0))

    if expected_tax_value == 0:
        assert result.empty
    else:
        assert not result.empty
        assert_frame_equal(expected_df, round(result, 2))


def _kommer_exempt_rates(portfolio: Portfolio) -> pd.Series:
    """The funds of the demo portfolio by its "Teilfreistellung" attribute, where 100% marks the stocks."""
    rates = (portfolio.securities['2baac2d0-459b-4b41-a0ef-d7dad0866892'].astype(float) * 100).round(6).fillna(30.0)
    return rates[rates < 100]


def test_kommer_2023(request: TopRequest) -> None:
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml')
    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2023, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2023, 12, 31))

    expected_df = DataFrame[VapResultSchema]([
        ['A0RL83', 'iShares Core Euro Government Bond UCITS ETF (Dist)', 'EUR', 4.35121],
        ['A0J201', 'iShares MSCI North America UCITS ETF', 'EUR', 3.09854]
    ], columns=['wkn', 'name', 'currency', 'Depot'], index=[
        '99b9419f-8c70-422e-8e8e-05eadb4507ec',
        'daab10fd-c3fb-4430-a368-0ce0cdf551c8'
    ])
    expected_df.index.name = 'securityId'
    expected_df = VapResultSchema.validate(expected_df)

    result = calculate_vap(snapshot_begin, snapshot_end, get_base_rate_for_year(2023), TAX_RATE, _kommer_exempt_rates(portfolio))

    assert not result.empty
    assert_frame_equal(expected_df, result.round(5))


def test_kommer_2024(request: TopRequest) -> None:
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml')
    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2024, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2024, 12, 31))

    expected_df = DataFrame[VapResultSchema]([
        ['ETF013', 'Lyxor MSCI Pacific UCITS ETF', 'EUR', 1.72837],
        ['A0RL83', 'iShares Core Euro Government Bond UCITS ETF (Dist)', 'EUR', 0.99539],  # capped at price increase plus distributions
        ['A0MZWQ', 'iShares Core MSCI Europe UCITS ETF EUR (Dist)', 'EUR', 4.36265],
        ['A2DK6R', 'iShares Diversified Commodity Swap UCITS ETF', 'EUR', 5.83454],
        ['A0HGWC', 'iShares MSCI EM UCITS ETF (Dist)', 'EUR', 6.77787],
        ['A0J201', 'iShares MSCI North America UCITS ETF', 'EUR', 9.26723]
    ], columns=['wkn', 'name', 'currency', 'Depot'], index=[
        'ff0a2b77-9749-45b0-8333-cb1d9787812c',
        '99b9419f-8c70-422e-8e8e-05eadb4507ec',
        'c770a389-0a84-442c-ad85-2a58c3066924',
        '97000a3b-0a3d-4779-ad6c-1234bfea5e72',
        '47094920-535c-4508-9a92-80c01933f567',
        'daab10fd-c3fb-4430-a368-0ce0cdf551c8'
    ])
    expected_df.index.name = 'securityId'
    expected_df = VapResultSchema.validate(expected_df)

    result = calculate_vap(snapshot_begin, snapshot_end, get_base_rate_for_year(2024), TAX_RATE, _kommer_exempt_rates(portfolio))

    assert_frame_equal(expected_df, result.round(5))


def test_empty_file(request: TopRequest) -> None:
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'empty.ids.xml')

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2021, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2021, 12, 31))

    result = calculate_vap(snapshot_begin, snapshot_end, 2.0, TAX_RATE)

    assert result.empty


def test_zero_tax_rate(request: TopRequest) -> None:
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml')

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2021, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2021, 12, 31))

    result = calculate_vap(snapshot_begin, snapshot_end, base_rate_percent=2.0, tax_rate_percent=0)

    assert result.empty


def test_full_exempt_rate(request: TopRequest) -> None:
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml')

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2021, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2021, 12, 31))

    result = calculate_vap(snapshot_begin, snapshot_end, base_rate_percent=2.0, tax_rate_percent=TAX_RATE, exempt_rates=_exempt_rates(portfolio, 100.0))

    assert result.empty


def _distribution_portfolio(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        sample_securities: pd.DataFrame, end_price: float, depot_shares: dict[str, float], payouts: list[tuple[datetime, str, str, float]],
        buy_dates: dict[str, datetime] | None = None, reference_accounts: dict[str, str] | None = None
) -> Portfolio:
    accounts = pd.DataFrame([
        ['Depot A', AccountType.SECURITIES.value, 'EUR'],
        ['Depot B', AccountType.SECURITIES.value, 'EUR'],
        ['Konto K', AccountType.DEPOSIT.value, 'EUR'],
        ['Konto L', AccountType.DEPOSIT.value, 'EUR'],
    ], columns=['name', 'type', 'currency'], index=['A', 'B', 'K', 'L'])
    accounts.index.name = 'accountId'
    if reference_accounts is not None:
        accounts['referenceAccount'] = accounts.index.map(reference_accounts)
    prices = pd.DataFrame([
        [datetime(2023, 12, 5), '1234567890', 50.0],
        [datetime(2024, 12, 31), '1234567890', end_price],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    # Portfolio Performance books a 0.25 per share gross distribution on the deposit account with the entitled shares:
    # the amount is the net value next to the taxes and fees, a foreign currency payout also carries its gross value (here at 0.8 EUR)
    transactions = pd.DataFrame([
        [(buy_dates or {}).get(depot, datetime(2023, 12, 6)), TransactionType.BUY.value, shares * 50.0, shares, '1234567890', depot, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None, None]
        for depot, shares in depot_shares.items()
    ] + [
        [date, TransactionType.DIVIDENDS.value, shares * (0.125 if currency != 'EUR' else 0.175), shares, '1234567890', deposit, AccountType.DEPOSIT.value, 'EUR',
         shares * 0.0625, shares * 0.0125, shares * 0.25 if currency != 'EUR' else None, currency if currency != 'EUR' else None]
        for date, deposit, currency, shares in payouts
    ], columns=['date', 'type', 'amount', 'shares', 'securityId', 'accountId', 'accountType', 'currency', 'taxes', 'fees', 'forexGrossValue', 'forexCurrency']
    ).set_index(['date', 'accountId', 'securityId'])

    return Portfolio(accounts, transactions, sample_securities, prices)


def test_gross_distribution_on_deposit_account_reduces_vap(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 2000.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 2000.0)]))

    # (2000 * 50 * 0.7 * 2.29% - 500 gross) * 70% * 26.375%
    assert result.loc['1234567890', 'Depot A'] == pytest.approx(203.64, abs=0.01)


def test_foreign_currency_distribution_is_not_grossed_up_twice(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities.assign(currency='USD'), 62.5, {'A': 2000.0}, [(datetime(2024, 6, 4), 'K', 'USD', 2000.0)]))

    assert result.loc['1234567890', 'Depot A'] == pytest.approx(203.64, abs=0.01)


def test_distribution_without_exchange_rate_is_ignored(sample_securities: pd.DataFrame, caplog: pytest.LogCaptureFixture) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities.assign(currency='USD'), 62.5, {'A': 2000.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 2000.0)]))

    assert result.loc['1234567890', 'Depot A'] == pytest.approx(295.95, abs=0.01)
    assert 'without an exchange rate for the Vorabpauschale 2024 of Some Share' in caplog.text


def test_distribution_is_split_across_depots_by_share_count(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 1500.0, 'B': 500.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 2000.0)]))

    # 0.25 distribution per share: (0.8015 - 0.25) * 70% * 26.375% per share
    assert result.loc['1234567890', 'Depot A'] == pytest.approx(152.73, abs=0.01)
    assert result.loc['1234567890', 'Depot B'] == pytest.approx(50.91, abs=0.01)


def test_same_payout_booked_per_depot_is_deducted_once(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 1500.0, 'B': 500.0}, [
        (datetime(2024, 6, 4), 'K', 'EUR', 1500.0),
        (datetime(2024, 6, 4, 10), 'K', 'EUR', 500.0),
        (datetime(2024, 6, 4), 'L', 'EUR', 500.0),
    ]))

    assert result.loc['1234567890', 'Depot A'] == pytest.approx(152.73, abs=0.01)
    assert result.loc['1234567890', 'Depot B'] == pytest.approx(50.91, abs=0.01)


def test_base_yield_cap_includes_distributions(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 50.7, {'A': 2000.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 2000.0)]))

    # §18 (1) InvStG: min(0.8015, 0.70 increase + 0.25 distribution) - 0.25 = 0.5515 per share, not min(0.8015, 0.70) - 0.25
    assert result.loc['1234567890', 'Depot A'] == pytest.approx(2000 * 0.5515 * 0.7 * TAX_RATE / 100, abs=0.01)


def test_inyear_buy_prorates_vap_after_deducting_distributions(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 2000.0}, [(datetime(2024, 9, 4), 'K', 'EUR', 2000.0)], {'A': datetime(2024, 7, 10)}))

    # §18 (2) InvStG: 6 of 12 months held
    assert result.loc['1234567890', 'Depot A'] == pytest.approx(203.64 * 6 / 12, abs=0.01)


def test_distribution_before_purchase_is_deducted_for_later_buyer(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 1500.0, 'B': 500.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 1500.0)], {'B': datetime(2024, 9, 10)}))

    # §18 (1) InvStG deducts the distributions of the fund within the year, not only those the holder received
    assert result.loc['1234567890', 'Depot A'] == pytest.approx(152.73, abs=0.01)
    assert result.loc['1234567890', 'Depot B'] == pytest.approx(50.91 * 4 / 12, abs=0.01)


@pytest.mark.parametrize('depot_shares, payouts, buy_dates, is_warned', [
    ({'A': 2000.0}, [(datetime(2024, 9, 4), 'K', 'EUR', 2000.0)], {'A': datetime(2024, 7, 10)}, True),
    ({'A': 2000.0}, [(datetime(2025, 3, 4), 'K', 'EUR', 2000.0)], {'A': datetime(2024, 7, 10)}, True),  # first payout booked later
    ({'A': 2000.0}, [], {'A': datetime(2024, 7, 10)}, False),  # no distribution known, e.g. an accumulating fund
    ({'A': 1500.0, 'B': 500.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 1500.0)], {'B': datetime(2024, 9, 10)}, False),  # held all year in depot A
])
def test_distributions_before_first_purchase_in_the_year_are_warned_about(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        sample_securities: pd.DataFrame, depot_shares: dict[str, float], payouts: list[tuple[datetime, str, str, float]], buy_dates: dict[str, datetime], is_warned: bool,
        caplog: pytest.LogCaptureFixture
) -> None:
    _vap_2024(_distribution_portfolio(sample_securities, 62.5, depot_shares, payouts, buy_dates))

    assert ('Distributions of Some Share before the first purchase in 2024, if any, are not booked' in caplog.text) == is_warned


def test_distribution_without_share_count_is_ignored(sample_accounts: pd.DataFrame, sample_securities: pd.DataFrame, caplog: pytest.LogCaptureFixture) -> None:
    result = _vap_2024(_single_buy_portfolio(sample_accounts, sample_securities, datetime(2023, 12, 6), [
        [datetime(2024, 6, 4), TransactionType.DIVIDENDS.value, 375.0, 0.0, '1234567890', '2', AccountType.DEPOSIT.value, 'EUR', 125.0, 0.0],
    ]))

    assert result.loc['1234567890', 'Testdepot'] == pytest.approx(295.95, abs=0.01)
    assert 'without a share count for the Vorabpauschale 2024 of Some Share' in caplog.text


def test_distribution_fees_are_part_of_the_gross_distribution(sample_accounts: pd.DataFrame, sample_securities: pd.DataFrame) -> None:
    # 500 gross = 365 credited + 125 taxes + 10 fees
    result = _vap_2024(_single_buy_portfolio(sample_accounts, sample_securities, datetime(2023, 12, 6), [
        [datetime(2024, 6, 4), TransactionType.DIVIDENDS.value, 365.0, 2000.0, '1234567890', '2', AccountType.DEPOSIT.value, 'EUR', 125.0, 10.0],
    ]))

    assert result.loc['1234567890', 'Testdepot'] == pytest.approx(203.64, abs=0.01)


def test_same_payout_booked_on_different_days_is_deducted_twice_with_a_warning(sample_securities: pd.DataFrame, caplog: pytest.LogCaptureFixture) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 1500.0, 'B': 500.0}, [
        (datetime(2024, 6, 4), 'K', 'EUR', 1500.0),
        (datetime(2024, 6, 5), 'K', 'EUR', 500.0),
    ]))

    # (0.8015 - 2 * 0.25) * 70% * 26.375% per share
    assert result.loc['1234567890', 'Depot A'] == pytest.approx(1500 * 0.3015 * 0.7 * TAX_RATE / 100, abs=0.01)
    assert result.loc['1234567890', 'Depot B'] == pytest.approx(500 * 0.3015 * 0.7 * TAX_RATE / 100, abs=0.01)
    assert 'Distributions of Some Share within 3 days count as separate payouts for the Vorabpauschale 2024' in caplog.text


@pytest.mark.parametrize('days_apart, is_warned', [(3, True), (4, False)])
def test_payouts_on_different_days_are_only_warned_about_within_3_days(
        sample_securities: pd.DataFrame, caplog: pytest.LogCaptureFixture, days_apart: int, is_warned: bool
) -> None:
    _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 2000.0}, [
        (datetime(2024, 6, 4, 10), 'K', 'EUR', 2000.0),
        (datetime(2024, 6, 4 + days_apart), 'K', 'EUR', 2000.0),
    ]))

    assert ('count as separate payouts' in caplog.text) == is_warned


def test_payouts_spread_over_deposit_accounts_are_all_deducted(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 2000.0}, [
        (datetime(2024, 3, 4), 'K', 'EUR', 2000.0),
        (datetime(2024, 6, 4), 'K', 'EUR', 2000.0),
        (datetime(2024, 9, 4), 'L', 'EUR', 2000.0),
    ]))

    # (0.8015 - 3 * 0.25) * 70% * 26.375% per share
    assert result.loc['1234567890', 'Depot A'] == pytest.approx(2000 * 0.0515 * 0.7 * TAX_RATE / 100, abs=0.01)


def test_special_distribution_shortly_after_a_regular_one_is_deducted_too(sample_accounts: pd.DataFrame, sample_securities: pd.DataFrame) -> None:
    # 0.25 and 0.10 gross per share
    result = _vap_2024(_single_buy_portfolio(sample_accounts, sample_securities, datetime(2023, 12, 6), [
        [datetime(2024, 6, 4), TransactionType.DIVIDENDS.value, 375.0, 2000.0, '1234567890', '2', AccountType.DEPOSIT.value, 'EUR', 125.0, 0.0],
        [datetime(2024, 6, 6), TransactionType.DIVIDENDS.value, 150.0, 2000.0, '1234567890', '2', AccountType.DEPOSIT.value, 'EUR', 50.0, 0.0],
    ]))

    assert result.loc['1234567890', 'Testdepot'] == pytest.approx(2000 * 0.4515 * 0.7 * TAX_RATE / 100, abs=0.01)


def test_distribution_on_december_31_with_time_of_day_is_deducted(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 2000.0}, [(datetime(2024, 12, 31, 10), 'K', 'EUR', 2000.0)]))

    assert result.loc['1234567890', 'Depot A'] == pytest.approx(203.64, abs=0.01)


def test_distribution_for_a_single_share_has_a_share_count_and_is_deducted(sample_securities: pd.DataFrame) -> None:
    result = _vap_2024(_distribution_portfolio(sample_securities, 62.5, {'A': 1.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 1.0)]))

    assert result.loc['1234567890', 'Depot A'] == pytest.approx(0.1018, abs=0.0001)


@pytest.mark.parametrize('year, first_trading_day', [(2024, datetime(2024, 1, 2)), (2027, datetime(2027, 1, 4))])
def test_vap_period_begins_with_the_first_trading_day_of_the_year(sample_securities: pd.DataFrame, year: int, first_trading_day: datetime) -> None:
    snapshot_begin, snapshot_end = vap_period_snapshots(_distribution_portfolio(sample_securities, 62.5, {'A': 1.0}, []), year)

    assert snapshot_begin.date == first_trading_day
    assert snapshot_end.date == datetime(year, 12, 31)


def test_vap_by_security_sums_up_the_securities_accounts(sample_securities: pd.DataFrame) -> None:
    portfolio = _distribution_portfolio(sample_securities, 62.5, {'A': 1500.0, 'B': 500.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 2000.0)])

    assert calculate_vap_by_security(portfolio, 2024, TAX_RATE, _exempt_rates(portfolio, 30.0)).to_dict() == {'1234567890': pytest.approx(152.73 + 50.91, abs=0.01)}


@pytest.mark.parametrize('reference_accounts, expected', [
    ({'A': 'K', 'B': 'K'}, {'K': 152.73 + 50.91, 'L': 0.0}),
    ({'A': 'K', 'B': 'L'}, {'K': 152.73, 'L': 50.91}),
    ({'A': 'K'}, {'K': 152.73, 'L': 0.0}),
    (None, {'K': 0.0, 'L': 0.0}),
])
def test_vap_of_account_is_charged_to_the_reference_account(sample_securities: pd.DataFrame, reference_accounts: dict[str, str] | None, expected: dict[str, float]) -> None:
    portfolio = _distribution_portfolio(sample_securities, 62.5, {'A': 1500.0, 'B': 500.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 2000.0)], reference_accounts=reference_accounts)

    assert {account: calculate_vap_of_account(portfolio, account, 2024, TAX_RATE, _exempt_rates(portfolio, 30.0)) for account in ('K', 'L')} == pytest.approx(expected, abs=0.01)


def _foreign_fund_portfolio(sample_securities: pd.DataFrame, fund_currency: str, account_currency: str) -> Portfolio:
    portfolio = _distribution_portfolio(sample_securities.assign(currency=fund_currency), 62.5, {'A': 1500.0}, [(datetime(2024, 6, 4), 'K', 'EUR', 1500.0)], reference_accounts={'A': 'K'})
    accounts = pd.concat([portfolio.securities_accounts, portfolio.deposit_accounts.assign(currency=account_currency)])
    transactions = pd.concat([portfolio.securities_account_transactions, portfolio.deposit_account_transactions])
    return Portfolio(accounts, transactions, portfolio.securities, portfolio.prices)


@pytest.mark.parametrize('fund_currency, account_currency, factor', [('GBP', 'EUR', 1 / 0.8), ('EUR', 'GBP', 0.8), ('GBP', 'GBP', 1.0)])
def test_vap_of_account_is_converted_with_the_rate_when_it_is_charged(sample_securities: pd.DataFrame, fund_currency: str, account_currency: str, factor: float) -> None:
    portfolio = _foreign_fund_portfolio(sample_securities, fund_currency, account_currency)
    vap = calculate_vap_by_security(portfolio, 2024, TAX_RATE, _exempt_rates(portfolio, 30.0)).sum()
    portfolio.exchange_rates = pd.DataFrame([
        [datetime(2024, 12, 31), 'GBP', 1.0], [datetime(2025, 1, 2), 'GBP', 0.8], [datetime(2025, 1, 3), 'GBP', 0.5],
    ], columns=['date', 'currency', 'rate']).set_index(['date', 'currency'])

    assert vap > 0
    assert calculate_vap_of_account(portfolio, 'K', 2024, TAX_RATE, _exempt_rates(portfolio, 30.0)) == pytest.approx(vap * factor)


def test_vap_of_account_warns_without_an_exchange_rate(sample_securities: pd.DataFrame, caplog: pytest.LogCaptureFixture) -> None:
    portfolio = _foreign_fund_portfolio(sample_securities, 'GBP', 'EUR')
    vap = calculate_vap_by_security(portfolio, 2024, TAX_RATE, _exempt_rates(portfolio, 30.0)).sum()

    assert vap > 0
    assert calculate_vap_of_account(portfolio, 'K', 2024, TAX_RATE, _exempt_rates(portfolio, 30.0)) == pytest.approx(vap)
    assert 'No exchange rate to EUR for Some Share' in caplog.text


def test_exchange_rates_are_not_loaded_for_a_vap_in_the_currency_of_the_account(sample_securities: pd.DataFrame) -> None:
    portfolio = _foreign_fund_portfolio(sample_securities, 'EUR', 'EUR')
    portfolio.defer_exchange_rates(lambda: pytest.fail('exchange rates loaded'))

    assert calculate_vap_of_account(portfolio, 'K', 2024, TAX_RATE, _exempt_rates(portfolio, 30.0)) > 0


def test_there_is_no_vap_without_holdings(sample_securities: pd.DataFrame) -> None:
    portfolio = _distribution_portfolio(sample_securities, 62.5, {}, [], reference_accounts={'A': 'K'})

    assert calculate_vap_by_security(portfolio, 2024, TAX_RATE, _exempt_rates(portfolio, 30.0)).empty
    assert calculate_vap_of_account(portfolio, 'K', 2024, TAX_RATE, _exempt_rates(portfolio, 30.0)) == 0.0
