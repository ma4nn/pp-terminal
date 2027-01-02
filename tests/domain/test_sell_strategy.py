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
from typing import Any

import pandas as pd
import pytest
from pandera.typing import DataFrame

from pp_terminal.domain.cost_basis import SellContext, enrich_fifo_lots, finalize_sell_lots
from pp_terminal.domain.sell_strategy import FixedSharesStrategy, MinTaxStrategy, TargetGrossStrategy, AllocationPreservingStrategy
from pp_terminal.domain.schemas import AccountType, TransactionType, TaxLotSellSchema
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.exceptions import InputError
from tests.conftest import TAX_RATE, account_security


def _make_portfolio(transactions_data: list[Any], accounts_data: list[Any] | None = None, securities_data: list[Any] | None = None) -> Portfolio:
    if accounts_data is None:
        accounts_data = [['Depot1', AccountType.SECURITIES.value, None, False, 'EUR']]
    accounts = pd.DataFrame(
        accounts_data,
        columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'],
        index=[f'acc-{i+1}' for i in range(len(accounts_data))]
    )
    accounts.index.name = 'accountId'

    if securities_data is None:
        securities_data = [['ETF A', 'WKN1', 'EUR']]
    securities = pd.DataFrame(
        securities_data,
        columns=['name', 'wkn', 'currency'],
        index=[f'sec-{i+1}' for i in range(len(securities_data))]
    )
    securities.index.name = 'securityId'

    transactions = pd.DataFrame(
        transactions_data,
        columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees']
    ).set_index(['date', 'accountId', 'securityId'])

    prices = pd.DataFrame(columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    return Portfolio(accounts, transactions, securities, prices)


def _enrich(portfolio: Portfolio, sell_price: float, acc_id: str = 'acc-1', sec_id: str = 'sec-1',
            sell_date: datetime | None = None) -> DataFrame[TaxLotSellSchema]:
    if sell_date is None:
        sell_date = datetime(2025, 1, 1)
    snapshot = PortfolioSnapshot(portfolio, sell_date)
    transactions = snapshot.securities_account_transactions.pipe(
        account_security, account_id=acc_id, security_id=sec_id
    )
    return enrich_fifo_lots(transactions, SellContext(sell_date, sell_price, TAX_RATE))


def _enrich_multi(portfolio: Portfolio, sell_price: float, sell_date: datetime | None = None) -> DataFrame[TaxLotSellSchema]:
    if sell_date is None:
        sell_date = datetime(2025, 1, 1)
    snapshot = PortfolioSnapshot(portfolio, sell_date)
    holdings = snapshot.shares
    all_enriched = []
    for (acc_id, sec_id, _currency), _ in holdings.items():
        transactions = snapshot.securities_account_transactions.pipe(
            account_security, account_id=acc_id, security_id=sec_id
        )
        enriched = enrich_fifo_lots(transactions, SellContext(sell_date, sell_price, TAX_RATE))
        if not enriched.empty:
            all_enriched.append(enriched)
    return pd.concat(all_enriched) if all_enriched else TaxLotSellSchema.empty()


def _sold_shares(result: DataFrame[TaxLotSellSchema]) -> dict[tuple[str, int], float]:
    return {(security_id, date.year): shares for (date, _account_id, security_id), shares in result['shares'].items()}


# --- FixedSharesStrategy ---

class TestFixedSharesStrategy:
    def test_single_lot_partial(self) -> None:
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 10000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=150.0)
        result = FixedSharesStrategy(30.0).select_lots(enriched)
        result = finalize_sell_lots(result)

        assert len(result) == 1
        assert result.iloc[0]['shares'] == pytest.approx(30.0)
        assert result.iloc[0]['grossProceeds'] == pytest.approx(4500.0)

    def test_spanning_multiple_lots(self) -> None:
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 50.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            [datetime(2021, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 7000.0, 50.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=160.0)
        result = FixedSharesStrategy(70.0).select_lots(enriched)
        result = finalize_sell_lots(result)

        assert len(result) == 2
        assert result.iloc[0]['shares'] == pytest.approx(50.0)
        assert result.iloc[1]['shares'] == pytest.approx(20.0)

    def test_exact_match(self) -> None:
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 50.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=160.0)
        result = FixedSharesStrategy(50.0).select_lots(enriched)

        assert len(result) == 1
        assert result.iloc[0]['shares'] == pytest.approx(50.0)

    def test_insufficient_shares_raises(self) -> None:
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 50.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=160.0)

        with pytest.raises(InputError, match="Insufficient shares"):
            FixedSharesStrategy(50.5).select_lots(enriched)


# --- MinTaxStrategy ---

class TestMinTaxStrategy:
    def test_picks_lowest_tax_rate_lot(self) -> None:
        """Given two securities with different gains, picks the one with lower effective tax."""
        portfolio = _make_portfolio(
            transactions_data=[
                # sec-1: bought at 50, sell at 100 -> high gain -> high tax
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                # sec-2: bought at 90, sell at 100 -> low gain -> low tax
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 9000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)

        # Target net small enough to be satisfied by sec-2 alone
        result = MinTaxStrategy(500.0).select_lots(enriched)
        result = finalize_sell_lots(result)

        # Should pick sec-2 (lower tax rate) first
        sec_ids = result.reset_index()['securityId'].unique()
        assert 'sec-2' in sec_ids

    def test_picks_underwater_lot_first(self) -> None:
        """Lots at a loss (0 tax) should be preferred over profitable lots."""
        portfolio = _make_portfolio(
            transactions_data=[
                # sec-1: bought at 50, sell at 100 -> profitable
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                # sec-2: bought at 120, sell at 100 -> loss (0 tax, but positive net proceeds)
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 12000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)

        # sec-2 has 0 tax -> effective rate 0 -> should be picked first
        result = MinTaxStrategy(500.0).select_lots(enriched)
        result = finalize_sell_lots(result)

        sec_ids = result.reset_index()['securityId'].unique().tolist()
        assert sec_ids == ['sec-2']

    def test_respects_fifo_within_group(self) -> None:
        """Within a single (account, security), must consume lots in FIFO order."""
        portfolio = _make_portfolio(
            transactions_data=[
                # Lot 1: bought at 90 -> small gain
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 900.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                # Lot 2: bought at 50 -> large gain (but can't be accessed before lot 1)
                [datetime(2021, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
        )
        enriched = _enrich(portfolio, sell_price=100.0)

        # Need more net than lot 1 provides -> must consume lot 1 first, then lot 2
        lot1_net = enriched.iloc[0]['netProceeds']
        target = lot1_net + 100.0  # force spill into lot 2
        result = MinTaxStrategy(target).select_lots(enriched)

        assert len(result) == 2
        # First lot (FIFO) must be fully consumed
        assert result.iloc[0]['shares'] == pytest.approx(10.0)

    def test_cross_security_selection(self) -> None:
        """MinTaxStrategy selects the best lots across multiple securities."""
        portfolio = _make_portfolio(
            transactions_data=[
                # sec-1: bought at 80 -> moderate gain
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 8000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                # sec-2: bought at 95 -> small gain
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 9500.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)

        # Target large enough to require both securities
        max_net = enriched['netProceeds'].sum()
        result = MinTaxStrategy(max_net - 1.0).select_lots(enriched)
        result = finalize_sell_lots(result)

        sec_ids = result.reset_index()['securityId'].unique()
        assert len(sec_ids) == 2

    def test_partial_lot_for_exact_target(self) -> None:
        """Strategy should partially consume the final lot to hit the target."""
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 10000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=150.0)

        # Target net that requires partial consumption
        full_net = enriched.iloc[0]['netProceeds']
        target = full_net / 2
        result = MinTaxStrategy(target).select_lots(enriched)

        assert len(result) == 1
        assert result.iloc[0]['shares'] < 100.0
        assert result.iloc[0]['shares'] > 0.0

    def test_target_exceeds_max_raises(self) -> None:
        """Should raise InputError with max achievable amount in message."""
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 10000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=150.0)

        with pytest.raises(InputError, match="exceeds maximum achievable"):
            MinTaxStrategy(enriched['netProceeds'].sum() + 0.5).select_lots(enriched)

    def test_draws_lots_without_proceeds_last(self) -> None:
        """Lots without proceeds are drawn last, so they are not sold while other lots can reach the target."""
        portfolio = _make_portfolio(
            transactions_data=[
                # sec-1 sells at price 0 -> grossProceeds = 0
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 10000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        # sec-1 at price 100, sec-2 at price 100
        sell_date = datetime(2025, 1, 1)
        snapshot = PortfolioSnapshot(portfolio, sell_date)
        holdings = snapshot.shares

        all_enriched = []
        for (acc_id, sec_id, _currency), _ in holdings.items():
            transactions = snapshot.securities_account_transactions.pipe(
                account_security, account_id=acc_id, security_id=sec_id
            )
            # sec-1 sell at 0 (nps=0), sec-2 sell at 100 (nps>0)
            sp = 0.0 if sec_id == 'sec-1' else 100.0
            enriched = enrich_fifo_lots(transactions, SellContext(sell_date, sp, TAX_RATE))
            if not enriched.empty:
                all_enriched.append(enriched)

        combined = pd.concat(all_enriched)

        # Only sec-2 has nps > 0
        result = MinTaxStrategy(500.0).select_lots(combined)
        sec_ids = result.reset_index()['securityId'].unique().tolist()
        assert sec_ids == ['sec-2']

    def test_empty_lots_raises(self) -> None:
        with pytest.raises(InputError, match="No lots available"):
            MinTaxStrategy(1000.0).select_lots(TaxLotSellSchema.empty())


# --- TargetGrossStrategy ---

class TestTargetGrossStrategy:
    def test_hits_target_gross(self) -> None:
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=100.0)  # max gross 10000

        result = TargetGrossStrategy(4000.0).select_lots(enriched)
        result = finalize_sell_lots(result)

        assert result['grossProceeds'].sum() == pytest.approx(4000.0, abs=0.5)

    def test_picks_lowest_tax_lot_first(self) -> None:
        """For a fixed gross, the least-taxed security is drawn first to minimize the tax bill."""
        portfolio = _make_portfolio(
            transactions_data=[
                # sec-1: small lot bought at 50, sell at 100 -> high tax ratio, but less tax than all of sec-2
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                # sec-2: bought at 90, sell at 100 -> low tax ratio
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 9000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )

        result = TargetGrossStrategy(500.0).select_lots(_enrich_multi(portfolio, sell_price=100.0))

        assert _sold_shares(result) == pytest.approx({('sec-2', 2020): 5.0})

    def test_next_lot_of_a_holding_is_ranked_by_its_own_tax(self) -> None:
        portfolio = _make_portfolio(
            [_buy(datetime(2020, 1, 1), 1500.0, 10.0, 'sec-1'), _buy(datetime(2021, 1, 1), 500.0, 10.0, 'sec-1'),
             _buy(datetime(2022, 1, 1), 1500.0, 10.0, 'sec-1'), _buy(datetime(2020, 1, 1), 800.0, 10.0, 'sec-2')],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )

        result = TargetGrossStrategy(2500.0).select_lots(_enrich_multi(portfolio, sell_price=100.0))

        # the losing lot of 2020, then the small gain of sec-2 before the large gain of 2021, which blocks the loss of 2022
        assert _sold_shares(result) == pytest.approx({('sec-1', 2020): 10.0, ('sec-2', 2020): 10.0, ('sec-1', 2021): 5.0})

    def test_respects_fifo_within_group(self) -> None:
        """Within a security the oldest lot is consumed first, even when a later lot is cheaper to sell."""
        portfolio = _make_portfolio(
            transactions_data=[
                # Lot 1 (older): bought at 90 -> small gain; Lot 2: bought at 50 -> large gain
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 900.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2021, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
        )
        enriched = _enrich(portfolio, sell_price=100.0)  # each lot holds 1000 gross

        result = TargetGrossStrategy(1500.0).select_lots(enriched)  # spills from lot 1 into lot 2
        result = finalize_sell_lots(result).reset_index().sort_values('date')

        assert len(result) == 2
        assert result.iloc[0]['shares'] == pytest.approx(10.0)      # older lot fully consumed first
        assert result.iloc[1]['shares'] == pytest.approx(5.0)       # then 500 gross of the newer lot

    def test_partial_lot_for_exact_target(self) -> None:
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 10000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=150.0)  # max gross 15000

        result = TargetGrossStrategy(3000.0).select_lots(enriched)  # 20 shares @ 150
        result = finalize_sell_lots(result)

        assert len(result) == 1
        assert result.iloc[0]['shares'] == pytest.approx(20.0)

    def test_target_exceeds_max_raises(self) -> None:
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 10000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=150.0)

        with pytest.raises(InputError, match="exceeds maximum achievable"):
            TargetGrossStrategy(15000.5).select_lots(enriched)

    def test_empty_lots_raises(self) -> None:
        with pytest.raises(InputError, match="No lots available"):
            TargetGrossStrategy(1000.0).select_lots(TaxLotSellSchema.empty())


# --- AllocationPreservingStrategy (security-level, no taxonomy) ---

class TestAllocationPreservingStrategy:
    def test_sells_every_holding(self) -> None:
        """Even a small target must touch every security, never just one."""
        portfolio = _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 9000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)

        result = AllocationPreservingStrategy(500.0).select_lots(enriched)
        sec_ids = set(result.reset_index()['securityId'].unique())
        assert sec_ids == {'sec-1', 'sec-2'}

    def test_preserves_allocation(self) -> None:
        """Two equally-valued securities must be sold in equal share amounts."""
        portfolio = _make_portfolio(
            transactions_data=[
                # sec-1 high gain, sec-2 low gain, but identical current value (100 shares @ 100)
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 9000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)

        result = AllocationPreservingStrategy(5000.0).select_lots(enriched)
        result = finalize_sell_lots(result)

        shares_by_security = result.reset_index().groupby('securityId')['shares'].sum()
        assert shares_by_security['sec-1'] == pytest.approx(shares_by_security['sec-2'])

    def test_preserves_allocation_with_unequal_weights(self) -> None:
        """Selling must shrink every holding by the same fraction, keeping weights intact."""
        portfolio = _make_portfolio(
            transactions_data=[
                # sec-1 current value 30000 (300 @ 100), sec-2 current value 10000 (100 @ 100)
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 15000.0, 300.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 8000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)

        result = AllocationPreservingStrategy(5000.0).select_lots(enriched)
        shares_by_security = result.reset_index().groupby('securityId')['shares'].sum()

        # sec-1 holds 3x the shares of sec-2, so it must sell 3x as many
        assert shares_by_security['sec-1'] == pytest.approx(3 * shares_by_security['sec-2'])

    def test_hits_target_net(self) -> None:
        portfolio = _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 9000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)

        result = AllocationPreservingStrategy(4000.0).select_lots(enriched)
        result = finalize_sell_lots(result)

        assert result['netProceeds'].sum() == pytest.approx(4000.0, abs=0.5)

    def test_respects_fifo_within_security(self) -> None:
        """Within a security the oldest lot is consumed first."""
        portfolio = _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 900.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2021, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 500.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
        )
        enriched = _enrich(portfolio, sell_price=100.0)

        # A target above the first lot's net must fully consume lot 1 before spilling into lot 2
        full_net = enriched['netProceeds'].sum()
        result = AllocationPreservingStrategy(full_net * 0.75).select_lots(enriched)
        result = result.reset_index().sort_values('date')

        assert len(result) == 2
        assert result.iloc[0]['shares'] == pytest.approx(10.0)
        assert 0.0 < result.iloc[1]['shares'] < 10.0

    def test_target_exceeds_max_raises(self) -> None:
        portfolio = _make_portfolio([
            [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 10000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
        ])
        enriched = _enrich(portfolio, sell_price=150.0)

        with pytest.raises(InputError, match="exceeds maximum achievable"):
            AllocationPreservingStrategy(enriched['netProceeds'].sum() + 0.5).select_lots(enriched)

    def test_empty_lots_raises(self) -> None:
        with pytest.raises(InputError, match="No lots available"):
            AllocationPreservingStrategy(1000.0).select_lots(TaxLotSellSchema.empty())


# --- AllocationPreservingStrategy (category-level, with taxonomy) ---

class TestAllocationPreservingStrategyByCategory:
    # Equity class: sec-1 (high gain, high tax) + sec-2 (low gain, low tax), each worth 10000.
    # Bonds class: sec-3 (low gain), worth 10000.
    CATEGORY_MAP = {'sec-1': 'Equity', 'sec-2': 'Equity', 'sec-3': 'Bonds'}

    def _portfolio(self) -> Portfolio:
        return _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 9500.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-3', TransactionType.BUY.value, 9800.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR'], ['Bond C', 'WKN3', 'EUR']],
        )

    def test_consolidates_within_class(self) -> None:
        """A redundant high-tax security in a class is left untouched when the class quota fits the cheaper one."""
        enriched = _enrich_multi(self._portfolio(), sell_price=100.0)

        result = AllocationPreservingStrategy(8000.0, self.CATEGORY_MAP).select_lots(enriched)
        result = finalize_sell_lots(result)

        sec_ids = set(result.reset_index()['securityId'].unique())
        assert sec_ids == {'sec-2', 'sec-3'}  # sec-1 (high tax) consolidated away

    def test_preserves_class_weights(self) -> None:
        """Each class must lose the same fraction of its value, regardless of which security supplies it."""
        enriched = _enrich_multi(self._portfolio(), sell_price=100.0)

        result = AllocationPreservingStrategy(8000.0, self.CATEGORY_MAP).select_lots(enriched)
        result = finalize_sell_lots(result)

        sold = result.reset_index()
        sold['cls'] = sold['securityId'].map(self.CATEGORY_MAP)
        gross_by_class = sold.groupby('cls')['grossProceeds'].sum()
        # Equity class is worth 20000, Bonds class 10000
        assert gross_by_class['Equity'] / 20000 == pytest.approx(gross_by_class['Bonds'] / 10000, abs=1e-3)

    def test_spills_within_class_when_quota_exceeds_cheapest(self) -> None:
        """When a class must give up more than its cheapest security holds, the sale spills into the next."""
        enriched = _enrich_multi(self._portfolio(), sell_price=100.0)

        result = AllocationPreservingStrategy(20000.0, self.CATEGORY_MAP).select_lots(enriched)
        result = finalize_sell_lots(result)

        shares_by_security = result.reset_index().groupby('securityId')['shares'].sum()
        assert shares_by_security['sec-2'] == pytest.approx(100.0)  # cheaper equity fully consumed first
        assert 0.0 < shares_by_security['sec-1'] < 100.0            # then spills into the pricier one


# --- AllocationPreservingStrategy (gross target) ---

class TestAllocationPreservingStrategyGrossTarget:
    # Equity 20000 (sec-1 high gain + sec-2 low gain), Bonds 10000 (sec-3).
    CATEGORY_MAP = {'sec-1': 'Equity', 'sec-2': 'Equity', 'sec-3': 'Bonds'}

    def _enriched(self) -> DataFrame[TaxLotSellSchema]:
        portfolio = _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 9500.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-3', TransactionType.BUY.value, 9800.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR'], ['Bond C', 'WKN3', 'EUR']],
        )
        return _enrich_multi(portfolio, sell_price=100.0)  # each security holds 10000 gross

    def test_hits_requested_gross(self) -> None:
        result = AllocationPreservingStrategy(category_by_security=self.CATEGORY_MAP, target_gross=6000.0).select_lots(self._enriched())
        result = finalize_sell_lots(result)

        assert result['grossProceeds'].sum() == pytest.approx(6000.0, abs=1.0)

    def test_preserves_class_weights(self) -> None:
        """Each class sheds the same fraction of its gross value, regardless of which security supplies it."""
        result = AllocationPreservingStrategy(category_by_security=self.CATEGORY_MAP, target_gross=6000.0).select_lots(self._enriched())
        result = finalize_sell_lots(result)

        sold = result.reset_index()
        sold['cls'] = sold['securityId'].map(self.CATEGORY_MAP)
        gross_by_class = sold.groupby('cls')['grossProceeds'].sum()
        # Equity class is worth 20000, Bonds 10000
        assert gross_by_class['Equity'] / 20000 == pytest.approx(gross_by_class['Bonds'] / 10000, abs=1e-3)

    def test_min_amount_excludes_small_class(self) -> None:
        # Equity 20000 (sec-1), Cash 500 (sec-2): a 200 floor drops the Cash quota once it falls below it.
        portfolio = _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 10000.0, 200.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 490.0, 5.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['Cash D', 'WKN2', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)

        strategy = AllocationPreservingStrategy(category_by_security={'sec-1': 'Equity', 'sec-2': 'Cash'}, min_amount=200.0, target_gross=4000.0)
        result = finalize_sell_lots(strategy.select_lots(enriched))

        assert 'sec-2' not in set(result.reset_index()['securityId'])  # tiny Cash class dropped under the floor
        assert strategy.excluded_groups == ['Cash']
        assert result['grossProceeds'].sum() == pytest.approx(4000.0, abs=1.0)  # target still met by Equity

    def test_target_exceeds_max_raises(self) -> None:
        with pytest.raises(InputError, match="exceeds maximum achievable"):
            AllocationPreservingStrategy(category_by_security=self.CATEGORY_MAP, target_gross=999999.0).select_lots(self._enriched())

    def test_requires_exactly_one_target(self) -> None:
        with pytest.raises(InputError, match="exactly one"):
            AllocationPreservingStrategy()
        with pytest.raises(InputError, match="exactly one"):
            AllocationPreservingStrategy(target_net=1000.0, target_gross=1000.0)


# --- AllocationPreservingStrategy (--min-amount) ---

class TestAllocationPreservingStrategyMinAmount:
    # Equity 20000 (sec-1+sec-2), Bonds 10000 (sec-3), Cash 500 (sec-4, tiny)
    CATEGORY_MAP = {'sec-1': 'Equity', 'sec-2': 'Equity', 'sec-3': 'Bonds', 'sec-4': 'Cash'}

    def _enriched(self) -> DataFrame[TaxLotSellSchema]:
        portfolio = _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 5000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 9500.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-3', TransactionType.BUY.value, 9800.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-4', TransactionType.BUY.value, 490.0, 5.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR'], ['Bond C', 'WKN3', 'EUR'], ['Cash D', 'WKN4', 'EUR']],
        )
        return _enrich_multi(portfolio, sell_price=100.0)

    def test_skips_small_class_and_still_hits_target(self) -> None:
        enriched = self._enriched()

        strategy = AllocationPreservingStrategy(5000.0, self.CATEGORY_MAP, min_amount=200.0)
        result = finalize_sell_lots(strategy.select_lots(enriched))

        sec_ids = set(result.reset_index()['securityId'].unique())
        assert 'sec-4' not in sec_ids  # tiny Cash class (quota well below 200) is left unsold
        assert strategy.excluded_groups == ['Cash']  # and it is reported to the caller
        assert result['netProceeds'].sum() == pytest.approx(5000.0, abs=1.0)  # target still met by the rest

    def test_cascade_excludes_multiple_classes(self) -> None:
        # Equity 100000 (sec-1), Bonds 1000 (sec-2), Cash 900 (sec-3): a low target keeps both
        # small classes' quotas under the minimum even after excluding one, so the loop excludes both.
        portfolio = _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 50000.0, 1000.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 950.0, 10.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-3', TransactionType.BUY.value, 882.0, 9.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['Bond B', 'WKN2', 'EUR'], ['Cash C', 'WKN3', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)

        strategy = AllocationPreservingStrategy(2000.0, {'sec-1': 'Equity', 'sec-2': 'Bonds', 'sec-3': 'Cash'}, min_amount=500.0)
        result = finalize_sell_lots(strategy.select_lots(enriched))

        assert strategy.excluded_groups == ['Cash', 'Bonds']  # smallest first, across two loop iterations
        assert set(result.reset_index()['securityId'].unique()) == {'sec-1'}
        assert result['netProceeds'].sum() == pytest.approx(2000.0, abs=1.0)

    def test_no_exclusion_when_all_classes_clear_the_minimum(self) -> None:
        enriched = self._enriched()

        strategy = AllocationPreservingStrategy(5000.0, self.CATEGORY_MAP, min_amount=10.0)
        result = strategy.select_lots(enriched)

        sec_ids = set(result.reset_index()['securityId'].unique())
        assert 'sec-4' in sec_ids  # Cash quota clears a 10.0 minimum, so it is still sold
        assert not strategy.excluded_groups

    def test_infeasible_target_raises(self) -> None:
        enriched = self._enriched()
        max_net = enriched['netProceeds'].sum()

        # reaching (almost) the maximum needs the Cash class, but a 1000 minimum excludes it
        with pytest.raises(InputError, match="requires selling amounts below"):
            AllocationPreservingStrategy(max_net - 10.0, self.CATEGORY_MAP, min_amount=1000.0).select_lots(enriched)


class TestAllocationPreservingStrategyPerOrderFloor:
    # Equity = sec-1 (big, low tax) + sec-2 (tiny, 300 gross); Bonds = sec-3 (big).
    CATEGORY_MAP = {'sec-1': 'Equity', 'sec-2': 'Equity', 'sec-3': 'Bonds'}

    def _enriched(self) -> DataFrame[TaxLotSellSchema]:
        portfolio = _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 9000.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 150.0, 3.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-3', TransactionType.BUY.value, 9800.0, 100.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR'], ['Bond C', 'WKN3', 'EUR']],
        )
        return _enrich_multi(portfolio, sell_price=100.0)  # sec-2 holds only 300 gross

    @staticmethod
    def _gross_per_order(result: DataFrame[TaxLotSellSchema]) -> pd.Series:
        sold = finalize_sell_lots(result).reset_index()
        return sold.groupby(['accountId', 'securityId'])['grossProceeds'].sum()

    def test_no_order_falls_below_the_minimum(self) -> None:
        enriched = self._enriched()

        result = AllocationPreservingStrategy(4000.0, self.CATEGORY_MAP, min_amount=1000.0).select_lots(enriched)

        assert (self._gross_per_order(result) >= 1000.0 - 0.01).all()  # every placed order clears the floor

    def test_tiny_holding_left_unsold_but_class_weight_preserved(self) -> None:
        enriched = self._enriched()

        strategy = AllocationPreservingStrategy(4000.0, self.CATEGORY_MAP, min_amount=1000.0)
        result = finalize_sell_lots(strategy.select_lots(enriched))

        sold = result.reset_index()
        assert 'sec-2' not in set(sold['securityId'])  # tiny holding (300 < 1000) never forms an order
        sold['cls'] = sold['securityId'].map(self.CATEGORY_MAP)
        gross_by_class = sold.groupby('cls')['grossProceeds'].sum()
        # Equity is worth 10300 (10000 + 300), Bonds 10000; each still sheds the same fraction
        assert gross_by_class['Equity'] / 10300 == pytest.approx(gross_by_class['Bonds'] / 10000, abs=1e-3)

    def test_donor_shift_keeps_both_orders_above_floor(self) -> None:
        """When a class needs two securities and the marginal would be a sliver, the split still clears the floor."""
        portfolio = _make_portfolio(
            transactions_data=[
                # Equity spread over two mid-sized securities so the class quota must use both
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 1900.0, 20.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 580.0, 6.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        enriched = _enrich_multi(portfolio, sell_price=100.0)  # caps: sec-1 2000, sec-2 600

        # single Equity class, target forces the quota above sec-1's 2000 cap -> sec-2 is the marginal,
        # whose naive slice (~28) is below 500; the donor shift must lift it rather than drop it
        strategy = AllocationPreservingStrategy(2000.0, {'sec-1': 'Equity', 'sec-2': 'Equity'}, min_amount=500.0)
        result = finalize_sell_lots(strategy.select_lots(enriched))

        gross = result.reset_index().groupby('securityId')['grossProceeds'].sum()
        assert set(gross.index) == {'sec-1', 'sec-2'}       # marginal kept as a valid order, not dropped
        assert (gross >= 500.0 - 0.01).all()                # both orders clear the floor
        assert result['netProceeds'].sum() == pytest.approx(2000.0, abs=1.0)  # target still met exactly


    @staticmethod
    def _select_of_one_class(purchases: list[list[Any]], target_gross: float, min_amount: float) -> DataFrame[TaxLotSellSchema]:
        portfolio = _make_portfolio(purchases, securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR'], ['ETF C', 'WKN3', 'EUR']])
        strategy = AllocationPreservingStrategy(category_by_security=dict.fromkeys(('sec-1', 'sec-2', 'sec-3'), 'Equity'),
                                                min_amount=min_amount, target_gross=target_gross)

        return strategy.select_lots(_enrich_multi(portfolio, sell_price=100.0))

    def test_order_with_the_lower_tax_ratio_is_placed_first(self) -> None:
        result = self._select_of_one_class([_buy(datetime(2020, 1, 1), 150.0, 3.0, 'sec-1'), _buy(datetime(2020, 1, 1), 800.0, 10.0, 'sec-2')], 1000.0, 200.0)

        # sec-2 is taxed on 200 of 1000, sec-1 on 150 of 300
        assert _sold_shares(result) == pytest.approx({('sec-2', 2020): 10.0})

    def test_order_spanning_several_lots_is_ranked_by_their_netted_tax(self) -> None:
        result = self._select_of_one_class([_buy(datetime(2020, 1, 1), 250.0, 5.0, 'sec-1'), _buy(datetime(2021, 1, 1), 750.0, 5.0, 'sec-1'),
                                            _buy(datetime(2020, 1, 1), 900.0, 10.0, 'sec-2')], 1000.0, 100.0)

        # the loss of 2021 offsets the gain of 2020, so selling sec-1 is tax-free
        assert _sold_shares(result) == pytest.approx({('sec-1', 2020): 5.0, ('sec-1', 2021): 5.0})

    def test_larger_holding_is_preferred_among_orders_of_the_same_tax_ratio(self) -> None:
        result = self._select_of_one_class([_buy(datetime(2020, 1, 1), 300.0, 3.0, 'sec-1'), _buy(datetime(2020, 1, 1), 1000.0, 10.0, 'sec-2')], 300.0, 100.0)

        assert _sold_shares(result) == pytest.approx({('sec-2', 2020): 3.0})

    def test_order_is_filled_from_its_lots_oldest_first(self) -> None:
        result = self._select_of_one_class([_buy(datetime(2020, 1, 1), 300.0, 3.0, 'sec-1'), _buy(datetime(2021, 1, 1), 300.0, 3.0, 'sec-1'),
                                            _buy(datetime(2022, 1, 1), 300.0, 3.0, 'sec-1')], 450.0, 100.0)

        assert _sold_shares(result) == pytest.approx({('sec-1', 2020): 3.0, ('sec-1', 2021): 1.5})

    def test_sliver_order_is_raised_to_the_minimum_at_the_expense_of_the_largest_orders(self) -> None:
        result = self._select_of_one_class([_buy(datetime(2020, 1, 1), 800.0, 8.0, 'sec-1'), _buy(datetime(2020, 1, 1), 700.0, 7.0, 'sec-2'),
                                            _buy(datetime(2020, 1, 1), 600.0, 6.0, 'sec-3')], 1600.0, 500.0)

        # 800 + 700 + 100: the sliver of 100 takes 300 from the largest order and 100 from the next
        assert _sold_shares(result) == pytest.approx({('sec-1', 2020): 5.0, ('sec-2', 2020): 6.0, ('sec-3', 2020): 5.0})

    def test_holding_worth_exactly_the_minimum_is_sold(self) -> None:
        result = self._select_of_one_class([_buy(datetime(2020, 1, 1), 300.0, 3.0, 'sec-1')], 300.0, 300.0)

        assert _sold_shares(result) == pytest.approx({('sec-1', 2020): 3.0})

    def test_holding_worth_slightly_less_than_the_minimum_is_not_sold(self) -> None:
        result = self._select_of_one_class([_buy(datetime(2020, 1, 1), 299.5, 2.995, 'sec-1'), _buy(datetime(2020, 1, 1), 800.0, 10.0, 'sec-2')], 400.0, 300.0)

        assert _sold_shares(result) == pytest.approx({('sec-2', 2020): 4.0})  # although sec-1 is tax-free

    def test_class_of_holdings_worth_slightly_less_than_the_minimum_cannot_be_sold(self) -> None:
        with pytest.raises(InputError, match='requires selling amounts below'):
            self._select_of_one_class([_buy(datetime(2020, 1, 1), 299.5, 2.995, 'sec-1'), _buy(datetime(2020, 1, 1), 299.5, 2.995, 'sec-2')], 500.0, 300.0)

    @pytest.mark.parametrize('target_gross, excluded, expected', [
        (301.0, ['sec-1'], {('sec-2', 2020): 3.01}),
        (599.0, ['sec-1'], {('sec-2', 2020): 5.99}),
        (600.0, [], {('sec-1', 2020): 3.0, ('sec-2', 2020): 3.0}),
    ])
    def test_class_whose_quota_is_below_the_minimum_is_covered_by_the_other(self, target_gross: float, excluded: list[str], expected: dict[tuple[str, int], float]) -> None:
        result, strategy = self._select_of_two_classes(target_gross, min_amount=300.0)

        assert strategy.excluded_groups == excluded
        assert _sold_shares(result) == pytest.approx(expected, abs=0.001)

    def test_class_needed_for_the_target_is_raised_to_the_minimum(self) -> None:
        result, strategy = self._select_of_two_classes(1100.0, min_amount=600.0)

        assert not strategy.excluded_groups
        assert _sold_shares(result) == pytest.approx({('sec-1', 2020): 6.0, ('sec-2', 2020): 6.0}, abs=0.001)

    @pytest.mark.parametrize('holdings, classes, target_gross, min_amount, expected', [
        ((800.0, 400.0, 400.0, 800.0), 'AAAB', 1300.0, 500.0, {'sec-1': 800.0, 'sec-4': 500.0}),  # the others only reach 800 in valid orders
        ((2000.0, 1000.0, 1000.0, 1000.0), 'ABBB', 2050.0, 1000.0, {'sec-1': 1050.0, 'sec-2': 1000.0}),  # the others only reach 2000 or 3000
    ])
    def test_class_is_kept_if_the_others_miss_the_target_without_it(  # pylint: disable=too-many-arguments,too-many-positional-arguments
            self, holdings: tuple[float, ...], classes: str, target_gross: float, min_amount: float, expected: dict[str, float]) -> None:
        security_ids = [f'sec-{number + 1}' for number in range(len(holdings))]
        portfolio = _make_portfolio([_buy(datetime(2020, 1, 1), value, value / 100, security_id) for value, security_id in zip(holdings, security_ids)],
                                    securities_data=[[security_id, security_id, 'EUR'] for security_id in security_ids])
        strategy = AllocationPreservingStrategy(category_by_security=dict(zip(security_ids, classes)), min_amount=min_amount, target_gross=target_gross)

        result = strategy.select_lots(_enrich_multi(portfolio, sell_price=100.0))

        assert not strategy.excluded_groups
        assert self._gross_per_order(result).droplevel('accountId').to_dict() == pytest.approx(expected, abs=0.1)

    def test_class_is_left_out_for_a_net_target_too(self) -> None:
        portfolio = _make_portfolio([_buy(datetime(2020, 1, 1), 500.0, 10.0, 'sec-1'), _buy(datetime(2020, 1, 1), 500.0, 10.0, 'sec-2')],
                                    securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']])
        strategy = AllocationPreservingStrategy(301.0, min_amount=300.0)

        result = finalize_sell_lots(strategy.select_lots(_enrich_multi(portfolio, sell_price=100.0)))

        assert strategy.excluded_groups == ['sec-1']
        assert result['netProceeds'].sum() == pytest.approx(301.0, abs=0.01)

    @staticmethod
    def _select_of_two_classes(target_gross: float, min_amount: float) -> tuple[DataFrame[TaxLotSellSchema], AllocationPreservingStrategy]:
        portfolio = _make_portfolio([_buy(datetime(2020, 1, 1), 1000.0, 10.0, 'sec-1'), _buy(datetime(2020, 1, 1), 1000.0, 10.0, 'sec-2')],
                                    securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']])
        strategy = AllocationPreservingStrategy(min_amount=min_amount, target_gross=target_gross)

        return strategy.select_lots(_enrich_multi(portfolio, sell_price=100.0)), strategy


class TestAllocationPreservingStrategyUnsellableClass:
    # Equity = sec-1 (big). Bonds = sec-2..4, each 300 gross: class total 900 but no holding clears a 500 floor.
    CATEGORY_MAP = {'sec-1': 'Equity', 'sec-2': 'Bonds', 'sec-3': 'Bonds', 'sec-4': 'Bonds'}

    def _enriched(self) -> DataFrame[TaxLotSellSchema]:
        portfolio = _make_portfolio(
            transactions_data=[
                [datetime(2020, 1, 1), 'acc-1', 'sec-1', TransactionType.BUY.value, 2700.0, 30.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-2', TransactionType.BUY.value, 270.0, 3.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-3', TransactionType.BUY.value, 270.0, 3.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
                [datetime(2020, 1, 1), 'acc-1', 'sec-4', TransactionType.BUY.value, 270.0, 3.0, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
            ],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['Bond B', 'WKN2', 'EUR'], ['Bond C', 'WKN3', 'EUR'], ['Bond D', 'WKN4', 'EUR']],
        )
        return _enrich_multi(portfolio, sell_price=100.0)

    def test_class_with_no_floor_sized_holding_is_excluded_and_reported(self) -> None:
        """A class whose total clears the floor but whose holdings are each below it must be excluded, not silently zeroed."""
        strategy = AllocationPreservingStrategy(2000.0, self.CATEGORY_MAP, min_amount=500.0)  # feasible from Equity alone
        result = finalize_sell_lots(strategy.select_lots(self._enriched()))

        sold = result.reset_index()
        assert set(sold['securityId'].map(self.CATEGORY_MAP)) == {'Equity'}  # Bonds could form no valid order
        assert strategy.excluded_groups == ['Bonds']                        # ...and it is reported, not silent
        assert result['netProceeds'].sum() == pytest.approx(2000.0, abs=1.0)

    def test_unsellable_class_making_target_infeasible_raises(self) -> None:
        """If dropping the unsellable class makes the target unreachable, surface a clear error instead of undershooting."""
        # Equity nets ~2920; asking 3000 is impossible once Bonds (unsellable under the floor) is excluded
        with pytest.raises(InputError, match="requires selling amounts below"):
            AllocationPreservingStrategy(3000.0, self.CATEGORY_MAP, min_amount=500.0).select_lots(self._enriched())


# --- netting of gains and losses within a sale order ---

def _buy(day: datetime, amount: float, shares: float, sec_id: str = 'sec-1') -> list[Any]:
    return [day, 'acc-1', sec_id, TransactionType.BUY.value, amount, shares, AccountType.SECURITIES.value, 'EUR', 0.0, 0.0]


class TestOrderNetting:
    def test_losing_lot_offsets_gaining_lot_of_the_same_order(self) -> None:
        portfolio = _make_portfolio([_buy(datetime(2020, 1, 1), 1500.0, 10.0), _buy(datetime(2021, 1, 1), 500.0, 10.0)])

        result = finalize_sell_lots(_enrich(portfolio, sell_price=100.0))

        assert result['capitalGain'].sum() == pytest.approx(0.0)
        assert result['totalTax'].sum() == pytest.approx(0.0)

    def test_order_tax_is_attributed_to_gaining_lots(self) -> None:
        portfolio = _make_portfolio([_buy(datetime(2020, 1, 1), 1200.0, 10.0), _buy(datetime(2021, 1, 1), 500.0, 10.0)])

        result = finalize_sell_lots(_enrich(portfolio, sell_price=100.0)).reset_index().sort_values('date')

        assert list(result['taxableGain']) == pytest.approx([0.0, 300.0])  # 500 gain less 200 loss
        assert result['totalTax'].sum() == pytest.approx(300.0 * TAX_RATE / 100)

    def test_losses_do_not_offset_gains_of_other_securities(self) -> None:
        portfolio = _make_portfolio(
            [_buy(datetime(2020, 1, 1), 1500.0, 10.0, 'sec-1'), _buy(datetime(2020, 1, 1), 500.0, 10.0, 'sec-2')],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )

        result = finalize_sell_lots(_enrich_multi(portfolio, sell_price=100.0))

        assert result['totalTax'].sum() == pytest.approx(500.0 * TAX_RATE / 100)

    def test_target_net_counts_on_the_netted_tax(self) -> None:
        portfolio = _make_portfolio([_buy(datetime(2020, 1, 1), 1500.0, 10.0), _buy(datetime(2021, 1, 1), 500.0, 10.0)])

        result = finalize_sell_lots(MinTaxStrategy(1500.0).select_lots(_enrich(portfolio, sell_price=100.0)))

        assert result['netProceeds'].sum() == pytest.approx(1500.0, abs=0.01)

    def test_maximum_target_net_is_reachable_with_netted_tax(self) -> None:
        portfolio = _make_portfolio([_buy(datetime(2020, 1, 1), 1500.0, 10.0), _buy(datetime(2021, 1, 1), 500.0, 10.0)])

        result = finalize_sell_lots(MinTaxStrategy(2000.0).select_lots(_enrich(portfolio, sell_price=100.0)))

        assert result['shares'].sum() == pytest.approx(20.0)

    def test_allocation_preserving_target_net_counts_on_the_netted_tax(self) -> None:
        portfolio = _make_portfolio([_buy(datetime(2020, 1, 1), 1500.0, 10.0), _buy(datetime(2021, 1, 1), 500.0, 10.0)])

        result = finalize_sell_lots(AllocationPreservingStrategy(1800.0).select_lots(_enrich(portfolio, sell_price=100.0)))

        assert result['netProceeds'].sum() == pytest.approx(1800.0, abs=0.01)

    @pytest.mark.parametrize('gain_lot_year, loss_lot_year, expected', [(2020, 2021, 'sec-2'), (2021, 2020, 'sec-1')])
    def test_floor_ranks_orders_by_the_netted_tax_of_the_lots_sold(self, gain_lot_year: int, loss_lot_year: int, expected: str) -> None:
        portfolio = _make_portfolio(
            [_buy(datetime(gain_lot_year, 1, 1), 1000.0, 20.0, 'sec-1'), _buy(datetime(loss_lot_year, 1, 1), 1900.0, 10.0, 'sec-1'),
             _buy(datetime(2020, 1, 1), 700.0, 10.0, 'sec-2')],
            securities_data=[['ETF A', 'WKN1', 'EUR'], ['ETF B', 'WKN2', 'EUR']],
        )
        strategy = AllocationPreservingStrategy(category_by_security={'sec-1': 'Equity', 'sec-2': 'Equity'},
                                                min_amount=100.0, target_gross=500.0)

        result = strategy.select_lots(_enrich_multi(portfolio, sell_price=100.0))

        # a sale of 500 from sec-1 only reaches its oldest lot: a loss beats sec-2, a gain of 50% does not
        assert result.reset_index()['securityId'].unique().tolist() == [expected]
