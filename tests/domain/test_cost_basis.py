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

import logging
from datetime import datetime, timedelta

import pandas as pd
import pytest
from _pytest.logging import LogCaptureFixture

from pp_terminal.domain.filters import filter_by_security
from pp_terminal.domain.cost_basis import SellContext, calculate_cost_basis_by_security, enrich_fifo_lots, get_remaining_lots_after_fifo_matching, lots_to_currency
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import AccountType, ExchangeRateSchema, TransactionType, TaxPaidSchema
from tests.conftest import fifo_sell


def test_only_purchases_no_sells(portfolio_with_purchases: Portfolio) -> None:
    """Test cost basis with only purchases (no sells)."""
    cost_basis = calculate_cost_basis_by_security(portfolio_with_purchases.securities_account_transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    # Lot 1: 10 shares @ €100 = €1,000
    # Lot 2: 10 shares @ €150 = €1,500
    # Lot 3: 5 shares @ €0 = €0
    # Lot 4: 20 shares @ €100 = €2,000
    # Total: €4,500
    assert cost_basis == pytest.approx(4500.0, abs=0.01)

def test_purchases_and_sells(portfolio_with_sells: Portfolio) -> None:
    cost_basis = calculate_cost_basis_by_security(portfolio_with_sells.securities_account_transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    # Purchases:
    #   2020-01-15: acc-1, 10 shares @ €100 = €1,000
    #   2020-06-20: acc-1, 10 shares @ €150 = €1,500
    #   2021-03-10: acc-2, 5 shares @ €0 = €0
    #   2022-01-05: acc-1, 20 shares @ €100 = €2,000
    # Sales:
    #   2020-12-01: acc-1, 7 shares (consumes 7 from lot 1)
    #   2023-06-15: acc-2, 3 shares (consumes 3 from lot 3)
    # Remaining:
    #   Lot 1: 3 shares @ €100 = €300
    #   Lot 2: 10 shares @ €150 = €1,500
    #   Lot 3: 2 shares @ €0 = €0
    #   Lot 4: 20 shares @ €100 = €2,000
    # Total: €3,800
    assert cost_basis == pytest.approx(3800.0, abs=0.01)


def test_no_transactions() -> None:
    """Test with portfolio that has no transactions."""
    accounts = pd.DataFrame([
        ['Account 1', AccountType.SECURITIES.value, None, False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'], index=['acc-1'])
    accounts.index.name = 'accountId'

    portfolio = Portfolio(accounts=accounts, transactions=None, securities=None, prices=None)

    cost_basis = calculate_cost_basis_by_security(portfolio.securities_account_transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    assert cost_basis == pytest.approx(0.0)

def test_no_purchases_for_security(portfolio_with_purchases: Portfolio) -> None:
    """Test with security that has no purchases."""
    cost_basis = calculate_cost_basis_by_security(portfolio_with_purchases.securities_account_transactions.pipe(filter_by_security, security_id='non-existent-security')).sum()

    assert cost_basis == pytest.approx(0.0)


def test_all_shares_sold(portfolio_with_purchases: Portfolio) -> None:
    """Test cost basis when all shares have been sold."""
    transactions = portfolio_with_purchases.securities_account_transactions.copy()

    # Add sales that exhaust all lots
    sales = pd.DataFrame([
        [datetime(2023, 1, 1), 'acc-1', 'sec-1', TransactionType.SELL.value, 2000.0, 20.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],  # Sell lot 1 (10) + lot 2 (10)
        [datetime(2023, 2, 1), 'acc-2', 'sec-1', TransactionType.SELL.value, 500.0, 5.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],  # Sell lot 3 (5)
        [datetime(2023, 3, 1), 'acc-1', 'sec-1', TransactionType.SELL.value, 2000.0, 20.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],  # Sell lot 4 (20)
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    sales = sales.set_index(['date', 'accountId', 'securityId'])

    transactions = pd.concat([transactions, sales])

    cost_basis = calculate_cost_basis_by_security(transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    assert cost_basis == pytest.approx(0.0)


def test_sell_exceeds_purchases(portfolio_with_purchases: Portfolio, caplog: LogCaptureFixture) -> None:
    """Test cost basis when sells exceed available shares (partial matching)."""
    transactions = portfolio_with_purchases.securities_account_transactions.copy()

    # Try to sell more shares than available from acc-1
    sales = pd.DataFrame([
        [datetime(2023, 1, 1), 'acc-1', 'sec-1', TransactionType.SELL.value, 5000.0, 50.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],  # Try to sell 50, only 40 available in acc-1
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    sales = sales.set_index(['date', 'accountId', 'securityId'])

    transactions = pd.concat([transactions, sales])

    with caplog.at_level(logging.WARNING):
        cost_basis = calculate_cost_basis_by_security(transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    # Should only match the 40 shares available in acc-1, leaving acc-2's 5 shares
    # Remaining: 5 shares @ €0 (lot 3 from acc-2) = €0
    assert cost_basis == pytest.approx(0.0, abs=0.01)
    assert 'could not be fully matched' in caplog.text


def test_sell_on_the_day_before_the_first_purchase_does_not_consume_later_lots(portfolio_with_purchases: Portfolio, caplog: LogCaptureFixture) -> None:
    transactions = portfolio_with_purchases.securities_account_transactions.copy()

    sales = pd.DataFrame([
        [datetime(2020, 1, 14), 'acc-1', 'sec-1', TransactionType.SELL.value, 500.0, 5.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    sales = sales.set_index(['date', 'accountId', 'securityId'])

    transactions = pd.concat([transactions, sales])

    with caplog.at_level(logging.WARNING):
        cost_basis = calculate_cost_basis_by_security(transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    assert cost_basis == pytest.approx(4500.0, abs=0.01)
    assert 'for security sec-1 on 2020-01-14 in account acc-1 could not be fully matched' in caplog.text
    assert 'may be off by up to that many shares' in caplog.text


def test_sell_without_time_of_day_matches_purchase_later_on_the_same_day(portfolio_with_purchases: Portfolio, caplog: LogCaptureFixture) -> None:
    transactions = portfolio_with_purchases.securities_account_transactions.copy()

    sec2_transactions = pd.DataFrame([
        [datetime(2020, 1, 1, 10), 'acc-1', 'sec-2', TransactionType.BUY.value, -3000.0, 30.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.SELL.value, 1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    sec2_transactions = sec2_transactions.set_index(['date', 'accountId', 'securityId'])

    transactions = pd.concat([transactions, sec2_transactions])

    with caplog.at_level(logging.WARNING):
        cost_basis = calculate_cost_basis_by_security(transactions.pipe(filter_by_security, security_id='sec-2')).sum()

    assert cost_basis == pytest.approx(2000.0, abs=0.01)
    assert 'could not be fully matched' not in caplog.text


def test_multiple_securities(portfolio_with_purchases: Portfolio) -> None:
    """Test cost basis correctly filters by security_id."""
    transactions = portfolio_with_purchases.securities_account_transactions.copy()

    # Add transactions for a second security
    sec2_transactions = pd.DataFrame([
        [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, -3000.0, 30.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],  # 30 shares @ 100
        [datetime(2020, 6, 1), 'acc-1', 'sec-2', TransactionType.SELL.value, 1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],  # Sell 10 shares
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    sec2_transactions = sec2_transactions.set_index(['date', 'accountId', 'securityId'])

    transactions = pd.concat([transactions, sec2_transactions])

    # Calculate cost basis for sec-1 (should ignore sec-2)
    cost_basis_sec1 = calculate_cost_basis_by_security(transactions.pipe(filter_by_security, security_id='sec-1')).sum()
    assert cost_basis_sec1 == pytest.approx(4500.0, abs=0.01)

    # Calculate cost basis for sec-2 (30 - 10 = 20 shares @ €100 = €2,000)
    cost_basis_sec2 = calculate_cost_basis_by_security(transactions.pipe(filter_by_security, security_id='sec-2')).sum()
    assert cost_basis_sec2 == pytest.approx(2000.0, abs=0.01)


def test_cost_basis_with_fees() -> None:
    """Test that transaction fees are included in cost basis calculation."""
    accounts = pd.DataFrame([
        ['Account 1', AccountType.SECURITIES.value, None, False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'],
       index=['acc-1'])
    accounts.index.name = 'accountId'

    # Purchase with fees: amount = -1000, fees = 10, shares = 10
    # purchasePrice = 1000 / 10 = 100 per share (actual market price)
    # costBasis = 100 * 10 + 10 = 1010 (includes fees)
    transactions = pd.DataFrame([
        [datetime(2020, 1, 15), 'acc-1', 'sec-1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 10.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    transactions = transactions.set_index(['date', 'accountId', 'securityId'])

    portfolio = Portfolio(accounts=accounts, transactions=transactions, securities=None, prices=None)
    cost_basis = calculate_cost_basis_by_security(portfolio.securities_account_transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    # Total cost basis: (10 shares * 100) + 10 fees = 1010
    assert cost_basis == pytest.approx(1010.0, abs=0.01)


def test_cost_basis_with_fees_and_sells() -> None:
    """Test that fees are properly allocated during FIFO matching with partial lot sales."""
    accounts = pd.DataFrame([
        ['Account 1', AccountType.SECURITIES.value, None, False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'],
       index=['acc-1'])
    accounts.index.name = 'accountId'

    # Lot 1: purchasePrice = 1000 / 10 = 100, fees = 20, shares = 10
    # Lot 2: purchasePrice = 1500 / 10 = 150, fees = 30, shares = 10
    # Sell 7 shares (consumes 7 from lot 1, fees proportionally reduced to 6)
    # Remaining lot 1: 3 shares @ 100 + 6 fees = 306
    # Remaining lot 2: 10 shares @ 150 + 30 fees = 1530
    # Total: 1836
    transactions = pd.DataFrame([
        [datetime(2020, 1, 15), 'acc-1', 'sec-1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 20.0],
        [datetime(2020, 6, 20), 'acc-1', 'sec-1', TransactionType.BUY.value, -1500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 30.0],
        [datetime(2020, 12, 1), 'acc-1', 'sec-1', TransactionType.SELL.value, 1400.0, 7.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    transactions = transactions.set_index(['date', 'accountId', 'securityId'])

    portfolio = Portfolio(accounts=accounts, transactions=transactions, securities=None, prices=None)
    cost_basis = calculate_cost_basis_by_security(portfolio.securities_account_transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    assert cost_basis == pytest.approx(1836.0, abs=0.01)


def test_cost_basis_with_mixed_fees() -> None:
    """Test cost basis with some transactions having fees and others not."""
    accounts = pd.DataFrame([
        ['Account 1', AccountType.SECURITIES.value, None, False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'],
       index=['acc-1'])
    accounts.index.name = 'accountId'

    # Lot 1: purchasePrice = 100, no fees (None treated as 0), shares = 10 → costBasis = 1000
    # Lot 2: purchasePrice = 150, fees = 30, shares = 10 → costBasis = 1500 + 30 = 1530
    # Lot 3: purchasePrice = 100, fees = 0 (explicit), shares = 20 → costBasis = 2000
    transactions = pd.DataFrame([
        [datetime(2020, 1, 15), 'acc-1', 'sec-1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, None],  # No fees (None)
        [datetime(2020, 6, 20), 'acc-1', 'sec-1', TransactionType.BUY.value, -1500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 30.0],  # With fees
        [datetime(2022, 1, 5), 'acc-1', 'sec-1', TransactionType.BUY.value, -2000.0, 20.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],  # Explicit 0 fees
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    transactions = transactions.set_index(['date', 'accountId', 'securityId'])

    portfolio = Portfolio(accounts=accounts, transactions=transactions, securities=None, prices=None)
    cost_basis = calculate_cost_basis_by_security(portfolio.securities_account_transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    # Total: (10*100 + 0) + (10*150 + 30) + (20*100 + 0) = 1000 + 1530 + 2000 = 4530
    assert cost_basis == pytest.approx(4530.0, abs=0.01)


def test_cost_basis_delivery_inbound_with_fees() -> None:
    """Test cost basis for DELIVERY_INBOUND transactions with fees (e.g., transfer fees)."""
    accounts = pd.DataFrame([
        ['Account 1', AccountType.SECURITIES.value, None, False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'],
       index=['acc-1'])
    accounts.index.name = 'accountId'

    # DELIVERY_INBOUND with transfer fee: amount = 0 (gift), fees = 25, shares = 5
    # purchasePrice = 0 / 5 = 0 per share (no purchase price)
    # costBasis = 0 * 5 + 25 = 25 (only transfer fees)
    transactions = pd.DataFrame([
        [datetime(2021, 3, 10), 'acc-1', 'sec-1', TransactionType.DELIVERY_INBOUND.value, 0.0, 5.0, AccountType.SECURITIES.value, 'EUR', 0.0, 25.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    transactions = transactions.set_index(['date', 'accountId', 'securityId'])

    portfolio = Portfolio(accounts=accounts, transactions=transactions, securities=None, prices=None)
    cost_basis = calculate_cost_basis_by_security(portfolio.securities_account_transactions.pipe(filter_by_security, security_id='sec-1')).sum()

    # Total cost basis: (5 shares * 0) + 25 fees = 25
    assert cost_basis == pytest.approx(25.0, abs=0.01)


def _transactions(*rows: tuple[datetime, TransactionType, float, float, float]) -> pd.DataFrame:
    return pd.DataFrame([
        [date, 'acc-1', 'sec-1', transaction_type.value, amount, shares, AccountType.SECURITIES.value, 'EUR', 0.0, fees]
        for date, transaction_type, amount, shares, fees in rows
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])


def test_sale_across_fractional_lots_of_a_savings_plan() -> None:
    transactions = _transactions(
        (datetime(2020, 1, 15), TransactionType.BUY, 50.0, 0.5, 1.0),
        (datetime(2020, 2, 15), TransactionType.BUY, 60.0, 0.5, 1.0),
        (datetime(2020, 3, 15), TransactionType.SELL, 100.0, 0.75, 0.0),
    )

    # a quarter share at 120 with half of the fees of its lot remains
    assert calculate_cost_basis_by_security(transactions).to_dict() == {'sec-1': pytest.approx(30.5)}


def test_smallest_lots_remain_after_a_partial_sale() -> None:
    transactions = _transactions(
        (datetime(2020, 1, 15), TransactionType.BUY, 5.0, 0.00005, 0.0),  # e.g. a savings plan of a coin
        (datetime(2020, 2, 15), TransactionType.BUY, 5.0, 0.00005, 0.0),
        (datetime(2020, 3, 15), TransactionType.SELL, 5.0, 0.00005, 0.0),
    )

    assert get_remaining_lots_after_fifo_matching(transactions)['shares'].tolist() == [0.00005]


@pytest.mark.parametrize('purchases, sale', [
    ((0.1, 0.2), 0.3),
    ((*(round(5.1 + 0.7 * month, 6) for month in range(24)), 0.008163), 315.608163),  # a savings plan and a small last lot
    ((35161957.80, 49548160.29, 22032855.13, 35518416.64, 50652131.56, 54706856.90), 247620378.32),  # e.g. of a coin worth a fraction of a cent
])
def test_lots_sold_completely_do_not_remain_despite_float_residue(purchases: tuple[float, ...], sale: float) -> None:
    transactions = _transactions(
        *((datetime(2020, 1, 15) + timedelta(days=number), TransactionType.BUY, 10.0, shares, 0.0) for number, shares in enumerate(purchases)),
        (datetime(2021, 1, 15), TransactionType.SELL, 30.0, sale, 0.0),
    )

    assert get_remaining_lots_after_fifo_matching(transactions).empty


def test_sale_exceeding_the_purchases_by_a_fractional_share_is_warned_about(caplog: LogCaptureFixture) -> None:
    transactions = _transactions(
        (datetime(2020, 1, 15), TransactionType.BUY, 50.0, 0.5, 0.0),
        (datetime(2020, 3, 15), TransactionType.SELL, 100.0, 1.0, 0.0),
    )

    with caplog.at_level(logging.WARNING):
        assert get_remaining_lots_after_fifo_matching(transactions).empty

    assert 'Sale/transfer of 0.50000000 shares' in caplog.text


def test_partial_sale_of_a_lot_takes_its_share_of_the_fees() -> None:
    transactions = _transactions((datetime(2020, 1, 15), TransactionType.BUY, 1000.0, 10.0, 20.0))

    lot = fifo_sell(transactions, SellContext(datetime(2022, 6, 1), 150.0, 25.0), shares_to_sell=5.0).iloc[0]

    assert lot['fees'] == pytest.approx(10.0)
    assert lot['costBasis'] == pytest.approx(510.0)
    assert lot['capitalGain'] == pytest.approx(240.0)
    assert lot['totalTax'] == pytest.approx(60.0)


def test_sale_order_with_a_net_loss_is_not_taxed() -> None:
    transactions = _transactions(
        (datetime(2020, 1, 15), TransactionType.BUY, 5000.0, 50.0, 0.0),
        (datetime(2020, 2, 15), TransactionType.BUY, 10000.0, 50.0, 0.0),
    )

    lots = fifo_sell(transactions, SellContext(datetime(2022, 6, 1), 140.0, 25.0), shares_to_sell=100.0)

    assert lots['capitalGain'].tolist() == pytest.approx([2000.0, -3000.0])
    assert lots['taxableGain'].tolist() == [0.0, 0.0]
    assert lots['totalTax'].tolist() == [0.0, 0.0]


def test_gain_of_less_than_one_euro_is_taxed() -> None:
    transactions = _transactions((datetime(2020, 1, 15), TransactionType.BUY, 100.0, 1.0, 0.0))

    lot = fifo_sell(transactions, SellContext(datetime(2022, 6, 1), 100.8, 25.0), shares_to_sell=1.0).iloc[0]

    assert lot['taxableGain'] == pytest.approx(0.8)
    assert lot['totalTax'] == pytest.approx(0.2)


def test_lots_are_taxed_on_their_gain_less_deemed_income_and_exemption() -> None:
    transactions = _transactions(
        (datetime(2020, 1, 15), TransactionType.BUY, 10000.0, 100.0, 0.0),
        (datetime(2020, 1, 16), TransactionType.BUY, 20000.0, 100.0, 0.0),
    )
    deemed_income = TaxPaidSchema.validate(pd.DataFrame(
        {'deemed_income': [1.0, 1.0]}, index=pd.MultiIndex.from_tuples([(2020, 'sec-1'), (2021, 'sec-1')], names=['year', 'security_id'])
    ))

    lots = enrich_fifo_lots(transactions, SellContext(datetime(2022, 6, 1), 150.0, 25.0, exempt_rate=30.0, tax_csv_data=deemed_income))

    assert lots['capitalGain'].tolist() == pytest.approx([5000.0, -5000.0])
    assert lots['deemedIncome'].tolist() == pytest.approx([200.0, 200.0])
    assert lots['taxableGain'].tolist() == pytest.approx([(5000.0 - 200.0) * 0.7, 0.0])
    assert lots['totalTax'].tolist() == pytest.approx([840.0, 0.0])
    assert lots['netProceeds'].tolist() == pytest.approx([15000.0 - 840.0, 15000.0])


def _dollar_lots() -> pd.DataFrame:
    """10 shares bought for 100 USD each plus 10 USD fees, worth 150 USD each."""
    transactions = _transactions((datetime(2020, 1, 15), TransactionType.BUY, -1000.0, 10.0, 10.0)).assign(currency='USD')
    return enrich_fifo_lots(Portfolio(transactions=transactions).securities_account_transactions, SellContext(datetime(2025, 1, 1), 150.0, 25.0, 0.0))


def _dollar_rates() -> pd.DataFrame:
    """A euro bought 2 USD at the purchase and buys 1.25 USD at the sale, later 4 USD."""
    return pd.DataFrame([[datetime(2020, 1, 15), 'USD', 2.0], [datetime(2025, 1, 1), 'USD', 1.25], [datetime(2025, 6, 2), 'USD', 4.0]], columns=['date', 'currency', 'rate']).set_index(['date', 'currency'])


def test_lots_are_converted_with_the_exchange_rates_of_purchase_and_sale() -> None:
    lot = lots_to_currency(_dollar_lots(), _dollar_rates(), 'EUR', datetime(2025, 1, 1)).iloc[0]

    assert lot['currency'] == 'EUR'
    assert lot['purchasePrice'] == pytest.approx(50.0)
    assert lot['costBasis'] == pytest.approx(505.0)
    assert lot['grossProceeds'] == pytest.approx(1200.0)
    assert lot['capitalGain'] == pytest.approx(695.0)  # 490 USD at the rate of the sale would only be 392
    assert lot['totalTax'] == pytest.approx(695.0 * 0.25)
    assert lot['netProceeds'] == pytest.approx(1200.0 - 695.0 * 0.25)


@pytest.mark.parametrize('currency', ['USD', 'CHF'])
def test_lots_in_the_currency_or_without_an_exchange_rate_stay_as_they_are(currency: str) -> None:
    lots = _dollar_lots()

    pd.testing.assert_frame_equal(lots_to_currency(lots, _dollar_rates(), currency, datetime(2025, 1, 1)), lots)


def test_lots_with_an_exchange_rate_of_the_purchase_only_stay_as_they_are() -> None:
    lots = _dollar_lots().assign(exchangeRate=0.55, accountCurrency='EUR')

    pd.testing.assert_frame_equal(lots_to_currency(lots, ExchangeRateSchema.empty(), 'EUR', datetime(2025, 1, 1)), lots)


def test_lots_keep_the_amount_paid_in_the_currency_of_the_account() -> None:
    """The bank booked the purchase at 0.55 EUR per USD, not at the reference rate of 0.50 of that day."""
    lots = _dollar_lots().assign(exchangeRate=0.55, accountCurrency='EUR')

    in_euro = lots_to_currency(lots, _dollar_rates(), 'EUR', datetime(2025, 1, 1)).iloc[0]
    in_pounds = lots_to_currency(lots, pd.concat([_dollar_rates(), _dollar_rates().rename(index={'USD': 'GBP'})]), 'GBP', datetime(2025, 1, 1)).iloc[0]

    assert in_euro['costBasis'] == pytest.approx(1010.0 * 0.55)
    assert in_euro['grossProceeds'] == pytest.approx(1200.0)
    assert in_pounds['costBasis'] == pytest.approx(1010.0)  # the rate of the bank only tells the euro
