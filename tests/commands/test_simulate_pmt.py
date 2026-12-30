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

from datetime import datetime
import logging

import pandas as pd
import pytest

from pp_terminal.commands.simulate_pmt import blended_return_from_allocation, prepare_pmt_result, withdrawal_base, split_return_scenario, _format_value, _next_step_hint, resolve_return_scenarios
from pp_terminal.commands.simulate_share_sell import prepare_share_sell_df
from pp_terminal.domain.amortization import amortization_factor
from pp_terminal.utils.config import empty_config, load_config
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import AccountType, Money, Percent, TransactionType
from pp_terminal.exceptions import InputError


_DATE = datetime(2025, 1, 1)
_END_DATE = datetime(2055, 1, 1)
_HORIZON_YEARS = (_END_DATE - _DATE).days / 365.25
_TAX_RATE = 26.375


def _deposit_account(amount: float, retired: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    accounts = pd.DataFrame([
        ['Cash Account', AccountType.DEPOSIT.value, None, retired, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'], index=['dep-1'])
    accounts.index.name = 'accountId'

    transaction_type = TransactionType.DEPOSIT.value if amount >= 0 else TransactionType.REMOVAL.value
    transactions = pd.DataFrame([
        [datetime(2020, 1, 1), 'dep-1', None, transaction_type, amount, 0.0, AccountType.DEPOSIT.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    transactions = transactions.set_index(['date', 'accountId', 'securityId'])

    return accounts, transactions


@pytest.fixture(name='portfolio_with_prices')
def provide_portfolio_with_prices(portfolio_with_purchases: Portfolio) -> Portfolio:
    """45 shares of sec-1 with a cost basis of 4500, priced at 200 -> market value 9000, capital gain 4500."""
    prices = pd.DataFrame([
        [datetime(2024, 12, 31), 'sec-1', 200.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    return Portfolio(
        accounts=portfolio_with_purchases.securities_accounts,
        transactions=portfolio_with_purchases.securities_account_transactions,
        securities=portfolio_with_purchases.securities,
        prices=prices,
    )


@pytest.fixture(name='cash_only_portfolio')
def provide_cash_only_portfolio() -> Portfolio:
    accounts, transactions = _deposit_account(100000.0)
    return Portfolio(accounts=accounts, transactions=transactions)


def test_amortization_factor_zero_rate_is_linear() -> None:
    assert amortization_factor(0, 30) == pytest.approx(1 / 30)
    assert amortization_factor(0, 1) == pytest.approx(1.0)


def test_amortization_factor_known_annuity_value() -> None:
    assert amortization_factor(0.05, 30) == pytest.approx(0.0619537, abs=1e-6)


def test_amortization_factor_final_year_withdraws_everything() -> None:
    assert amortization_factor(0.05, 0.5) == 1.0
    assert amortization_factor(0.0, 1.0) == 1.0


@pytest.mark.parametrize('rate', [0.0, 0.02, 0.05, 0.08])
def test_amortization_factor_depletes_capital_exactly(rate: float) -> None:
    years, balance = 30, 100000.0
    withdrawal = balance * amortization_factor(rate, years)
    for _ in range(years):
        balance = (balance - withdrawal) * (1 + rate)
    assert balance == pytest.approx(0, abs=1e-6)


def test_prepare_pmt_result_taxes_the_drawn_gain(portfolio_with_prices: Portfolio) -> None:
    result = prepare_pmt_result(portfolio_with_prices, empty_config(), _DATE, _TAX_RATE, [5.0], _END_DATE, allowance=0.0)

    row = result.iloc[0]
    gross = 9000.0 * amortization_factor(0.05, _HORIZON_YEARS)
    # the same share of acc-1 (8000, oldest lot bought at 100) and acc-2 (1000, a gift) is sold; no Teilfreistellung without a fund taxonomy
    gain_per_euro = (8000.0 * 0.5 + 1000.0) / 9000.0
    expected_tax = gross * gain_per_euro * _TAX_RATE / 100

    assert row['grossPerYear'] == pytest.approx(gross)
    assert row['grossRate'] == pytest.approx(row['grossPerYear'] / 9000.0 * 100)
    assert row['netPerYear'] == pytest.approx(gross - expected_tax)
    assert row['netPerYear'] < row['grossPerYear']
    assert row['netPerMonth'] == pytest.approx(row['netPerYear'] / 12)
    assert row['netRate'] == pytest.approx(row['netPerYear'] / 9000.0 * 100)
    assert row['netRate'] <= row['grossRate']


def test_prepare_pmt_result_applies_the_exempt_rate_of_the_funds(portfolio_with_prices: Portfolio) -> None:
    security_ids = list(portfolio_with_prices.securities.index)
    categories = pd.DataFrame([['Fondsart', 'Aktienfonds', None]], columns=['taxonomyName', 'name', 'parent'], index=['equity'])
    assignments = pd.DataFrame({'taxonomyName': 'Fondsart', 'itemId': security_ids, 'itemType': 'security', 'categoryName': 'Aktienfonds', 'categoryId': 'equity'})
    portfolio = Portfolio(accounts=portfolio_with_prices.securities_accounts, transactions=portfolio_with_prices.securities_account_transactions,
                          securities=portfolio_with_prices.securities, prices=portfolio_with_prices.prices,
                          taxonomy_categories=categories, taxonomy_assignments=assignments)
    config = load_config({'tax': {'fund-taxonomy': 'Fondsart', 'exemption-rates': {'Aktienfonds': 30.0}}})

    row = prepare_pmt_result(portfolio, config, _DATE, _TAX_RATE, [5.0], _END_DATE, allowance=0.0).iloc[0]

    gross = 9000.0 * amortization_factor(0.05, _HORIZON_YEARS)
    assert row['netPerYear'] == pytest.approx(gross - gross * 5000.0 * (1 - 0.30) / 9000.0 * _TAX_RATE / 100)
    assert set(withdrawal_base(portfolio, config, _DATE, _TAX_RATE).lots['exemptRate']) == {30.0}  # passed on to the outlook


def _savings_plan_portfolio(prices: dict[str, float]) -> Portfolio:
    """Each security was bought twice in one securities account: 100 shares at 50 in 2015 and, where its price is below 150, 100 at 150 in 2024."""
    accounts = pd.DataFrame([['Depot', AccountType.SECURITIES.value, None, False, 'EUR']],
                            columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'], index=pd.Index(['depot'], name='accountId'))
    buys = [[datetime(2015, 1, 15), 'depot', security_id, TransactionType.BUY.value, -5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0]
            for security_id in prices]
    buys += [[datetime(2024, 1, 15), 'depot', 'etf-x', TransactionType.BUY.value, -15000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0]]
    transactions = pd.DataFrame(buys, columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    securities = pd.DataFrame([[security_id.upper(), security_id, 'EUR'] for security_id in prices], columns=['name', 'wkn', 'currency'],
                              index=pd.Index(list(prices), name='securityId'))
    quotes = pd.DataFrame([[datetime(2024, 12, 31), security_id, price] for security_id, price in prices.items()], columns=['date', 'securityId', 'price'])
    return Portfolio(accounts=accounts, transactions=transactions.set_index(['date', 'accountId', 'securityId']),
                     securities=securities, prices=quotes.set_index(['date', 'securityId']))


_SAVINGS_PLANS = [
    ({'etf-x': 100.0}, 20000.0, 500.0),  # 10 of the shares bought at 50 are sold at 100
    ({'etf-x': 90.0, 'etf-y': 100.0}, 28000.0, 400.0 + 250.0),  # 10 shares of etf-x at 90 and 5 of etf-y at 100, all bought at 50
]


@pytest.mark.parametrize('prices, market_value, expected_taxable_gain', _SAVINGS_PLANS)
def test_prepare_pmt_result_taxes_the_oldest_lots_which_a_withdrawal_sells(prices: dict[str, float], market_value: float, expected_taxable_gain: float) -> None:
    """The lots bought at 150 are below their cost, but a withdrawal of 5% does not sell them, so their losses must not lower the tax."""
    row = prepare_pmt_result(_savings_plan_portfolio(prices), empty_config(), _DATE, _TAX_RATE, [0.0], datetime(2045, 1, 1), allowance=0.0).iloc[0]

    assert row['grossPerYear'] == pytest.approx(market_value / 20)
    assert row['grossPerYear'] - row['netPerYear'] == pytest.approx(expected_taxable_gain * _TAX_RATE / 100)


def test_prepare_pmt_result_taxes_a_single_holding_like_the_sale_of_the_same_gross_amount() -> None:
    portfolio = _savings_plan_portfolio({'etf-x': 100.0})

    row = prepare_pmt_result(portfolio, empty_config(), _DATE, _TAX_RATE, [0.0], datetime(2045, 1, 1), allowance=0.0).iloc[0]
    sale = prepare_share_sell_df(portfolio, empty_config(), _DATE, _TAX_RATE, target_gross=row['grossPerYear'])

    assert row['grossPerYear'] - row['netPerYear'] == pytest.approx(sale['totalTax'].sum())


def test_prepare_pmt_result_allowance_shelters_small_gain(portfolio_with_prices: Portfolio) -> None:
    result = prepare_pmt_result(portfolio_with_prices, empty_config(), _DATE, _TAX_RATE, [5.0], _END_DATE, allowance=10000.0)

    row = result.iloc[0]
    assert row['netPerYear'] == pytest.approx(row['grossPerYear'])


def test_prepare_pmt_result_cash_only_is_untaxed(cash_only_portfolio: Portfolio) -> None:
    result = prepare_pmt_result(cash_only_portfolio, empty_config(), _DATE, _TAX_RATE, [5.0], _END_DATE)

    row = result.iloc[0]
    assert row['grossPerYear'] == pytest.approx(100000.0 * amortization_factor(0.05, _HORIZON_YEARS))
    assert row['netPerYear'] == pytest.approx(row['grossPerYear'])
    assert row['grossRate'] == pytest.approx(amortization_factor(0.05, _HORIZON_YEARS) * 100)
    assert row['netRate'] == pytest.approx(row['grossRate'])  # untaxed cash: net equals gross


def test_prepare_pmt_result_reports_the_start_capital_it_is_based_on(cash_only_portfolio: Portfolio) -> None:
    result = prepare_pmt_result(cash_only_portfolio, empty_config(), _DATE, _TAX_RATE, [5.0, 2.0], _END_DATE)

    # repeated per row, since csv and json output have no channel for anything but the table
    assert list(result['startCapital']) == pytest.approx([100000.0, 100000.0])
    # the rates the table shows are percentages of exactly this amount
    assert result.iloc[0]['grossPerYear'] == pytest.approx(result.iloc[0]['startCapital'] * result.iloc[0]['grossRate'] / 100)


def test_prepare_pmt_result_labels_amounts_with_the_base_currency(cash_only_portfolio: Portfolio) -> None:
    result = prepare_pmt_result(cash_only_portfolio, empty_config(), _DATE, _TAX_RATE, [5.0, 2.0], _END_DATE)

    assert list(result['currency']) == [cash_only_portfolio.base_currency] * 2


def _portfolio_with_dollars(portfolio_with_prices: Portfolio) -> Portfolio:
    """Securities worth 9000 USD with a capital gain of 4500 USD, 1000 EUR and 500 USD in cash."""
    accounts, transactions = _deposit_account(1000.0)
    accounts.loc['dep-2'] = ['Dollar Account', AccountType.DEPOSIT.value, None, False, 'USD']
    transactions.loc[(datetime(2020, 1, 1), 'dep-2', None), :] = [TransactionType.DEPOSIT.value, 500.0, 0.0, AccountType.DEPOSIT.value, 'USD', 0.0, 0.0]
    portfolio = Portfolio(
        accounts=pd.concat([portfolio_with_prices.securities_accounts, accounts]),
        transactions=pd.concat([portfolio_with_prices.securities_account_transactions.assign(currency='USD'), transactions]),
        securities=portfolio_with_prices.securities,
        prices=portfolio_with_prices.prices,
    )
    portfolio.base_currency = 'EUR'
    return portfolio


def test_withdrawal_base_warns_about_unconverted_currencies(portfolio_with_prices: Portfolio, caplog: pytest.LogCaptureFixture) -> None:
    portfolio = _portfolio_with_dollars(portfolio_with_prices)

    with caplog.at_level(logging.WARNING):
        base = withdrawal_base(portfolio, empty_config(), _DATE, _TAX_RATE)

    assert base.start_capital == pytest.approx(9000.0 + 1000.0 + 500.0)
    assert f"Values in other currencies than EUR are added up without conversion: Dollar Account, {portfolio.securities.loc['sec-1', 'name']}" in caplog.text


def test_withdrawal_base_converts_other_currencies_with_the_exchange_rates(portfolio_with_prices: Portfolio, caplog: pytest.LogCaptureFixture) -> None:
    portfolio = _portfolio_with_dollars(portfolio_with_prices)
    # the dollar was cheaper when the securities were bought than it is at the withdrawal
    portfolio.exchange_rates = pd.DataFrame([
        [datetime(2019, 1, 1), 'USD', 2.0], [datetime(2024, 12, 30), 'USD', 1.25],
    ], columns=['date', 'currency', 'rate']).set_index(['date', 'currency'])

    with caplog.at_level(logging.WARNING):
        base = withdrawal_base(portfolio, empty_config(), _DATE, _TAX_RATE)

    assert base.start_capital == pytest.approx(7200.0 + 1000.0 + 400.0)
    assert base.lots['grossProceeds'].sum() == pytest.approx(7200.0)
    assert base.lots['costBasis'].sum() == pytest.approx(4500.0 / 2.0)
    assert base.lots['capitalGain'].sum() == pytest.approx(7200.0 - 2250.0)  # with the currency gain
    assert base.lots['taxableGain'].sum() == pytest.approx(7200.0 - 2250.0)
    assert set(base.lots['currency']) == {'EUR'}
    assert 'without conversion' not in caplog.text


def test_withdrawal_base_does_not_warn_in_the_base_currency_only(caplog: pytest.LogCaptureFixture) -> None:
    """The emptied dollar account keeps a float residue of its bookings."""
    accounts, transactions = _deposit_account(1000.0)
    accounts.loc['dep-2'] = ['Dollar Account', AccountType.DEPOSIT.value, None, False, 'USD']
    dollar_transactions = pd.DataFrame([
        [datetime(2020, 1, day), 'dep-2', None, TransactionType.DEPOSIT.value if amount > 0 else TransactionType.REMOVAL.value, amount, 0.0, AccountType.DEPOSIT.value, 'USD', 0.0, 0.0]
        for day, amount in enumerate([0.1, 0.2, -0.3], start=1)
    ], columns=['date', 'accountId', 'securityId', *transactions.columns]).set_index(['date', 'accountId', 'securityId'])
    portfolio = Portfolio(accounts=accounts, transactions=pd.concat([transactions, dollar_transactions]))
    portfolio.base_currency = 'EUR'

    with caplog.at_level(logging.WARNING):
        withdrawal_base(portfolio, empty_config(), _DATE, _TAX_RATE)

    assert 'without conversion' not in caplog.text


def test_percent_columns_are_not_formatted_as_money() -> None:
    """Money and Percent are both plain floats, so only the column name keeps the currency off the rates."""
    row = pd.Series({'currency': 'EUR', 'grossRate': Percent(5.73), 'grossPerYear': Money(1338.44)})

    assert '€' not in _format_value(row['grossRate'], 'grossRate', row)
    assert '€' in _format_value(row['grossPerYear'], 'grossPerYear', row)


def test_prepare_pmt_result_zero_return_spreads_capital_evenly(cash_only_portfolio: Portfolio) -> None:
    result = prepare_pmt_result(cash_only_portfolio, empty_config(), _DATE, _TAX_RATE, [0.0], _END_DATE)

    assert result.iloc[0]['grossPerYear'] == pytest.approx(100000.0 / _HORIZON_YEARS)


def test_prepare_pmt_result_one_row_per_return_rate(cash_only_portfolio: Portfolio) -> None:
    result = prepare_pmt_result(cash_only_portfolio, empty_config(), _DATE, _TAX_RATE, [2.0, 5.0, 0.0], _END_DATE)

    assert list(result['assumedReturn']) == [2.0, 5.0, 0.0]  # given order is kept
    for _, row in result.iterrows():
        assert row['grossPerYear'] == pytest.approx(100000.0 * amortization_factor(row['assumedReturn'] / 100, _HORIZON_YEARS))


def test_prepare_pmt_result_empty_portfolio() -> None:
    assert prepare_pmt_result(Portfolio(), empty_config(), _DATE, _TAX_RATE, [5.0], _END_DATE).empty


def test_prepare_pmt_result_no_rates() -> None:
    assert prepare_pmt_result(Portfolio(), empty_config(), _DATE, _TAX_RATE, [], _END_DATE).empty


def test_prepare_pmt_result_missing_prices(portfolio_with_purchases: Portfolio) -> None:
    with pytest.raises(InputError, match="No price data"):
        prepare_pmt_result(portfolio_with_purchases, empty_config(), _DATE, _TAX_RATE, [5.0], _END_DATE)


def test_prepare_pmt_result_end_date_must_be_in_the_future(cash_only_portfolio: Portfolio) -> None:
    with pytest.raises(InputError, match="end date must be after"):
        prepare_pmt_result(cash_only_portfolio, empty_config(), _DATE, _TAX_RATE, [5.0], datetime(2024, 1, 1))


def test_next_step_hint_splits_gross_proportionally_between_cash_and_securities() -> None:
    hint = _next_step_hint(1000.0, 200.0, 5.0)  # 5% withdrawal rate on 200 cash = 10 drawn from cash
    assert 'spend 10.00' in hint
    assert 'cash balance of 200.00' in hint
    assert '--target-gross 990.00' in hint


def test_next_step_hint_without_cash_targets_full_gross() -> None:
    for hint in (_next_step_hint(1000.0, 0.0, 5.0), _next_step_hint(1000.0, -500.0, 5.0)):
        assert '--target-gross 1000.00' in hint
        assert 'cash balance' not in hint


def test_next_step_hint_cash_heavy_funds_entirely_from_cash() -> None:
    hint = _next_step_hint(1000.0, 100_000.0, 5.0)  # proportional cash draw exceeds the gross withdrawal
    assert 'Fund the full 1000.00' in hint
    assert 'share-sell' not in hint


def test_next_step_hint_multiple_rates_uses_placeholder() -> None:
    hint = _next_step_hint(None, 200.0, None)
    assert 'Pick a row' in hint
    assert '--target-gross <grossPerYear>' in hint


def _with_cash_and_taxonomy(portfolio: Portfolio, cash: float, assignment_rows: list[list[object]], retired: bool = False) -> Portfolio:
    deposit_accounts, deposit_transactions = _deposit_account(cash, retired=retired)
    assignments = pd.DataFrame(assignment_rows, columns=['taxonomyName', 'itemId', 'itemType', 'categoryName', 'weight'])
    return Portfolio(
        accounts=pd.concat([portfolio.securities_accounts, deposit_accounts]),
        transactions=pd.concat([portfolio.securities_account_transactions, deposit_transactions]),
        securities=portfolio.securities,
        prices=portfolio.prices,
        taxonomy_assignments=assignments,
    )


def test_blended_return_weights_allocation_and_dilutes_unclassified_cash(portfolio_with_prices: Portfolio) -> None:
    portfolio = _with_cash_and_taxonomy(portfolio_with_prices, 1000.0, [['AA', 'sec-1', 'security', 'Equity', 10000]])

    blended = blended_return_from_allocation(portfolio, _DATE, 'AA', {'Equity': 5.0})

    assert blended == pytest.approx(9000.0 * 5.0 / 10000.0)  # 9000 securities at 5%, 1000 unclassified cash at 0%


def test_blended_return_uses_class_of_assigned_cash_account(portfolio_with_prices: Portfolio) -> None:
    portfolio = _with_cash_and_taxonomy(portfolio_with_prices, 1000.0, [
        ['AA', 'sec-1', 'security', 'Equity', 10000],
        ['AA', 'dep-1', 'account', 'Cash', 10000],
    ])

    blended = blended_return_from_allocation(portfolio, _DATE, 'AA', {'Equity': 5.0, 'Cash': 1.0})

    assert blended == pytest.approx((9000.0 * 5.0 + 1000.0 * 1.0) / 10000.0)


def test_blended_return_warns_about_multiple_categories_of_held_securities_only(portfolio_with_prices: Portfolio, caplog: pytest.LogCaptureFixture) -> None:
    portfolio = _with_cash_and_taxonomy(portfolio_with_prices, 1000.0, [
        ['AA', 'sec-1', 'security', 'Equity', 10000],
        ['AA', 'sec-sold', 'security', 'Equity', 5000],
        ['AA', 'sec-sold', 'security', 'Bonds', 5000],
    ])

    with caplog.at_level(logging.WARNING):
        blended_return_from_allocation(portfolio, _DATE, 'AA', {'Equity': 5.0})

    assert 'span multiple categories' not in caplog.text


def test_split_return_scenario_separates_default_from_overrides() -> None:
    assert split_return_scenario({'*': 4.0, 'Equity': 5.0}) == (4.0, {'Equity': 5.0})
    assert split_return_scenario({'Equity': 5.0}) == (None, {'Equity': 5.0})
    assert split_return_scenario({'*': 3.0}) == (3.0, {})


def test_blended_return_default_rate_fills_unlisted_category(portfolio_with_prices: Portfolio, caplog: pytest.LogCaptureFixture) -> None:
    portfolio = _with_cash_and_taxonomy(portfolio_with_prices, 1000.0, [
        ['AA', 'sec-1', 'security', 'Equity', 10000],
        ['AA', 'dep-1', 'account', 'Cash', 10000],
    ])

    with caplog.at_level(logging.WARNING):
        blended = blended_return_from_allocation(portfolio, _DATE, 'AA', {'*': 2.0, 'Equity': 5.0})

    assert blended == pytest.approx((9000.0 * 5.0 + 1000.0 * 2.0) / 10000.0)  # Cash falls back to the '*' default
    assert 'No return configured' not in caplog.text  # the default covers it, so no warning


def test_blended_return_default_only_applies_to_every_category(portfolio_with_prices: Portfolio) -> None:
    portfolio = _with_cash_and_taxonomy(portfolio_with_prices, 1000.0, [
        ['AA', 'sec-1', 'security', 'Equity', 10000],
        ['AA', 'dep-1', 'account', 'Cash', 10000],
    ])

    assert blended_return_from_allocation(portfolio, _DATE, 'AA', {'*': 3.0}) == pytest.approx(3.0)


def test_blended_return_unclassified_security_contributes_zero(portfolio_with_prices: Portfolio) -> None:
    portfolio = _with_cash_and_taxonomy(portfolio_with_prices, 1000.0, [['AA', 'sec-other', 'security', 'Equity', 10000]])

    assert blended_return_from_allocation(portfolio, _DATE, 'AA', {'Equity': 5.0}) == pytest.approx(0.0)


def test_blended_return_unconfigured_class_contributes_zero(portfolio_with_prices: Portfolio) -> None:
    portfolio = _with_cash_and_taxonomy(portfolio_with_prices, 1000.0, [['AA', 'sec-1', 'security', 'Equity', 10000]])

    assert blended_return_from_allocation(portfolio, _DATE, 'AA', {'Bonds': 2.0}) == pytest.approx(0.0)


def _retire_securities_account(portfolio: Portfolio, account_id: str) -> Portfolio:
    accounts = portfolio.securities_accounts.copy()
    accounts.loc[account_id, 'isRetired'] = True

    return Portfolio(
        accounts=accounts,
        transactions=portfolio.securities_account_transactions,
        securities=portfolio.securities,
        prices=portfolio.prices,
        taxonomy_assignments=portfolio.taxonomy_assignments,
    )


def test_start_capital_excludes_retired_securities_account(portfolio_with_prices: Portfolio) -> None:
    portfolio = _retire_securities_account(portfolio_with_prices, 'acc-2')  # holds the 5 gifted shares

    result = prepare_pmt_result(portfolio, empty_config(), _DATE, _TAX_RATE, [5.0], _END_DATE, allowance=0.0)

    assert result.iloc[0]['startCapital'] == pytest.approx(8000.0)  # 40 shares @ 200 left in acc-1


def test_blended_return_excludes_retired_securities_account(portfolio_with_prices: Portfolio) -> None:
    portfolio = _with_cash_and_taxonomy(_retire_securities_account(portfolio_with_prices, 'acc-2'), 1000.0, [
        ['AA', 'sec-1', 'security', 'Equity', 10000],
        ['AA', 'dep-1', 'account', 'Cash', 10000],
    ])

    blended = blended_return_from_allocation(portfolio, _DATE, 'AA', {'Equity': 5.0, 'Cash': 1.0})

    assert blended == pytest.approx((8000.0 * 5.0 + 1000.0 * 1.0) / 9000.0)  # retired account drops out of the weights


def test_blended_return_excludes_retired_cash_without_warning(portfolio_with_prices: Portfolio, caplog: pytest.LogCaptureFixture) -> None:
    portfolio = _with_cash_and_taxonomy(portfolio_with_prices, 1000.0, [['AA', 'sec-1', 'security', 'Equity', 10000]], retired=True)

    with caplog.at_level(logging.WARNING):
        blended = blended_return_from_allocation(portfolio, _DATE, 'AA', {'Equity': 5.0})

    assert blended == pytest.approx(5.0)  # retired cash neither dilutes the blend...
    assert 'not classified' not in caplog.text  # ...nor triggers the unclassified-account warning


def test_resolve_return_scenarios_mixes_fixed_and_blended(portfolio_with_prices: Portfolio) -> None:
    portfolio = _with_cash_and_taxonomy(portfolio_with_prices, 1000.0, [['AA', 'sec-1', 'security', 'Equity', 10000]])

    scenarios = resolve_return_scenarios(portfolio, 'AA', _DATE, [2.0, 6.0, {'Equity': 5.0}])

    assert scenarios[:2] == [2.0, 6.0]  # fixed rates kept in order
    assert scenarios[2] == pytest.approx(9000.0 * 5.0 / 10000.0)  # per-category entry blended into one rate


def test_resolve_return_scenarios_per_category_entry_requires_taxonomy(portfolio_with_prices: Portfolio) -> None:
    with pytest.raises(InputError, match="taxonomy"):
        resolve_return_scenarios(portfolio_with_prices, None, _DATE, [{'Equity': 5.0}])


def test_prepare_pmt_result_ignores_retired_cash(portfolio_with_prices: Portfolio) -> None:
    deposit_accounts, deposit_transactions = _deposit_account(100000.0, retired=True)
    portfolio = Portfolio(
        accounts=pd.concat([portfolio_with_prices.securities_accounts, deposit_accounts]),
        transactions=pd.concat([portfolio_with_prices.securities_account_transactions, deposit_transactions]),
        securities=portfolio_with_prices.securities,
        prices=portfolio_with_prices.prices,
    )

    result = prepare_pmt_result(portfolio, empty_config(), _DATE, _TAX_RATE, [5.0], _END_DATE, allowance=0.0)

    # retired cash must not inflate the withdrawal base: identical to the securities-only result (9000 market value)
    assert result.iloc[0]['grossPerYear'] == pytest.approx(9000.0 * amortization_factor(0.05, _HORIZON_YEARS))


def _transferred_depot_portfolio() -> Portfolio:
    """10 shares bought in depot1 for 1000, then transferred in full to depot2; priced at 200 -> 2000 market value."""
    accounts = pd.DataFrame([
        ['Depot 1', AccountType.SECURITIES.value, None, False, 'EUR'],
        ['Depot 2', AccountType.SECURITIES.value, None, False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'], index=['depot1', 'depot2'])
    accounts.index.name = 'accountId'

    columns = ['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees', 'transferTargetAccount']
    transactions = pd.DataFrame([
        [datetime(2020, 1, 15), 'depot1', 'sec-1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec-1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 15), 'depot2', 'sec-1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ], columns=columns).set_index(['date', 'accountId', 'securityId'])

    securities = pd.DataFrame([['Test ETF', 'IE00B4L5Y983', 'EUR']], columns=['name', 'wkn', 'currency'], index=['sec-1'])
    securities.index.name = 'securityId'
    prices = pd.DataFrame([[datetime(2024, 12, 31), 'sec-1', 200.0]], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    return Portfolio(accounts=accounts, transactions=transactions, securities=securities, prices=prices)


def test_prepare_pmt_result_counts_fully_transferred_position() -> None:
    """A position whose lots all moved to another depot still backs a withdrawal: the source account is empty
    and the destination holds only a TRANSFER_IN, so slicing the FIFO frontier per account would lose it."""
    result = prepare_pmt_result(_transferred_depot_portfolio(), empty_config(), _DATE, _TAX_RATE, [5.0], _END_DATE, allowance=0.0)

    row = result.iloc[0]
    gross = 2000.0 * amortization_factor(0.05, _HORIZON_YEARS)
    gain_per_euro = 1000.0 / 2000.0

    assert row['startCapital'] == pytest.approx(2000.0)
    assert row['grossPerYear'] == pytest.approx(gross)
    assert row['netPerYear'] == pytest.approx(gross - gross * gain_per_euro * _TAX_RATE / 100)


def test_prepare_pmt_result_negative_cash_cancels_depot(portfolio_with_prices: Portfolio) -> None:
    deposit_accounts, deposit_transactions = _deposit_account(-20000.0)
    portfolio = Portfolio(
        accounts=pd.concat([portfolio_with_prices.securities_accounts, deposit_accounts]),
        transactions=pd.concat([portfolio_with_prices.securities_account_transactions, deposit_transactions]),
        securities=portfolio_with_prices.securities,
        prices=portfolio_with_prices.prices,
    )

    with pytest.raises(InputError, match="nothing left to withdraw"):
        prepare_pmt_result(portfolio, empty_config(), _DATE, _TAX_RATE, [5.0], _END_DATE)
