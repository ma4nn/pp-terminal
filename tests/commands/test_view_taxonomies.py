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
from unittest.mock import Mock

import pandas as pd
import pytest
from typer import Context

from pp_terminal.commands.simulate_pmt import PmtConfig
from pp_terminal.data.tax import category_exempt_rates
from pp_terminal.commands.view_taxonomies import foreign_currency_items, print_taxonomies, prepare_taxonomies_df
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import AccountType, TransactionType
from pp_terminal.output.strategy import RichOutputStrategy
from pp_terminal.utils.config import command_config, empty_config, load_config


def _categories(*rows: tuple[str, str, str | None, str, int]) -> pd.DataFrame:
    """Rows of category id, taxonomy name, parent id, name and weight, ranked in the order given."""
    return pd.DataFrame([[*row, rank] for rank, row in enumerate(rows)],
                        columns=['categoryId', 'taxonomyName', 'parent', 'name', 'weight', 'rank']).set_index('categoryId')


def _assignments(categories: pd.DataFrame, *rows: tuple[str, str, str]) -> pd.DataFrame:
    """Rows of item id, item type and category id, assigned in full."""
    df = pd.DataFrame(rows, columns=['itemId', 'itemType', 'categoryId'])
    return df.assign(taxonomyName=df['categoryId'].map(categories['taxonomyName']), categoryName=df['categoryId'].map(categories['name']), weight=10000)


@pytest.fixture(name='portfolio_with_taxonomies')
def provide_portfolio_with_taxonomies() -> Portfolio:
    categories = _categories(
        ('root', 'Asset Allocation', None, 'Asset Allocation', 10000),
        ('risky', 'Asset Allocation', 'root', 'Risky', 7000),
        ('equities', 'Asset Allocation', 'risky', 'Equities', 10000),
        ('safe', 'Asset Allocation', 'root', 'Safe', 3000),
        ('bonds', 'Asset Allocation', 'safe', 'Bonds', 5000),
        ('cash', 'Asset Allocation', 'safe', 'Cash', 5000),
    )
    assignments = _assignments(categories, ('sec-1', 'security', 'equities'), ('sec-2', 'security', 'bonds'), ('acc-1', 'account', 'cash'))

    return Portfolio(taxonomy_categories=categories, taxonomy_assignments=assignments)


def test_taxonomy_is_listed_as_tree_with_the_assignments_of_the_subcategories(portfolio_with_taxonomies: Portfolio) -> None:
    df = prepare_taxonomies_df(portfolio_with_taxonomies)

    assert list(df['category']) == ['Asset Allocation', 'Risky', 'Equities', 'Safe', 'Bonds', 'Cash']
    assert list(df['depth']) == [0, 1, 2, 1, 2, 2]
    safe = df.set_index('category').loc['Safe']
    assert (safe['securities'], safe['accounts']) == (1, 1)
    assert df.set_index('category').loc['Bonds', 'targetAllocation'] == pytest.approx(0.15)


def test_categories_are_identified_by_their_id_also_if_named_alike() -> None:
    categories = _categories(
        ('root', 'Regions', None, 'Regions', 10000),
        ('europe', 'Regions', 'root', 'Europe', 5000),
        ('europe-other', 'Regions', 'europe', 'Other', 10000),
        ('asia', 'Regions', 'root', 'Asia', 5000),
        ('asia-other', 'Regions', 'asia', 'Other', 10000),
    )
    portfolio = Portfolio(taxonomy_categories=categories, taxonomy_assignments=_assignments(categories, ('sec-1', 'security', 'europe-other')))

    df = prepare_taxonomies_df(portfolio)

    assert list(df.index) == ['root', 'europe', 'europe-other', 'asia', 'asia-other']


def test_empty_categories_are_left_out_unless_aimed_at() -> None:
    categories = _categories(
        ('root', 'Regions', None, 'Regions', 10000),
        ('europe', 'Regions', 'root', 'Europe', 10000),
        ('africa', 'Regions', 'root', 'Africa', 0),
        ('root-2', 'Targets', None, 'Targets', 10000),
        ('wanted', 'Targets', 'root-2', 'Wanted', 10000),
    )
    portfolio = Portfolio(taxonomy_categories=categories, taxonomy_assignments=_assignments(categories, ('sec-1', 'security', 'europe')))

    df = prepare_taxonomies_df(portfolio)

    assert list(df['category']) == ['Regions', 'Europe', 'Targets', 'Wanted']


def test_prepare_taxonomies_df_empty() -> None:
    assert prepare_taxonomies_df(Portfolio()).empty


def test_print_taxonomies_without_any_taxonomy(capsys: pytest.CaptureFixture[str]) -> None:
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = Portfolio()
    ctx.obj.output = RichOutputStrategy()
    ctx.obj.config = empty_config()

    print_taxonomies(ctx)

    assert 'No data' in capsys.readouterr().out


def _config_with_returns(taxonomy: str | None, returns: list[float | dict[str, float]]) -> object:
    config = empty_config()
    config.taxonomy = taxonomy
    command_config(config, PmtConfig).returns = returns
    return config


def test_prepare_taxonomies_df_adds_configured_returns(portfolio_with_taxonomies: Portfolio) -> None:
    df = prepare_taxonomies_df(portfolio_with_taxonomies, 'Asset Allocation', [{'Equities': 5.0, 'Bonds': 2.0}]).set_index('category')

    assert df.loc['Equities', 'expectedReturn'] == 5.0
    assert df.loc['Bonds', 'expectedReturn'] == 2.0
    assert pd.isna(df.loc['Cash', 'expectedReturn'])  # not configured -> blank


def test_prepare_taxonomies_df_returns_scoped_to_configured_taxonomy() -> None:
    categories = _categories(
        ('root-1', 'Asset Allocation', None, 'Asset Allocation', 10000),
        ('equities-1', 'Asset Allocation', 'root-1', 'Equities', 10000),
        ('root-2', 'Regions', None, 'Regions', 10000),
        ('equities-2', 'Regions', 'root-2', 'Equities', 10000),  # same category name in a different taxonomy
    )
    portfolio = Portfolio(taxonomy_categories=categories,
                          taxonomy_assignments=_assignments(categories, ('sec-1', 'security', 'equities-1'), ('sec-1', 'security', 'equities-2')))

    df = prepare_taxonomies_df(portfolio, 'Asset Allocation', [{'Equities': 5.0}])
    equities = df[df['category'] == 'Equities'].set_index('taxonomy')

    assert equities.loc['Asset Allocation', 'expectedReturn'] == 5.0
    assert pd.isna(equities.loc['Regions', 'expectedReturn'])  # other taxonomy is untouched


def test_prepare_taxonomies_df_default_return_fills_unlisted_categories_without_subcategories(portfolio_with_taxonomies: Portfolio) -> None:
    df = prepare_taxonomies_df(portfolio_with_taxonomies, 'Asset Allocation', [{'*': 3.0, 'Equities': 5.0}]).set_index('category')

    assert df.loc['Equities', 'expectedReturn'] == 5.0  # explicit override
    assert df.loc['Bonds', 'expectedReturn'] == 3.0  # falls back to the '*' default
    assert df.loc['Cash', 'expectedReturn'] == 3.0
    assert pd.isna(df.loc['Safe', 'expectedReturn'])  # its subcategories have their own
    assert '*' not in set(df.index)  # the reserved key is not shown as a category


def test_prepare_taxonomies_df_multiple_scenarios_one_column_each(portfolio_with_taxonomies: Portfolio) -> None:
    df = prepare_taxonomies_df(portfolio_with_taxonomies, 'Asset Allocation', [{'Equities': 5.0}, {'Equities': 6.0}]).set_index('category')

    assert 'expectedReturn' not in df.columns
    assert df.loc['Equities', 'expectedReturn1'] == 5.0
    assert df.loc['Equities', 'expectedReturn2'] == 6.0


def test_prepare_taxonomies_df_ignores_fixed_rate_scenarios(portfolio_with_taxonomies: Portfolio) -> None:
    df = prepare_taxonomies_df(portfolio_with_taxonomies, 'Asset Allocation', [])

    assert not any(column.startswith('expectedReturn') for column in df.columns)


def test_print_taxonomies(portfolio_with_taxonomies: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = portfolio_with_taxonomies
    ctx.obj.output = RichOutputStrategy()
    ctx.obj.config = empty_config()

    print_taxonomies(ctx)

    captured = capsys.readouterr()
    assert 'Asset Allocation' in captured.out
    assert '├─ Risky' in captured.out
    assert '│  └─ Equities' in captured.out
    assert '└─ Safe' in captured.out
    assert '   ├─ Bonds' in captured.out
    assert '   └─ Cash' in captured.out
    assert 'DEPTH' not in captured.out and 'TAXONOMY' not in captured.out
    assert 'RETURN' not in captured.out  # no returns configured -> no extra column
    assert 'HINT' not in captured.out  # ...and no configuration hint
    assert '1.00' not in captured.out  # counts render as integers, not decimals


def test_print_taxonomies_renders_configured_returns(portfolio_with_taxonomies: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = portfolio_with_taxonomies
    ctx.obj.output = RichOutputStrategy()
    ctx.obj.config = _config_with_returns('Asset Allocation', [4.0, {'Equities': 5.0, 'Bonds': 1.9}])

    print_taxonomies(ctx)

    captured = capsys.readouterr()
    assert 'Return' in captured.out
    assert '5.00%' in captured.out
    assert '1.90%' in captured.out
    assert 'HINT' in captured.out and 'pmt' in captured.out  # hint points at the pmt configuration origin


def _print_with_exemption_rates(portfolio: Portfolio, rates: dict[str, float]) -> None:
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = portfolio
    ctx.obj.output = RichOutputStrategy()
    ctx.obj.config = load_config({'tax': {'fund-taxonomy': 'Asset Allocation', 'exemption-rates': rates}})

    print_taxonomies(ctx)


def test_print_taxonomies_shows_the_exempt_rate_of_each_category_of_the_fund_taxonomy(portfolio_with_taxonomies: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    _print_with_exemption_rates(portfolio_with_taxonomies, {'Risky': 30.0, 'Safe': 15.0, 'Cash': 0.0})

    rows = {line.split('─ ')[1].split()[0]: line.split()[-1] for line in capsys.readouterr().out.splitlines() if '─ ' in line}
    assert rows['Risky'] == '30%'
    assert rows['Equities'] == '30%'  # of its parent
    assert rows['Bonds'] == '15%'
    assert rows['Cash'] == '0%'  # its own instead of the one of its parent


def test_categories_without_an_exempt_rate_of_their_own_or_a_parent_have_none(portfolio_with_taxonomies: Portfolio) -> None:
    rates = category_exempt_rates(portfolio_with_taxonomies, 'Asset Allocation', {'Risky': 30.0})

    df = prepare_taxonomies_df(portfolio_with_taxonomies, exempt_rates=rates).set_index('category')

    assert df['exemptRate'].dropna().to_dict() == {'Risky': 30.0, 'Equities': 30.0}


def test_print_taxonomies_warns_of_unknown_fund_categories_instead_of_failing(
        portfolio_with_taxonomies: Portfolio, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    _print_with_exemption_rates(portfolio_with_taxonomies, {'Funds': 30.0})

    out = capsys.readouterr().out
    assert 'has no category "Funds"' in caplog.text  # logged, so that it is told in every output format
    assert '├─ Risky' in out  # the names to configure are still listed
    assert 'EXEMPT RATE' not in out


@pytest.fixture(name='valued_portfolio')
def provide_valued_portfolio() -> Portfolio:
    accounts = pd.DataFrame([
        ['Depot', AccountType.SECURITIES.value, 'cash', False, 'EUR'],
        ['Cash', AccountType.DEPOSIT.value, None, False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'], index=pd.Index(['depot', 'cash'], name='accountId'))
    securities = pd.DataFrame([['World ETF', 'IE000000001', 'EUR'], ['US Stock', 'US000000001', 'USD']],
                              columns=['name', 'wkn', 'currency'], index=pd.Index(['sec-1', 'sec-2'], name='securityId'))
    transactions = pd.DataFrame([
        [datetime(2024, 1, 2), 'depot', 'sec-1', TransactionType.BUY.value, 600.0, 6.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        [datetime(2024, 1, 2), 'depot', 'sec-2', TransactionType.BUY.value, 200.0, 2.0, AccountType.SECURITIES.value, 'USD', 0.0, 0.0],
        [datetime(2024, 1, 1), 'cash', None, TransactionType.DEPOSIT.value, 200.0, 0.0, AccountType.DEPOSIT.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])
    prices = pd.DataFrame([[datetime(2024, 12, 31), 'sec-1', 100.0], [datetime(2024, 12, 31), 'sec-2', 100.0]],
                          columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    categories = _categories(
        ('root', 'Asset Allocation', None, 'Asset Allocation', 10000),
        ('equities', 'Asset Allocation', 'root', 'Equities', 7000),
        ('cash', 'Asset Allocation', 'root', 'Cash', 3000),
    )
    assignments = _assignments(categories, ('sec-1', 'security', 'equities'), ('sec-2', 'security', 'equities'), ('cash', 'account', 'cash'))

    portfolio = Portfolio(accounts, transactions, securities, prices, taxonomy_categories=categories, taxonomy_assignments=assignments)
    portfolio.base_currency = 'EUR'
    return portfolio


def test_allocation_of_each_category_is_compared_with_its_target(valued_portfolio: Portfolio) -> None:
    df = prepare_taxonomies_df(valued_portfolio, by=datetime(2025, 1, 1)).set_index('category')

    assert df.loc['Equities', 'marketValue'] == pytest.approx(800.0)
    assert df.loc['Equities', 'allocation'] == pytest.approx(0.8)
    assert df.loc['Cash', 'allocation'] == pytest.approx(0.2)
    assert df.loc['Equities', 'deviation'] == pytest.approx(0.1)
    assert df.loc['Asset Allocation', 'allocation'] == pytest.approx(1.0)


def test_print_taxonomies_shows_the_allocation_and_warns_of_unconverted_currencies(valued_portfolio: Portfolio, capsys: pytest.CaptureFixture[str]) -> None:
    ctx = Context(Mock())
    ctx.obj = Mock()
    ctx.obj.portfolio = valued_portfolio
    ctx.obj.output = RichOutputStrategy()
    ctx.obj.config = empty_config()

    print_taxonomies(ctx, by=datetime(2025, 1, 1))

    out = capsys.readouterr().out
    assert '80.00%' in out
    assert '+10.00%' in out
    assert 'without conversion: US Stock' in out


def test_values_in_other_currencies_are_converted_with_the_exchange_rates(valued_portfolio: Portfolio, dollar_exchange_rate: pd.DataFrame) -> None:
    valued_portfolio.exchange_rates = dollar_exchange_rate

    df = prepare_taxonomies_df(valued_portfolio, by=datetime(2025, 1, 1)).set_index('category')

    assert df.loc['Equities', 'marketValue'] == pytest.approx(600.0 + 200.0 / 1.25)
    assert not foreign_currency_items(PortfolioSnapshot(valued_portfolio, datetime(2025, 1, 1)))
