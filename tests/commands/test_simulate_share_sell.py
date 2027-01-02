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

import json
import logging
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import pandas as pd
import pytest
from _pytest.fixtures import TopRequest
from typer.testing import CliRunner, Result

from pp_terminal.utils.config import empty_config, load_config
from pp_terminal.commands.simulate_share_sell import (
    prepare_share_sell_df, _resolve_categories, summarize_sell_plan, unoffset_losses, select_fields
)
from pp_terminal.main import app
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import ExchangeRateSchema
from pp_terminal.exceptions import InputError


@pytest.fixture(name='warning_log')
def provide_warning_log(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    """Capture warnings straight from the command logger, independent of propagation/global logging config."""
    logger = logging.getLogger('pp_terminal.commands.simulate_share_sell')
    previous_level = logger.level
    logger.setLevel(logging.WARNING)
    logger.addHandler(caplog.handler)
    try:
        yield caplog
    finally:
        logger.removeHandler(caplog.handler)
        logger.setLevel(previous_level)


def _portfolio(assignment_rows: list[list[Any]]) -> Portfolio:
    securities = pd.DataFrame(
        [['ETF A', 'W1', 'EUR'], ['ETF B', 'W2', 'EUR'], ['ETF C', 'W3', 'EUR'], ['ETF D', 'W4', 'EUR']],
        columns=['name', 'wkn', 'currency'],
        index=['sec-1', 'sec-2', 'sec-3', 'sec-4'],
    )
    securities.index.name = 'securityId'
    taxonomy_assignments = pd.DataFrame(
        assignment_rows, columns=['taxonomyName', 'itemId', 'itemType', 'categoryName', 'weight']
    )
    return Portfolio(securities=securities, taxonomy_assignments=taxonomy_assignments)


def _holdings(security_ids: list[str]) -> pd.Series:
    index = pd.MultiIndex.from_tuples(
        [('acc-1', sid, 'EUR') for sid in security_ids], names=['accountId', 'securityId', 'currency']
    )
    return pd.Series([10.0] * len(security_ids), index=index, name='shares')


def test_preserve_allocation_requires_target_net() -> None:
    """The shared entry point (used by CLI and MCP) rejects a taxonomy without a target net."""
    with pytest.raises(InputError, match="requires a target net"):
        prepare_share_sell_df(Portfolio(), empty_config(), datetime(2025, 1, 1), 26.375, taxonomy="Anything")


def test_min_amount_requires_preserve_allocation() -> None:
    """A minimum trade size only makes sense together with allocation preservation."""
    with pytest.raises(InputError, match="requires preserve-allocation"):
        prepare_share_sell_df(Portfolio(), empty_config(), datetime(2025, 1, 1), 26.375, target_net=1000.0, min_amount=50.0)


def test_warns_about_held_but_unclassified_securities(warning_log: pytest.LogCaptureFixture) -> None:
    portfolio = _portfolio([
        ['AA', 'sec-1', 'security', 'Equity', 10000],
        ['AA', 'sec-2', 'security', 'Equity', 10000],
    ])
    holdings = _holdings(['sec-1', 'sec-2', 'sec-3'])  # sec-3 is held but not in the taxonomy

    mapping = _resolve_categories(portfolio, 'AA', holdings)

    assert mapping == {'sec-1': 'Equity', 'sec-2': 'Equity'}
    assert 'not classified' in warning_log.text
    assert 'ETF C' in warning_log.text            # the unmapped holding is named
    assert 'ETF A' not in warning_log.text        # mapped holdings are not warned about
    assert 'ETF B' not in warning_log.text


def _sell_lots(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """Minimal per-lot sell result as produced by prepare_share_sell_df (one row per FIFO lot)."""
    return pd.DataFrame([{'accountId': row['account'], 'securityId': row['securityName'], **row} for row in rows])


def test_summarize_sell_plan_aggregates_lots_per_security() -> None:
    lots = _sell_lots([
        {'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot', 'currency': 'EUR', 'shares': 4.0, 'purchasePrice': 100.0,
         'salePrice': 120.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 400.0, 'fees': 2.0, 'grossProceeds': 480.0, 'capitalGain': 80.0,
         'deemedIncome': 1.0, 'taxableGain': 79.0, 'totalTax': 20.0, 'netProceeds': 460.0},
        {'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot', 'currency': 'EUR', 'shares': 6.0, 'purchasePrice': 110.0,
         'salePrice': 120.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 660.0, 'fees': 3.0, 'grossProceeds': 720.0, 'capitalGain': 60.0,
         'deemedIncome': 2.0, 'taxableGain': 58.0, 'totalTax': 15.0, 'netProceeds': 705.0},
        {'securityName': 'ETF B', 'isin': 'W2', 'account': 'Depot', 'currency': 'EUR', 'shares': 5.0, 'purchasePrice': 50.0,
         'salePrice': 55.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 250.0, 'fees': 1.0, 'grossProceeds': 275.0, 'capitalGain': 25.0,
         'deemedIncome': 0.0, 'taxableGain': 25.0, 'totalTax': 6.0, 'netProceeds': 269.0},
    ])

    plan = summarize_sell_plan(lots)

    assert list(plan['securityName']) == ['ETF A', 'ETF B']
    etf_a = plan[plan['securityName'] == 'ETF A'].iloc[0]
    assert etf_a['shares'] == pytest.approx(10.0)                    # 4 + 6 lots summed
    assert etf_a['netProceeds'] == pytest.approx(1165.0)            # 460 + 705 summed
    assert etf_a['totalTax'] == pytest.approx(35.0)
    assert etf_a['salePrice'] == pytest.approx(120.0)              # constant across lots
    assert etf_a['salePriceDate'] == pd.Timestamp('2025-01-20')
    assert etf_a['purchasePrice'] == pytest.approx(106.0)          # (4*100 + 6*110) / 10 weighted


def test_summarize_sell_plan_weights_tax_ratio_by_gross_proceeds() -> None:
    lots = _sell_lots([
        {'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot', 'currency': 'EUR', 'shares': 1.0, 'purchasePrice': 100.0,
         'salePrice': 200.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 100.0, 'fees': 0.0, 'grossProceeds': 200.0, 'capitalGain': 100.0,
         'deemedIncome': 0.0, 'taxableGain': 100.0, 'totalTax': 20.0, 'netProceeds': 180.0},
        {'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot', 'currency': 'EUR', 'shares': 3.0, 'purchasePrice': 200.0,
         'salePrice': 200.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 600.0, 'fees': 0.0, 'grossProceeds': 600.0, 'capitalGain': 0.0,
         'deemedIncome': 0.0, 'taxableGain': 0.0, 'totalTax': 0.0, 'netProceeds': 600.0},
    ])

    plan = summarize_sell_plan(lots)

    assert plan['taxRatio'].iloc[0] == pytest.approx(20.0 / 800.0)  # not the mean of the lot ratios (5%)


def test_summarize_sell_plan_splits_same_security_across_accounts() -> None:
    """The same security held in two depots yields two order tickets, not one merged row."""
    lots = _sell_lots([
        {'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot', 'currency': 'EUR', 'shares': 4.0, 'purchasePrice': 100.0,
         'salePrice': 120.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 400.0, 'fees': 2.0, 'grossProceeds': 480.0, 'capitalGain': 80.0,
         'deemedIncome': 1.0, 'taxableGain': 79.0, 'totalTax': 20.0, 'netProceeds': 460.0},
        {'securityName': 'ETF A', 'isin': 'W1', 'account': 'Zweitdepot', 'currency': 'EUR', 'shares': 6.0, 'purchasePrice': 110.0,
         'salePrice': 120.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 660.0, 'fees': 3.0, 'grossProceeds': 720.0, 'capitalGain': 60.0,
         'deemedIncome': 2.0, 'taxableGain': 58.0, 'totalTax': 15.0, 'netProceeds': 705.0},
    ])

    plan = summarize_sell_plan(lots)

    assert set(plan['account']) == {'Depot', 'Zweitdepot'}
    assert plan[plan['account'] == 'Depot'].iloc[0]['shares'] == pytest.approx(4.0)
    assert plan[plan['account'] == 'Zweitdepot'].iloc[0]['shares'] == pytest.approx(6.0)


def test_summarize_sell_plan_splits_accounts_of_the_same_name() -> None:
    lot = {'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot', 'currency': 'EUR', 'shares': 4.0, 'purchasePrice': 100.0,
           'salePrice': 120.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 400.0, 'fees': 2.0, 'grossProceeds': 480.0,
           'capitalGain': 80.0, 'deemedIncome': 1.0, 'taxableGain': 79.0, 'totalTax': 20.0, 'netProceeds': 460.0}
    lots = _sell_lots([{'accountId': 'acc-1', **lot}, {'accountId': 'acc-2', **lot}])

    plan = summarize_sell_plan(lots)

    assert list(plan['account']) == ['Depot', 'Depot']
    assert list(plan['shares']) == pytest.approx([4.0, 4.0])


def test_summarize_sell_plan_carries_asset_class_when_present() -> None:
    """With --preserve-allocation the lots carry an assetClass; it must lead the plan and cluster securities."""
    lots = _sell_lots([
        {'assetClass': 'Equity', 'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot', 'currency': 'EUR',
         'shares': 4.0, 'purchasePrice': 100.0, 'salePrice': 120.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 400.0, 'fees': 2.0,
         'grossProceeds': 480.0, 'capitalGain': 80.0, 'deemedIncome': 1.0, 'taxableGain': 79.0,
         'totalTax': 20.0, 'netProceeds': 460.0},
        {'assetClass': 'Equity', 'securityName': 'ETF B', 'isin': 'W2', 'account': 'Depot', 'currency': 'EUR',
         'shares': 5.0, 'purchasePrice': 50.0, 'salePrice': 55.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 250.0, 'fees': 1.0,
         'grossProceeds': 275.0, 'capitalGain': 25.0, 'deemedIncome': 0.0, 'taxableGain': 25.0,
         'totalTax': 6.0, 'netProceeds': 269.0},
    ])

    plan = summarize_sell_plan(lots)

    assert list(plan.columns)[0] == 'assetClass'
    assert list(plan['assetClass']) == ['Equity', 'Equity']
    assert list(plan['securityName']) == ['ETF A', 'ETF B']  # two securities kept distinct within the class


def test_summarize_sell_plan_carries_class_share_without_summing_it() -> None:
    """classShare is a per-class weight; the plan must keep it constant per class, not sum it across securities."""
    lots = _sell_lots([
        {'assetClass': 'Equity', 'classShare': 0.6, 'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot',
         'currency': 'EUR', 'shares': 4.0, 'purchasePrice': 100.0, 'salePrice': 120.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 400.0,
         'fees': 2.0, 'grossProceeds': 480.0, 'capitalGain': 80.0, 'deemedIncome': 1.0, 'taxableGain': 79.0,
         'totalTax': 20.0, 'netProceeds': 460.0},
        {'assetClass': 'Equity', 'classShare': 0.6, 'securityName': 'ETF B', 'isin': 'W2', 'account': 'Depot',
         'currency': 'EUR', 'shares': 5.0, 'purchasePrice': 50.0, 'salePrice': 55.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 250.0,
         'fees': 1.0, 'grossProceeds': 275.0, 'capitalGain': 25.0, 'deemedIncome': 0.0, 'taxableGain': 25.0,
         'totalTax': 6.0, 'netProceeds': 269.0},
        {'assetClass': 'Bonds', 'classShare': 0.4, 'securityName': 'ETF C', 'isin': 'W3', 'account': 'Depot',
         'currency': 'EUR', 'shares': 3.0, 'purchasePrice': 30.0, 'salePrice': 33.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 90.0,
         'fees': 0.5, 'grossProceeds': 99.0, 'capitalGain': 9.0, 'deemedIncome': 0.0, 'taxableGain': 9.0,
         'totalTax': 2.0, 'netProceeds': 97.0},
    ])

    plan = summarize_sell_plan(lots)

    assert list(plan.columns)[-1] == 'classShare'
    assert list(plan['classShare']) == pytest.approx([0.6, 0.6, 0.4])


def test_summarize_sell_plan_keeps_securities_without_isin() -> None:
    """A security without an ISIN (e.g. crypto) must not be dropped, or the plan total under-reports."""
    lots = _sell_lots([
        {'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot', 'currency': 'EUR', 'shares': 4.0, 'purchasePrice': 100.0,
         'salePrice': 120.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 400.0, 'fees': 2.0, 'grossProceeds': 480.0, 'capitalGain': 80.0,
         'deemedIncome': 1.0, 'taxableGain': 79.0, 'totalTax': 20.0, 'netProceeds': 460.0},
        {'securityName': 'Bitcoin', 'isin': None, 'account': 'Krypto', 'currency': 'EUR', 'shares': 0.5, 'purchasePrice': 20000.0,
         'salePrice': 30000.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 10000.0, 'fees': 0.0, 'grossProceeds': 15000.0, 'capitalGain': 5000.0,
         'deemedIncome': 0.0, 'taxableGain': 5000.0, 'totalTax': 1300.0, 'netProceeds': 13700.0},
    ])

    plan = summarize_sell_plan(lots)

    assert set(plan['securityName']) == {'ETF A', 'Bitcoin'}
    assert plan['netProceeds'].sum() == pytest.approx(lots['netProceeds'].sum())  # nothing silently dropped


def test_summarize_sell_plan_preserves_total_proceeds() -> None:
    lots = _sell_lots([
        {'securityName': 'ETF A', 'isin': 'W1', 'account': 'Depot', 'currency': 'EUR', 'shares': 4.0, 'purchasePrice': 100.0,
         'salePrice': 120.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 400.0, 'fees': 2.0, 'grossProceeds': 480.0, 'capitalGain': 80.0,
         'deemedIncome': 1.0, 'taxableGain': 79.0, 'totalTax': 20.0, 'netProceeds': 460.0},
        {'securityName': 'ETF B', 'isin': 'W2', 'account': 'Depot', 'currency': 'EUR', 'shares': 5.0, 'purchasePrice': 50.0,
         'salePrice': 55.0, 'salePriceDate': pd.Timestamp('2025-01-20'), 'costBasis': 250.0, 'fees': 1.0, 'grossProceeds': 275.0, 'capitalGain': 25.0,
         'deemedIncome': 0.0, 'taxableGain': 25.0, 'totalTax': 6.0, 'netProceeds': 269.0},
    ])

    plan = summarize_sell_plan(lots)

    assert plan['netProceeds'].sum() == pytest.approx(lots['netProceeds'].sum())
    assert plan['totalTax'].sum() == pytest.approx(lots['totalTax'].sum())


def test_target_gross_and_net_are_mutually_exclusive() -> None:
    """The shared entry point (used by CLI and MCP) rejects both amount targets at once."""
    with pytest.raises(InputError, match="mutually exclusive"):
        prepare_share_sell_df(Portfolio(), empty_config(), datetime(2025, 1, 1), 26.375,
                              target_net=1000.0, target_gross=1000.0)


def test_shares_and_target_are_mutually_exclusive() -> None:
    with pytest.raises(InputError, match="mutually exclusive"):
        prepare_share_sell_df(Portfolio(), empty_config(), datetime(2025, 1, 1), 26.375,
                              security_id='sec-1', shares=10.0, target_gross=1000.0)


@pytest.mark.parametrize('kwargs', [{'shares': 10.0}, {'price': 100.0}])
def test_shares_and_price_require_a_security(kwargs: dict[str, Any]) -> None:
    """A price or share count given without a security would be applied to every holding."""
    with pytest.raises(InputError, match="a security"):
        prepare_share_sell_df(Portfolio(), empty_config(), datetime(2025, 1, 1), 26.375, **kwargs)


def test_prepare_share_sell_df_target_gross_reaches_requested_proceeds(portfolio_with_purchases: Portfolio) -> None:
    """End-to-end: target_gross sells just enough lots to realize the requested gross proceeds."""
    prices = pd.DataFrame(
        [[datetime(2024, 12, 31), 'sec-1', 200.0]], columns=['date', 'securityId', 'price']
    ).set_index(['date', 'securityId'])
    portfolio = Portfolio(
        accounts=portfolio_with_purchases.securities_accounts,
        transactions=portfolio_with_purchases.securities_account_transactions,
        securities=portfolio_with_purchases.securities,
        prices=prices,
    )

    result = prepare_share_sell_df(portfolio, empty_config(), datetime(2025, 1, 1), 26.375, target_gross=4000.0)

    assert result['grossProceeds'].sum() == pytest.approx(4000.0, abs=0.5)


def _priced_portfolio(portfolio_with_purchases: Portfolio) -> Portfolio:
    prices = pd.DataFrame([[datetime(2024, 12, 31), 'sec-1', 200.0]], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    return Portfolio(accounts=portfolio_with_purchases.securities_accounts, transactions=portfolio_with_purchases.securities_account_transactions,
                     securities=portfolio_with_purchases.securities, prices=prices)


@pytest.mark.parametrize('target, message', [
    ({'target_gross': 5000.0}, None),
    ({'target_gross': 500.0}, 'yields 2000.00 instead of the target of 500.00'),
    ({'target_gross': 8500.0}, 'yields 8000.00 instead of the target of 8500.00'),
    ({'target_net': 500.0}, 'instead of the target of 500.00'),
], ids=['hit', 'above', 'below', 'net'])
def test_target_missed_due_to_the_minimum_amount_is_reported(portfolio_with_purchases: Portfolio, warning_log: pytest.LogCaptureFixture,
                                                             target: dict[str, Any], message: str | None) -> None:
    priced = _priced_portfolio(portfolio_with_purchases)
    portfolio = Portfolio(priced.securities_accounts, priced.securities_account_transactions, priced.securities, priced.prices,
                          taxonomy_assignments=_portfolio([['Assets', 'sec-1', 'security', 'Equity', 100.0]]).taxonomy_assignments)

    prepare_share_sell_df(portfolio, empty_config(), datetime(2025, 1, 1), 26.375, taxonomy='Assets', min_amount=2000.0, **target)

    assert message in warning_log.text if message else 'instead of the target' not in warning_log.text


def test_sale_at_the_latest_price_carries_its_date(portfolio_with_purchases: Portfolio) -> None:
    result = prepare_share_sell_df(_priced_portfolio(portfolio_with_purchases), empty_config(), datetime(2025, 1, 1), 26.375)

    assert set(result['salePriceDate']) == {pd.Timestamp(2024, 12, 31)}


def _dollar_portfolio(portfolio_with_purchases: Portfolio) -> Portfolio:
    """The 45 shares bought for 4500 USD are worth 200 USD each."""
    priced = _priced_portfolio(portfolio_with_purchases)
    portfolio = Portfolio(priced.securities_accounts, priced.securities_account_transactions.assign(currency='USD'),
                          priced.securities.assign(currency='USD'), priced.prices)
    portfolio.base_currency = 'EUR'
    # a euro bought 2 USD at the purchases and buys 1.25 USD at the sale
    portfolio.exchange_rates = pd.DataFrame([
        [datetime(2019, 1, 1), 'USD', 2.0], [datetime(2024, 12, 30), 'USD', 1.25],
    ], columns=['date', 'currency', 'rate']).set_index(['date', 'currency'])
    return portfolio


def test_sale_in_another_currency_is_taxed_in_the_base_currency_with_the_currency_gain(portfolio_with_purchases: Portfolio) -> None:
    result = prepare_share_sell_df(_dollar_portfolio(portfolio_with_purchases), empty_config(), datetime(2025, 1, 1), 25.0)

    assert set(result['currency']) == {'EUR'}
    assert result['grossProceeds'].sum() == pytest.approx(45 * 200.0 / 1.25)
    assert result['costBasis'].sum() == pytest.approx(4500.0 / 2.0)
    assert result['capitalGain'].sum() == pytest.approx(7200.0 - 2250.0)
    assert result['totalTax'].sum() == pytest.approx((7200.0 - 2250.0) * 0.25)


def test_target_net_of_a_sale_in_another_currency_is_in_the_base_currency(portfolio_with_purchases: Portfolio) -> None:
    result = prepare_share_sell_df(_dollar_portfolio(portfolio_with_purchases), empty_config(), datetime(2025, 1, 1), 25.0, target_net=1000.0)

    assert set(result['currency']) == {'EUR'}
    assert result['netProceeds'].sum() == pytest.approx(1000.0)


def test_tax_ratio_is_tax_share_of_gross_proceeds(portfolio_with_purchases: Portfolio) -> None:
    result = prepare_share_sell_df(_priced_portfolio(portfolio_with_purchases), empty_config(), datetime(2025, 1, 1), 26.375)

    assert list(result['taxRatio']) == pytest.approx(list(result['totalTax'] / result['grossProceeds']))
    assert (result['taxRatio'] > 0).any()


@pytest.mark.parametrize('category, exempt_rate', [('Mischfonds', 15.0), ('Aktie', 0.0), (None, 0.0)])
def test_exempt_rate_is_taken_from_the_category_in_the_fund_taxonomy(
        portfolio_with_purchases: Portfolio, category: str | None, exempt_rate: float
) -> None:
    priced = _priced_portfolio(portfolio_with_purchases)
    categories = pd.DataFrame([['Fondsart', name, None] for name in ('Mischfonds', 'Aktie')], columns=['taxonomyName', 'name', 'parent'], index=['Mischfonds', 'Aktie'])
    assignments = pd.DataFrame([['Fondsart', 'sec-1', 'security', category, category]] if category else [],
                               columns=['taxonomyName', 'itemId', 'itemType', 'categoryName', 'categoryId'])
    portfolio = Portfolio(accounts=priced.securities_accounts, transactions=priced.securities_account_transactions,
                          securities=priced.securities, prices=priced.prices, taxonomy_categories=categories, taxonomy_assignments=assignments)
    config = load_config({'tax': {'fund-taxonomy': 'Fondsart', 'exemption-rates': {'Mischfonds': 15.0}}})

    result = prepare_share_sell_df(portfolio, config, datetime(2025, 1, 1), 26.375)

    assert set(result['exemptRate']) == {exempt_rate}


def test_sale_at_a_given_price_has_no_date(portfolio_with_purchases: Portfolio) -> None:
    result = prepare_share_sell_df(_priced_portfolio(portfolio_with_purchases), empty_config(), datetime(2025, 1, 1), 26.375, security_id='sec-1', price=210.0)

    assert result['salePriceDate'].isna().all()


def test_multi_category_warning_only_covers_held_securities(warning_log: pytest.LogCaptureFixture) -> None:
    portfolio = _portfolio([
        ['AA', 'sec-1', 'security', 'Equity', 6000],   # held, multi -> dominant Equity, warned
        ['AA', 'sec-1', 'security', 'Bonds', 4000],
        ['AA', 'sec-2', 'security', 'Equity', 10000],  # held, single
        ['AA', 'sec-4', 'security', 'Equity', 5000],   # NOT held, multi -> must not be warned about
        ['AA', 'sec-4', 'security', 'Bonds', 5000],
    ])
    holdings = _holdings(['sec-1', 'sec-2'])

    _resolve_categories(portfolio, 'AA', holdings)

    assert 'multiple categories' in warning_log.text
    assert 'ETF A' in warning_log.text            # held multi-category security is warned
    assert 'ETF D' not in warning_log.text        # unheld multi-category security is not
    assert 'not classified' not in warning_log.text  # every held security is classified here


def _order(name: str, capital_gain: float, total_tax: float, currency: str = 'EUR', account_id: str = 'acc-1') -> dict[str, Any]:
    return {'securityId': name, 'accountId': account_id, 'currency': currency, 'capitalGain': capital_gain,
            'deemedIncome': 0.0, 'exemptRate': 30.0, 'totalTax': total_tax}


def test_unoffset_losses_bound_the_tax_saving_of_the_loss_pot() -> None:
    lots = pd.DataFrame([_order('Winner', 1000.0, 184.63), _order('Loser', -200.0, 0.0)])

    losses = unoffset_losses(lots, 26.375)

    assert losses.loc['EUR', 'loss'] == pytest.approx(200.0)
    assert losses.loc['EUR', 'taxSaving'] == pytest.approx(200.0 * 0.7 * 0.26375)


def test_unoffset_losses_cannot_save_more_tax_than_the_sale_incurs() -> None:
    lots = pd.DataFrame([_order('Winner', 100.0, 18.46), _order('Loser', -2000.0, 0.0)])

    assert unoffset_losses(lots, 26.375).loc['EUR', 'taxSaving'] == pytest.approx(18.46)


def test_unoffset_losses_ignore_losses_offset_within_the_order() -> None:
    lots = pd.DataFrame([_order('Mixed', 1000.0, 147.70), _order('Mixed', -200.0, 0.0)])

    assert unoffset_losses(lots, 26.375).empty


def test_unoffset_losses_are_kept_apart_per_currency() -> None:
    lots = pd.DataFrame([_order('Winner', 1000.0, 184.63), _order('US Loser', -200.0, 0.0, 'USD')])

    assert unoffset_losses(lots, 26.375).empty  # the dollar loss has no dollar gain to offset


def test_unoffset_losses_keep_the_orders_of_different_accounts_apart() -> None:
    lots = pd.DataFrame([_order('Same', 600.0, 110.78, account_id='acc-1'), _order('Same', -500.0, 0.0, account_id='acc-2')])

    assert unoffset_losses(lots, 26.375).loc['EUR', 'loss'] == pytest.approx(500.0)


def _sell_plan(request: TopRequest, output_format: str, fields: str) -> Result:
    fixtures_dir = request.path.parent.parent / 'fixtures'
    return CliRunner().invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'), '--config', str(fixtures_dir / 'kommer.toml'), '--output', output_format,
        'simulate', 'share-sell', '--date', '2024-12-31', '--target-net', '12000', '--summary', '--fields', fields,
    ])


def test_share_sell_shows_only_the_requested_fields(request: TopRequest) -> None:
    result = _sell_plan(request, 'json', 'SecurityName,NetProceeds')

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert {tuple(row) for row in json.loads(result.output)} == {('currency', 'securityName', 'netProceeds')}


@pytest.mark.parametrize('rates, warned', [([], True), ([[datetime(2000, 1, 3), 'USD', 1.25]], False)])
def test_share_sell_warns_about_totals_of_unconverted_currencies_only(request: TopRequest, monkeypatch: pytest.MonkeyPatch, rates: list[list[Any]], warned: bool) -> None:
    exchange_rates = pd.DataFrame(rates, columns=['date', 'currency', 'rate']).set_index(['date', 'currency'])
    monkeypatch.setattr('pp_terminal.main.exchange_rates_of', lambda portfolio: ExchangeRateSchema.validate(exchange_rates))

    result = _sell_plan(request, 'table', 'SecurityName,NetProceeds')

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert ('without conversion: USD' in result.output) is warned


def test_share_sell_totals_the_tax_ratio_only_with_its_components(request: TopRequest) -> None:
    result = _sell_plan(request, 'table', 'SecurityName,TaxRatio')

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert '%' not in result.output.split('TOTAL')[1].splitlines()[0]


def test_select_fields_returns_only_the_requested_columns_besides_the_currency() -> None:
    plan = pd.DataFrame(columns=['securityName', 'currency', 'salePrice', 'salePriceDate', 'netProceeds'])

    assert select_fields(plan, 'securityname, SalePrice') == ['currency', 'securityName', 'salePrice']


def test_share_sell_marks_the_freshness_of_a_selected_sale_price(request: TopRequest) -> None:
    result = _sell_plan(request, 'table', 'SecurityName,SalePrice')

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert '●' in result.output


def test_select_fields_rejects_a_column_of_the_other_view() -> None:
    plan = pd.DataFrame(columns=['securityName', 'currency', 'netProceeds'])

    with pytest.raises(InputError, match="Column 'date' not found"):
        select_fields(plan, 'securityName,date')
