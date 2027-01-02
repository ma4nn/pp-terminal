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
# pylint: disable=duplicate-code

import json
from datetime import datetime
from unittest.mock import Mock

import pandas as pd
import pytest
from typer import Context

from pp_terminal.commands.view_securities import print_securities
from pp_terminal.utils.config import empty_config
from pp_terminal.output.strategy import JsonOutputStrategy, RichOutputStrategy
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import AccountType, TransactionType


@pytest.fixture(name='securities_portfolio')
def provide_securities_portfolio() -> Portfolio:
    """Portfolio with multiple securities and transactions."""

    accounts = pd.DataFrame([
        ['Depot1', AccountType.SECURITIES.value, 'account1', False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'],
    index=['depot1'])
    accounts.index.name = 'accountId'

    securities = pd.DataFrame([
        ['MSCI World ETF', 'IE00B4L5Y983', 'EUR'],
        ['S&P 500 ETF', 'IE00B5BMR087', 'USD'],
        ['No Holdings Security', 'IE00000000000', 'EUR'],
    ], columns=['name', 'wkn', 'currency'], index=['sec1', 'sec2', 'sec3'])
    securities.index.name = 'securityId'

    transactions = pd.DataFrame([
        [datetime(2022, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, 5000.0, 50.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        [datetime(2023, 6, 10), 'depot1', 'sec1', TransactionType.BUY.value, 7000.0, 30.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        [datetime(2024, 1, 5), 'depot1', 'sec1', TransactionType.SELL.value, 2000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        [datetime(2023, 3, 20), 'depot1', 'sec2', TransactionType.BUY.value, 9000.0, 25.5, AccountType.SECURITIES.value, 'USD', 0.0, 0.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    transactions = transactions.set_index(['date', 'accountId', 'securityId'])

    prices = pd.DataFrame([
        [datetime(2024, 12, 31), 'sec1', 100.0],
        [datetime(2024, 12, 31), 'sec2', 200.0],
        [datetime(2024, 12, 31), 'sec3', 50.0],
    ], columns=['date', 'securityId', 'price'])
    prices = prices.set_index(['date', 'securityId'])

    portfolio = Portfolio(accounts, transactions, securities, prices)
    portfolio.base_currency = 'EUR'
    return portfolio


@pytest.fixture(name='retired_securities_portfolio')
def provide_retired_securities_portfolio() -> Portfolio:
    """Portfolio containing one active and one retired security."""

    accounts = pd.DataFrame([
        ['Depot1', AccountType.SECURITIES.value, 'account1', False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'],
    index=['depot1'])
    accounts.index.name = 'accountId'

    securities = pd.DataFrame([
        ['MSCI World ETF', 'IE00B4L5Y983', 'EUR', False],
        ['Legacy Fund', 'DE0000000001', 'EUR', True],
    ], columns=['name', 'wkn', 'currency', 'isRetired'], index=['sec1', 'sec4'])
    securities.index.name = 'securityId'

    transactions = pd.DataFrame([
        [datetime(2022, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, 5000.0, 50.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    transactions = transactions.set_index(['date', 'accountId', 'securityId'])

    prices = pd.DataFrame([
        [datetime(2024, 12, 31), 'sec1', 100.0],
        [datetime(2024, 12, 31), 'sec4', 10.0],
    ], columns=['date', 'securityId', 'price'])
    prices = prices.set_index(['date', 'securityId'])

    portfolio = Portfolio(accounts, transactions, securities, prices)
    portfolio.base_currency = 'EUR'
    return portfolio


@pytest.fixture(name='empty_securities_portfolio')
def provide_empty_securities_portfolio() -> Portfolio:
    """Portfolio with securities but no transactions."""

    accounts = pd.DataFrame([
        ['Depot1', AccountType.SECURITIES.value, 'account1', False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'],
    index=['depot1'])
    accounts.index.name = 'accountId'

    securities = pd.DataFrame([
        ['Test Security 1', 'WKN001', 'EUR'],
        ['Test Security 2', 'WKN002', 'USD'],
    ], columns=['name', 'wkn', 'currency'], index=['sec1', 'sec2'])
    securities.index.name = 'securityId'

    transactions = pd.DataFrame(
        columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees']
    ).set_index(['date', 'accountId', 'securityId'])

    prices = pd.DataFrame(
        columns=['date', 'securityId', 'price']
    ).set_index(['date', 'securityId'])

    portfolio = Portfolio(accounts, transactions, securities, prices)
    portfolio.base_currency = 'EUR'
    return portfolio


def test_list_securities_with_shares(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    """Test listing securities shows correct share amounts."""
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = securities_portfolio
    ctx.obj.output = RichOutputStrategy()
    ctx.obj.config = empty_config()

    print_securities(ctx)

    captured = capsys.readouterr()
    output = captured.out

    assert 'MSCI World ETF' in output
    assert 'S&P 500 ETF' in output
    assert 'No Holdings' in output  # May wrap across lines
    assert '70.0' in output  # sec1: 50 + 30 - 10 = 70 shares
    assert '25.5' in output  # sec2: 25.5 shares
    assert 'IE00B4L5Y983' in output
    assert 'IE00B5BMR087' in output


def test_list_securities_without_transactions(empty_securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    """Test listing securities with no transactions omits Shares column."""
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = empty_securities_portfolio
    ctx.obj.output = RichOutputStrategy()
    ctx.obj.config = empty_config()

    print_securities(ctx)

    captured = capsys.readouterr()
    output = captured.out

    assert 'Test Security 1' in output
    assert 'Test Security 2' in output
    assert 'shares' not in output  # Column is dropped when all values are 0


def test_list_securities_share_calculation(securities_portfolio: Portfolio) -> None:
    """Test that shares are correctly aggregated across accounts."""
    snapshot = PortfolioSnapshot(securities_portfolio, datetime(2024, 12, 31))
    shares = snapshot.shares

    assert shares is not None
    shares_by_security = shares.groupby('securityId').sum()

    assert shares_by_security.loc['sec1'] == pytest.approx(70.0)  # 50 + 30 - 10
    assert shares_by_security.loc['sec2'] == pytest.approx(25.5)
    assert 'sec3' not in shares_by_security.index  # No transactions


def test_list_securities_sorted_by_name(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    """Test that securities are sorted alphabetically by name."""
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = securities_portfolio
    ctx.obj.output = RichOutputStrategy()
    ctx.obj.config = empty_config()

    print_securities(ctx)

    captured = capsys.readouterr()
    output = captured.out

    msci_pos = output.find('MSCI World ETF')
    sp500_pos = output.find('S&P 500 ETF')
    no_holdings_pos = output.find('No Holdings')  # May be wrapped

    assert msci_pos < no_holdings_pos < sp500_pos


def _make_ctx(portfolio: Portfolio) -> Context:
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = portfolio
    ctx.obj.output = RichOutputStrategy()
    ctx.obj.config = empty_config()
    return ctx


def test_in_stock_excludes_securities_without_holdings(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    print_securities(_make_ctx(securities_portfolio), in_stock=True)

    output = capsys.readouterr().out

    assert 'MSCI World ETF' in output
    assert 'S&P 500 ETF' in output
    assert 'Holdings' not in output
    assert '2 entries' in output


def test_in_stock_includes_the_smallest_holdings(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    transactions = securities_portfolio.securities_account_transactions
    transactions['shares'] /= 1_000_000  # e.g. of a coin
    portfolio = Portfolio(securities_portfolio.securities_accounts, transactions, securities_portfolio.securities, securities_portfolio.prices)

    print_securities(_make_ctx(portfolio), in_stock=True)

    assert '2 entries' in capsys.readouterr().out


def test_retired_securities_are_excluded_by_default(retired_securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    print_securities(_make_ctx(retired_securities_portfolio))

    output = capsys.readouterr().out

    assert 'MSCI World ETF' in output
    assert 'Legacy' not in output
    assert '1 entries' in output


def test_retired_securities_listed_without_is_retired_column_when_inactive_included(retired_securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    print_securities(_make_ctx(retired_securities_portfolio), inactive=True)

    output = capsys.readouterr().out

    assert 'MSCI World ETF' in output
    assert 'Legacy' in output
    assert 'RETIRED' not in output


def test_is_retired_column_shown_when_requested(retired_securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    print_securities(_make_ctx(retired_securities_portfolio), inactive=True, fields='name,isRetired')

    output = capsys.readouterr().out

    assert 'RETIRED' in output
    assert 'True' in output
    assert 'False' in output


def test_is_retired_column_dropped_when_requested_with_different_casing(retired_securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    print_securities(_make_ctx(retired_securities_portfolio), inactive=True, fields='name,IsRetired')

    output = capsys.readouterr().out

    assert 'Legacy' in output
    assert 'RETIRED' not in output


def _print_prices(portfolio: Portfolio, output: RichOutputStrategy | JsonOutputStrategy, by: datetime, fields: str = 'Name,LatestPrice', in_stock: bool = False) -> None:
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = portfolio
    ctx.obj.output = output
    ctx.obj.config = empty_config()
    print_securities(ctx, by=by, fields=fields, in_stock=in_stock)


def test_cost_basis_of_the_shares_held_is_shown_for_each_security(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    _print_prices(securities_portfolio, JsonOutputStrategy(), datetime(2025, 1, 1), 'SecurityId,CostBasis')

    cost_basis = {record['securityId']: record['costBasis'] for record in json.loads(capsys.readouterr().out)}

    # sec1: the sell consumes 10 of the first 50 @ 100, the 30 @ 233.33 stay; sec3 has no holdings
    assert cost_basis == pytest.approx({'sec1': 11000.0, 'sec2': 9000.0, 'sec3': 0.0})


def test_values_in_several_currencies_are_not_added_up(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    _print_prices(securities_portfolio, RichOutputStrategy(), datetime(2025, 1, 1), 'Name,MarketValue')

    output = capsys.readouterr().out
    assert 'TOTAL' not in output
    assert 'have several currencies' in output


def test_values_in_one_currency_are_added_up(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    """The security in USD is not bought yet and left out."""
    _print_prices(securities_portfolio, RichOutputStrategy(), datetime(2023, 1, 1), 'Name,MarketValue', in_stock=True)

    assert 'TOTAL' in capsys.readouterr().out


def test_cost_basis_only_counts_transactions_up_to_the_date(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    _print_prices(securities_portfolio, JsonOutputStrategy(), datetime(2023, 12, 31), 'SecurityId,CostBasis')

    cost_basis = {record['securityId']: record['costBasis'] for record in json.loads(capsys.readouterr().out)}

    # the sell of 2024 is not made yet, sec2 bought in 2023 counts
    assert cost_basis == pytest.approx({'sec1': 12000.0, 'sec2': 9000.0, 'sec3': 0.0})


def test_cost_basis_excludes_purchases_after_the_date(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    _print_prices(securities_portfolio, JsonOutputStrategy(), datetime(2023, 1, 1), 'SecurityId,CostBasis')

    cost_basis = {record['securityId']: record['costBasis'] for record in json.loads(capsys.readouterr().out)}

    assert cost_basis == pytest.approx({'sec1': 5000.0, 'sec2': 0.0, 'sec3': 0.0})


@pytest.mark.parametrize('sold_shares, by, expected', [
    (10.0, datetime(2025, 1, 1), {'sec1': '2022-01-15', 'sec2': '2023-03-20', 'sec3': None}),
    (50.0, datetime(2025, 1, 1), {'sec1': '2023-06-10', 'sec2': '2023-03-20', 'sec3': None}),
    (80.0, datetime(2025, 1, 1), {'sec1': None, 'sec2': '2023-03-20', 'sec3': None}),
    (80.0, datetime(2021, 1, 1), {'sec1': None, 'sec2': None, 'sec3': None}),
])
def test_oldest_purchase_is_the_one_of_the_shares_still_held(
        securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str], sold_shares: float, by: datetime, expected: dict[str, str | None]) -> None:
    transactions = securities_portfolio.securities_account_transactions.copy()
    transactions.loc[transactions['type'] == TransactionType.SELL.value, 'shares'] = sold_shares
    transactions.index = transactions.index.set_levels(transactions.index.levels[0] + pd.Timedelta(hours=15), level='date')
    portfolio = Portfolio(securities_portfolio.securities_accounts, transactions, securities_portfolio.securities, securities_portfolio.prices)

    _print_prices(portfolio, JsonOutputStrategy(), by, 'SecurityId,OldestPurchaseDate')

    assert {record['securityId']: record['oldestPurchaseDate'] for record in json.loads(capsys.readouterr().out)} == expected


def test_latest_price_is_marked_with_its_freshness_instead_of_its_date(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    _print_prices(securities_portfolio, RichOutputStrategy(), datetime(2025, 1, 1))

    output = capsys.readouterr().out

    assert output.count('●') == 3
    assert 'PRICE DATE' not in output


def test_latest_price_date_is_shown_when_asked_for(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    _print_prices(securities_portfolio, RichOutputStrategy(), datetime(2025, 1, 1), 'Name,LatestPrice,LatestPriceDate')

    assert 'LATEST PRICE DATE' in capsys.readouterr().out


def test_json_contains_only_the_requested_fields(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    _print_prices(securities_portfolio, JsonOutputStrategy(), datetime(2025, 1, 1))

    records = json.loads(capsys.readouterr().out)

    assert list(records[0]) == ['currency', 'name', 'latestPrice']


def test_latest_price_date_is_in_json_when_asked_for(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    _print_prices(securities_portfolio, JsonOutputStrategy(), datetime(2025, 1, 1), 'Name,LatestPrice,LatestPriceDate')

    records = json.loads(capsys.readouterr().out)

    assert {record['latestPriceDate'] for record in records} == {'2024-12-31'}


def test_price_trend_over_the_past_year_is_shown_when_asked_for(securities_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    prices = pd.DataFrame([[datetime(2024, 1, 31), 'sec1', 50.0]], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    portfolio = Portfolio(securities=securities_portfolio.securities, prices=pd.concat([securities_portfolio.prices, prices]))

    _print_prices(portfolio, JsonOutputStrategy(), datetime(2025, 1, 1), 'Name,PriceTrend')

    trends = {record['name']: record['priceTrend'] for record in json.loads(capsys.readouterr().out)}

    assert trends['MSCI World ETF'] == [50.0] * 11 + [100.0]  # no price yet at the first sample
    assert trends['S&P 500 ETF'] is None  # a single price
