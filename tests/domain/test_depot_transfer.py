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
from datetime import datetime

import pandas as pd
import pytest
from _pytest.logging import LogCaptureFixture

from pp_terminal.commands.simulate_share_sell import prepare_share_sell_df
from pp_terminal.domain.filters import filter_by_security
from pp_terminal.domain.cost_basis import SellContext, calculate_cost_basis_by_security, enrich_fifo_lots
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import AccountType, TransactionType, TaxPaidSchema
from pp_terminal.domain.vap import calculate_vap
from pp_terminal.utils.config import empty_config

TAX_RATE = 26.375
SELL_DATE = datetime(2024, 12, 31)

# transferTargetAccount carries Portfolio Performance's authoritative cross-entry link: the destination
# securities account of a TRANSFER_OUT. It is None for every other transaction type, and rows may omit it.
_TRANSACTION_COLUMNS = ['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees', 'transferTargetAccount']


def build_portfolio(
    transaction_rows: list[list[object]],
    securities: pd.DataFrame | None = None,
    prices: pd.DataFrame | None = None,
) -> Portfolio:
    """Two-depot portfolio for depot transfer scenarios (defaults to a single priced security 'sec1')."""
    accounts = pd.DataFrame([
        ['Depot 1', AccountType.SECURITIES.value, None, False, 'EUR'],
        ['Depot 2', AccountType.SECURITIES.value, None, False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'], index=['depot1', 'depot2'])
    accounts.index.name = 'accountId'

    if securities is None:
        securities = pd.DataFrame([
            ['Test ETF', 'IE00B4L5Y983', 'EUR'],
        ], columns=['name', 'wkn', 'currency'], index=['sec1'])
        securities.index.name = 'securityId'

    if prices is None:
        prices = pd.DataFrame([
            [SELL_DATE, 'sec1', 160.0],
        ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    rows = [[*row, *[None] * (len(_TRANSACTION_COLUMNS) - len(row))] for row in transaction_rows]
    transactions = pd.DataFrame(rows, columns=_TRANSACTION_COLUMNS)
    transactions = transactions.set_index(['date', 'accountId', 'securityId'])

    portfolio = Portfolio(accounts, transactions, securities, prices)
    portfolio.base_currency = 'EUR'
    return portfolio


def remaining_lots(portfolio: Portfolio) -> pd.DataFrame:
    lots = enrich_fifo_lots(portfolio.securities_account_transactions, SellContext(SELL_DATE, 160.0, TAX_RATE))
    return lots.reset_index().sort_values(['date', 'accountId'])


def test_full_transfer_preserves_cost_basis() -> None:
    """A depot transfer must move the lot to the destination account with unchanged acquisition data."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 10.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    assert calculate_cost_basis_by_security(portfolio.securities_account_transactions).sum() == pytest.approx(1010.0)  # 10 x 100 + 10 fees

    lots = remaining_lots(portfolio)
    assert len(lots) == 1
    assert lots.iloc[0]['accountId'] == 'depot2'
    assert lots.iloc[0]['date'] == datetime(2020, 1, 15)  # original acquisition date preserved
    assert lots.iloc[0]['shares'] == pytest.approx(10.0)
    assert lots.iloc[0]['purchasePrice'] == pytest.approx(100.0)
    assert lots.iloc[0]['fees'] == pytest.approx(10.0)


def test_transfer_of_whole_shares_moves_the_fractional_lots_of_a_savings_plan() -> None:
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -50.0, 0.5, AccountType.SECURITIES.value, 'EUR', 0.0, 1.0, None],
        [datetime(2020, 2, 15), 'depot1', 'sec1', TransactionType.BUY.value, -60.0, 0.5, AccountType.SECURITIES.value, 'EUR', 0.0, 1.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 1.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 1.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    assert remaining_lots(portfolio)[['accountId', 'shares', 'purchasePrice', 'fees']].to_dict('records') == [
        {'accountId': 'depot2', 'shares': 0.5, 'purchasePrice': 100.0, 'fees': 1.0},
        {'accountId': 'depot2', 'shares': 0.5, 'purchasePrice': 120.0, 'fees': 1.0},
    ]


def test_transfer_pairs_via_cross_entry_regardless_of_leg_dates() -> None:
    """Pairing uses the authoritative cross-entry link, so transfer legs booked on different days still pair."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2022, 12, 30), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 2), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    assert calculate_cost_basis_by_security(portfolio.securities_account_transactions).sum() == pytest.approx(1000.0)

    lots = remaining_lots(portfolio)
    assert len(lots) == 1
    assert lots.iloc[0]['accountId'] == 'depot2'
    assert lots.iloc[0]['purchasePrice'] == pytest.approx(100.0)


def test_partial_transfer_splits_lot_and_prorates_fees() -> None:
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 10.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 4.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 4.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    lots = remaining_lots(portfolio).set_index('accountId')
    assert len(lots) == 2
    assert lots.loc['depot1', 'shares'] == pytest.approx(6.0)
    assert lots.loc['depot1', 'fees'] == pytest.approx(6.0)
    assert lots.loc['depot2', 'shares'] == pytest.approx(4.0)
    assert lots.loc['depot2', 'fees'] == pytest.approx(4.0)
    assert lots.loc['depot1', 'purchasePrice'] == pytest.approx(100.0)
    assert lots.loc['depot2', 'purchasePrice'] == pytest.approx(100.0)

    assert calculate_cost_basis_by_security(portfolio.securities_account_transactions).sum() == pytest.approx(1010.0)


def test_sell_after_transfer_consumes_transferred_lot_first() -> None:
    """FIFO in the destination depot must consume by original acquisition date, not by lot arrival order."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 5, 1), 'depot2', 'sec1', TransactionType.BUY.value, -2000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2024, 1, 10), 'depot2', 'sec1', TransactionType.SELL.value, 2500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    lots = remaining_lots(portfolio)
    assert len(lots) == 1
    assert lots.iloc[0]['date'] == datetime(2023, 5, 1)  # the transferred 2020 lot was consumed first
    assert lots.iloc[0]['purchasePrice'] == pytest.approx(200.0)
    assert lots.iloc[0]['shares'] == pytest.approx(10.0)


def test_transfer_comes_before_a_sale_of_the_same_time() -> None:
    """The fraction left behind by a transfer of whole shares is sold from the youngest lot, as in Portfolio Performance."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2021, 3, 1), 'depot1', 'sec1', TransactionType.BUY.value, -1470.0, 10.5, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.SELL.value, 80.0, 0.5, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 20.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 20.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    lots = remaining_lots(portfolio)

    assert lots['accountId'].tolist() == ['depot2', 'depot2']
    assert lots['purchasePrice'].tolist() == pytest.approx([100.0, 140.0])
    assert lots['shares'].tolist() == pytest.approx([10.0, 10.0])


def test_purchases_of_the_same_time_are_sold_in_the_order_they_are_booked() -> None:
    """Portfolio Performance stores a booking without a time at 00:00, so the purchases of a day often share their timestamp."""
    purchases: list[list[object]] = [[datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -(100.0 + number), 1.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None]
                 for number in range(40)]  # an unstable sort only mixes up more than 16 rows
    portfolio = build_portfolio([
        *purchases,
        [datetime(2024, 1, 10), 'depot1', 'sec1', TransactionType.SELL.value, 3000.0, 15.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    assert remaining_lots(portfolio)['purchasePrice'].tolist() == pytest.approx([100.0 + number for number in range(15, 40)])


def test_transfers_of_the_same_time_move_the_lots_in_the_order_they_are_booked() -> None:
    purchases: list[list[object]] = [[datetime(2020, 1, 1 + number), 'depot1', 'sec1', TransactionType.BUY.value, -(100.0 + number), 1.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None]
                 for number in range(30)]  # an unstable sort only mixes up more than 16 rows
    transfers: list[list[object]] = [[datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 1.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, f'target{number:02}']
                 for number in range(30)]

    lots = remaining_lots(build_portfolio([*purchases, *transfers]))

    assert lots['accountId'].tolist() == [f'target{number:02}' for number in range(30)]


def test_sell_in_source_account_after_transfer() -> None:
    """After the oldest lot moved away, sells in the source account consume its remaining lots."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2021, 3, 1), 'depot1', 'sec1', TransactionType.BUY.value, -1400.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2024, 1, 10), 'depot1', 'sec1', TransactionType.SELL.value, 800.0, 5.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    lots = remaining_lots(portfolio).set_index('accountId')
    assert len(lots) == 2
    assert lots.loc['depot2', 'purchasePrice'] == pytest.approx(100.0)  # transferred 2020 lot untouched
    assert lots.loc['depot2', 'shares'] == pytest.approx(10.0)
    assert lots.loc['depot1', 'purchasePrice'] == pytest.approx(140.0)
    assert lots.loc['depot1', 'shares'] == pytest.approx(5.0)


def test_fifo_matching_is_scoped_per_security_within_an_account() -> None:
    """A sell (or transfer) must consume only lots of its own security: another security's older lot in
    the same account must never be matched against it."""
    securities = pd.DataFrame(
        [['ETF One', 'IE00B4L5Y983', 'EUR'], ['ETF Two', 'IE00B4L5YC18', 'EUR']],
        columns=['name', 'wkn', 'currency'], index=['sec1', 'sec2'])
    securities.index.name = 'securityId'
    prices = pd.DataFrame(
        [[SELL_DATE, 'sec1', 160.0], [SELL_DATE, 'sec2', 600.0]],
        columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2022, 1, 15), 'depot1', 'sec2', TransactionType.BUY.value, -5000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2024, 1, 10), 'depot1', 'sec2', TransactionType.SELL.value, 6000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ], securities=securities, prices=prices)

    lots = remaining_lots(portfolio)
    # the sec2 sell consumes sec2's own lot; sec1's older 100-lot stays untouched
    assert set(lots['securityId']) == {'sec1'}
    assert lots['shares'].sum() == pytest.approx(10.0)
    assert lots.iloc[0]['purchasePrice'] == pytest.approx(100.0)


def test_cost_basis_by_security_equals_the_one_of_each_security_alone() -> None:
    securities = pd.DataFrame(
        [['ETF One', 'IE00B4L5Y983', 'EUR'], ['ETF Two', 'IE00B4L5YC18', 'EUR'], ['ETF Three', 'IE00B4L5YX21', 'EUR']],
        columns=['name', 'wkn', 'currency'], index=['sec1', 'sec2', 'sec3'])
    securities.index.name = 'securityId'

    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 10.0, None],
        [datetime(2021, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2022, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 15.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2022, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 15.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.SELL.value, 1200.0, 12.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2020, 6, 15), 'depot1', 'sec2', TransactionType.BUY.value, -5000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2020, 7, 15), 'depot2', 'sec2', TransactionType.DELIVERY_INBOUND.value, -600.0, 2.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2024, 1, 10), 'depot1', 'sec2', TransactionType.SELL.value, 3000.0, 4.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2020, 2, 15), 'depot1', 'sec3', TransactionType.BUY.value, -800.0, 8.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 2, 15), 'depot1', 'sec3', TransactionType.SELL.value, 900.0, 8.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ], securities=securities)
    transactions = portfolio.securities_account_transactions

    cost_basis = calculate_cost_basis_by_security(transactions)

    # sec1: the transfer moves the first lot and 5 of the second, the sell in depot2 consumes the first lot and 2 more,
    # depot1 keeps 5 @ 150 (750), depot2 keeps 3 @ 150 (450)
    # sec2: depot1 keeps 6 of 10 @ 500 (3000), depot2 keeps its delivery (600); sec3 is sold off
    assert cost_basis.to_dict() == pytest.approx({'sec1': 1200.0, 'sec2': 3600.0})
    for security_id in securities.index:
        alone = calculate_cost_basis_by_security(transactions.pipe(filter_by_security, security_id=security_id)).sum()
        assert cost_basis.get(security_id, 0.0) == pytest.approx(alone)


def test_cost_basis_by_security_of_no_transactions_is_empty() -> None:
    assert calculate_cost_basis_by_security(build_portfolio([]).securities_account_transactions).empty


def test_same_day_transfers_between_distinct_pairs_do_not_collide() -> None:
    """Two same-day, equal-size transfers of the same security route to their own destinations (no key collision)."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2020, 6, 1), 'depot2', 'sec1', TransactionType.BUY.value, -1500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot1'],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    lots = remaining_lots(portfolio)
    # the heuristic keyed transfers on (date, security, shares), so these two collided and both
    # resolved to the same destination; the cross-entry link routes each to its own depot instead.
    # (Which depot ends with which lot on a same-day swap depends on processing order — a separate concern.)
    assert set(lots['accountId']) == {'depot1', 'depot2'}  # both depots still hold a lot, neither emptied
    assert sorted(lots['purchasePrice']) == pytest.approx([100.0, 150.0])  # both acquisition costs preserved


@pytest.mark.parametrize('target', [None, ''])
def test_transfer_out_without_cross_entry_link_keeps_lots_in_source(target: str | None, caplog: LogCaptureFixture) -> None:
    """A TRANSFER_OUT with no linked destination (corrupt data) keeps the lots in the source account."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, target],
    ])

    with caplog.at_level(logging.WARNING):
        cost_basis = calculate_cost_basis_by_security(portfolio.securities_account_transactions).sum()

    assert cost_basis == pytest.approx(1000.0)  # lot preserved, only account attribution is stale
    assert 'keeping lots in the source account' in caplog.text

    lots = remaining_lots(portfolio)
    assert len(lots) == 1
    assert lots.iloc[0]['accountId'] == 'depot1'
    assert lots.iloc[0]['shares'] == pytest.approx(10.0)


def test_sale_after_a_transfer_without_cross_entry_link_is_still_matched() -> None:
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2024, 1, 10), 'depot1', 'sec1', TransactionType.SELL.value, 600.0, 4.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    assert remaining_lots(portfolio)['shares'].tolist() == pytest.approx([6.0])


def test_transfer_out_of_no_shares_is_a_no_op() -> None:
    """A TRANSFER_OUT booking nothing moves nothing, leaving the source lot untouched."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 0.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
    ])

    lots = remaining_lots(portfolio)

    assert len(lots) == 1
    assert lots.iloc[0]['accountId'] == 'depot1'
    assert lots.iloc[0]['shares'] == pytest.approx(10.0)


def test_share_sell_account_filter_excludes_other_accounts() -> None:
    """simulate share-sell --account-id must not offer lots residing in other accounts."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2021, 3, 1), 'depot2', 'sec1', TransactionType.BUY.value, -700.0, 5.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    result = prepare_share_sell_df(portfolio, empty_config(), SELL_DATE, TAX_RATE, account_id='depot1')

    assert result['shares'].sum() == pytest.approx(10.0)
    assert result['purchasePrice'].iloc[0] == pytest.approx(100.0)


def test_share_sell_account_filter_includes_transferred_lots() -> None:
    """Lots transferred into the requested account belong to it, with cost basis intact."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot2', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot1'],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    result = prepare_share_sell_df(portfolio, empty_config(), SELL_DATE, TAX_RATE, account_id='depot1')

    assert result['shares'].sum() == pytest.approx(10.0)
    assert result['purchasePrice'].iloc[0] == pytest.approx(100.0)


# Regression tests for depot-transfer cost-basis edge cases, including a characterization test that
# pins a deliberate post-refactor behaviour change so any future change to it stays intentional.


def _deemed_income_data(year: int, security_id: str, per_share: float) -> pd.DataFrame:
    """A one-row prepaid-tax (Vorabpauschale) table, as load_prepaid_tax_data would produce."""
    return TaxPaidSchema.validate(pd.DataFrame(
        {'deemed_income': [per_share]},
        index=pd.MultiIndex.from_arrays([[year], [security_id]], names=['year', 'security_id']),
    ))


def test_transfer_merging_same_date_lot_does_not_double_count_deemed_income() -> None:
    """A transfer into an account already holding a same-date lot of the same security yields two lots
    sharing one (date, accountId, securityId) key; deemed income must be attributed per lot, not summed
    across the shared key and broadcast back onto both."""
    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2020, 1, 15), 'depot2', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot1'],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])
    tax_data = _deemed_income_data(2021, 'sec1', 1.0)

    lots = enrich_fifo_lots(portfolio.securities_account_transactions, SellContext(SELL_DATE, 160.0, TAX_RATE, tax_csv_data=tax_data))

    # 20 held shares x 1.0/share deemed income for 2021 = 20.0; the bug reports 40.0.
    assert lots['deemedIncome'].sum() == pytest.approx(20.0)


def test_fixed_shares_selects_globally_oldest_lot_across_accounts() -> None:
    """Characterization test: --shares without --account-id selects lots in global acquisition-date order
    across accounts, not grouped by account as before. Pins the behaviour so a future change is deliberate
    rather than silent."""
    portfolio = build_portfolio([
        [datetime(2022, 6, 1), 'depot1', 'sec1', TransactionType.BUY.value, -1400.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2020, 1, 15), 'depot2', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    result = prepare_share_sell_df(portfolio, empty_config(), SELL_DATE, TAX_RATE, security_id='sec1', shares=5.0)

    assert result.iloc[0]['date'] == datetime(2020, 1, 15)          # depot2's older lot, not depot1's
    assert result.iloc[0]['purchasePrice'] == pytest.approx(100.0)


def test_share_sell_account_filter_ignores_missing_price_of_security_transferred_out() -> None:
    """A security fully transferred out of the requested account has no sellable lots there, so its absent
    price must not abort the simulation of another security still held in that account."""
    securities = pd.DataFrame(
        [['Transferred ETF', 'IE00B4L5Y983', 'EUR'], ['Held ETF', 'IE00B4L5YC18', 'EUR']],
        columns=['name', 'wkn', 'currency'], index=['sec1', 'sec2'])
    securities.index.name = 'securityId'

    prices = pd.DataFrame([[SELL_DATE, 'sec2', 200.0]],  # sec1 deliberately has no price
                          columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    portfolio = build_portfolio([
        [datetime(2020, 1, 15), 'depot1', 'sec1', TransactionType.BUY.value, -1000.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2023, 1, 15), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2023, 1, 15), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2021, 3, 1), 'depot1', 'sec2', TransactionType.BUY.value, -1500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ], securities=securities, prices=prices)

    result = prepare_share_sell_df(portfolio, empty_config(), SELL_DATE, TAX_RATE, account_id='depot1')

    # only sec2 (held & priced in depot1) is offered; sec1's missing price no longer raises InputError
    assert set(result['securityName']) == {'Held ETF'}
    assert result['shares'].sum() == pytest.approx(10.0)


def test_transferred_lot_keeps_purchase_date_for_vap() -> None:
    prices = pd.DataFrame([
        [datetime(2023, 12, 29), 'sec1', 50.0],
        [datetime(2024, 12, 31), 'sec1', 60.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    portfolio = build_portfolio([
        [datetime(2023, 6, 1), 'depot1', 'sec1', TransactionType.BUY.value, -50000.0, 1000.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2024, 6, 3), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 400.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2024, 6, 3), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 400.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ], prices=prices)

    result = calculate_vap(
        PortfolioSnapshot(portfolio, datetime(2024, 1, 2)),
        PortfolioSnapshot(portfolio, datetime(2024, 12, 31)),
        base_rate_percent=2.29,
        tax_rate_percent=TAX_RATE)

    # per share: 50 * 0.7 * 2.29% * 26.375% = 0.2114, the transfer in June is not an acquisition (no pro rata)
    assert result.loc['sec1', 'Depot 1'] == pytest.approx(600 * 0.2114, abs=0.01)
    assert result.loc['sec1', 'Depot 2'] == pytest.approx(400 * 0.2114, abs=0.01)


def _vap_2024_of_transfer(transaction_rows: list[list[object]]) -> pd.DataFrame:
    prices = pd.DataFrame([
        [datetime(2023, 12, 29), 'sec1', 50.0],
        [datetime(2024, 12, 31), 'sec1', 60.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    portfolio = build_portfolio(transaction_rows, prices=prices)

    return calculate_vap(
        PortfolioSnapshot(portfolio, datetime(2024, 1, 2)),
        PortfolioSnapshot(portfolio, datetime(2024, 12, 31)),
        base_rate_percent=2.29,
        tax_rate_percent=TAX_RATE)


def test_transfer_in_without_purchase_is_ignored_with_a_warning_in_vap(caplog: LogCaptureFixture) -> None:
    result = _vap_2024_of_transfer([
        [datetime(2023, 6, 1), 'depot1', 'sec1', TransactionType.BUY.value, -5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2024, 6, 3), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 400.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2024, 6, 3), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 400.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    assert result.loc['sec1', 'Depot 2'] == pytest.approx(100 * 0.2114, abs=0.01)
    assert 'add the missing purchase or inbound delivery' in caplog.text


def test_transfer_of_security_without_any_purchase_warns_in_vap(caplog: LogCaptureFixture) -> None:
    result = _vap_2024_of_transfer([
        [datetime(2024, 6, 3), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 400.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, 'depot2'],
        [datetime(2024, 6, 3), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 400.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    assert result.empty
    assert 'add the missing purchase or inbound delivery' in caplog.text


def test_transfer_without_cross_entry_link_is_not_counted_twice_in_vap() -> None:
    result = _vap_2024_of_transfer([
        [datetime(2023, 6, 1), 'depot1', 'sec1', TransactionType.BUY.value, -50000.0, 1000.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2024, 6, 3), 'depot1', 'sec1', TransactionType.TRANSFER_OUT.value, 0.0, 400.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
        [datetime(2024, 6, 3), 'depot2', 'sec1', TransactionType.TRANSFER_IN.value, 0.0, 400.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0, None],
    ])

    assert result.drop(columns=['wkn', 'name', 'currency']).sum().sum() == pytest.approx(1000 * 0.2114, abs=0.01)
