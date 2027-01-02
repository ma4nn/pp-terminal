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

import heapq
from abc import ABC, abstractmethod
from typing import cast

import numpy as np
import pandas as pd
from pandera.typing import DataFrame

from pp_terminal.domain.cost_basis import finalize_sell_lots, signed_taxable_gain
from pp_terminal.domain.schemas import TaxLotSellSchema, Money
from pp_terminal.exceptions import InputError


class SellStrategy(ABC):  # pylint: disable=too-few-public-methods
    @abstractmethod
    def select_lots(self, lots: DataFrame[TaxLotSellSchema]) -> DataFrame[TaxLotSellSchema]:
        ...


class FixedSharesStrategy(SellStrategy):  # pylint: disable=too-few-public-methods
    def __init__(self, shares: float):
        self.shares = shares

    def select_lots(self, lots: DataFrame[TaxLotSellSchema]) -> DataFrame[TaxLotSellSchema]:
        cumsum = lots['shares'].cumsum()
        prev_cumsum = cumsum.shift(1, fill_value=0.0)

        shares_taken = (self.shares - prev_cumsum).clip(lower=0, upper=lots['shares'])

        contributing_mask = shares_taken > 0
        if not contributing_mask.any():
            raise InputError(f"Insufficient shares available. Requested: {self.shares}, Available: 0")

        df = lots[contributing_mask].copy()
        df['shares'] = shares_taken[contributing_mask].values

        total_allocated = df['shares'].sum()
        if total_allocated < self.shares - 0.0001:
            raise InputError(f"Insufficient shares available. Requested: {self.shares}, Available: {total_allocated}")

        return TaxLotSellSchema.validate(df)


def _tax_priority(row: pd.Series) -> float:
    return row['totalTax'] / row['netProceeds'] if row['netProceeds'] > 0 else float('inf')


def _build_fifo_queues(df: pd.DataFrame) -> dict[tuple[str, str], list[int]]:
    return {key: list(index) for key, index in df.groupby(['accountId', 'securityId'], sort=False).groups.items()}


def _net_proceeds(selected: pd.DataFrame) -> float:
    """Net proceeds of the selected shares, with gains and losses netted within each sale order."""
    return float(finalize_sell_lots(selected)['netProceeds'].sum())


def _consume_lots_to_gross(df: pd.DataFrame, target_gross: float) -> pd.DataFrame:
    """Fill `target_gross` drawing the most tax-efficient lots first and FIFO within each (account, security)."""
    queues = _build_fifo_queues(df)
    heap: list[tuple[float, int, int]] = []
    for tie, queue in enumerate(queues.values()):
        heapq.heappush(heap, (_tax_priority(df.loc[queue[0]]), tie, queue[0]))
    tie = len(heap)

    taken: dict[int, float] = {}
    remaining = target_gross
    while remaining > 0.005 and heap:
        _priority, _tie, row_idx = heapq.heappop(heap)
        row = df.loc[row_idx]

        if row['grossProceeds'] <= remaining + 0.005:
            taken[row_idx] = row['shares']
            remaining -= row['grossProceeds']
        else:
            taken[row_idx] = min(remaining / row['salePrice'], row['shares'])
            remaining = 0.0

        queue = queues[(row['accountId'], row['securityId'])]
        pos = queue.index(row_idx)
        if pos + 1 < len(queue):
            heapq.heappush(heap, (_tax_priority(df.loc[queue[pos + 1]]), tie, queue[pos + 1]))
            tie += 1

    result = df.loc[list(taken.keys())].copy()
    result['shares'] = list(taken.values())
    return result


def _fifo_tax_ratio(lots: pd.DataFrame, gross: float) -> float:
    """Tax per unit of net proceeds when an order sells `gross` of its lots (date-sorted), oldest first,
    gains and losses netted."""
    lot_gross = lots['grossProceeds'].to_numpy()
    taken = np.clip(gross - (np.cumsum(lot_gross) - lot_gross), 0, lot_gross)
    taxable = max(float((signed_taxable_gain(lots).to_numpy() * taken / lot_gross).sum()), 0.0)
    tax = taxable * float(lots['taxRate'].iloc[0]) / 100
    net = float(taken.sum()) - tax
    return tax / net if net > 0 else float('inf')


class MinTaxStrategy(SellStrategy):  # pylint: disable=too-few-public-methods
    """Reach a target net proceeds amount, drawing the most tax-efficient lots first (FIFO within each holding).
    The gross proceeds to realize are searched, as losses offset gains within an order and so lower the tax."""

    def __init__(self, target_net: Money):
        self.target_net = target_net

    def select_lots(self, lots: DataFrame[TaxLotSellSchema]) -> DataFrame[TaxLotSellSchema]:
        if lots.empty:
            raise InputError(f"No lots available. Target net: {self.target_net:.2f}")

        df = lots.reset_index()

        max_achievable = _net_proceeds(df)
        if self.target_net > max_achievable + 0.005:
            raise InputError(
                f"Target net {self.target_net:.2f} exceeds maximum achievable {max_achievable:.2f}"
            )

        low, high = 0.0, float(df['grossProceeds'].sum())
        for _ in range(60):
            if high - low < 0.001:
                break
            mid = (low + high) / 2
            if _net_proceeds(_consume_lots_to_gross(df, mid)) < self.target_net:
                low = mid
            else:
                high = mid

        selected = _consume_lots_to_gross(df, high)
        return TaxLotSellSchema.validate(
            selected.set_index(['date', 'accountId', 'securityId'])
        )


class TargetGrossStrategy(SellStrategy):  # pylint: disable=too-few-public-methods
    """Reach a target gross proceeds amount, drawing the most tax-efficient lots first (FIFO within each holding)."""

    def __init__(self, target_gross: Money):
        self.target_gross = target_gross

    def select_lots(self, lots: DataFrame[TaxLotSellSchema]) -> DataFrame[TaxLotSellSchema]:
        if lots.empty:
            raise InputError(f"No lots available. Target gross: {self.target_gross:.2f}")

        df = lots.reset_index()
        max_achievable = df['grossProceeds'].sum()
        if self.target_gross > max_achievable + 0.005:
            raise InputError(
                f"Target gross {self.target_gross:.2f} exceeds maximum achievable {max_achievable:.2f}"
            )

        selected = _consume_lots_to_gross(df, self.target_gross)
        return TaxLotSellSchema.validate(
            selected.set_index(['date', 'accountId', 'securityId'])
        )


class AllocationPreservingStrategy(SellStrategy):  # pylint: disable=too-few-public-methods
    """Reach a target net or gross amount by selling the same fraction of every group, so the allocation is preserved.

    A group is the category of a security in ``category_by_security`` or else the security itself; within it the most
    tax-efficient holdings are sold first (FIFO within each).

    ``min_amount`` is the minimum per order: smaller holdings stay unsold, and so do groups that cannot fill an order or
    whose share of the sale is below it, if that brings the plan closer to the target (see ``excluded_groups``).
    """

    def __init__(self, target_net: Money | None = None, category_by_security: dict[str, str] | None = None,
                 min_amount: Money | None = None, target_gross: Money | None = None):
        if (target_net is None) == (target_gross is None):
            raise InputError("provide exactly one of a target net or a target gross amount")
        self._by_gross = target_gross is not None
        self._target: Money = cast(Money, target_gross if self._by_gross else target_net)
        self.category_by_security = category_by_security or {}
        self.min_amount = min_amount
        self.excluded_groups: list[str] = []

    @property
    def _target_label(self) -> str:
        return 'gross' if self._by_gross else 'net'

    def _achieved(self, selected: pd.DataFrame) -> float:
        """Amount the selection realizes, in the active target's units (gross proceeds or net proceeds)."""
        if self._by_gross:
            return float((selected['shares'] * selected['salePrice']).sum())
        return _net_proceeds(selected)

    def select_lots(self, lots: DataFrame[TaxLotSellSchema]) -> DataFrame[TaxLotSellSchema]:
        if lots.empty:
            raise InputError(f"No lots available. Target {self._target_label}: {self._target:.2f}")

        df = lots.reset_index().sort_values(['accountId', 'securityId', 'date'])
        df['_group'] = df['securityId'].map(lambda sid: self.category_by_security.get(sid, sid))

        max_achievable = self._achieved(df)
        if self._target > max_achievable + 0.005:
            raise InputError(
                f"Target {self._target_label} {self._target:.2f} exceeds maximum achievable {max_achievable:.2f}"
            )

        selected = self._select_with_floor(df, self.min_amount) if self.min_amount else self._select_at_fraction(df, self._solve_fraction(df, None), None)
        return TaxLotSellSchema.validate(
            selected.drop(columns='_group').set_index(['date', 'accountId', 'securityId'])
        )

    def _select_with_floor(self, df: pd.DataFrame, floor: Money) -> pd.DataFrame:
        """Leave out the smallest groups whose quota is below the floor as long as that brings the plan closer to the target."""
        # a group whose biggest holding cannot fill one order can never contribute under the floor
        order_gross = df.groupby(['_group', 'accountId', 'securityId'])['grossProceeds'].transform('sum')
        current = df[df['_group'].isin(df.loc[order_gross >= floor - 0.005, '_group'])]
        if current.empty or self._achieved(current) < self._target - 0.005:
            raise InputError(
                f"Reaching a {self._target_label} of {self._target:.2f} requires selling amounts below the "
                f"{floor:.2f} minimum; lower --target-{self._target_label} or the minimum"
            )

        groups = df.groupby('_group')['grossProceeds'].sum().sort_values(kind='stable')
        best, best_excess = current, float('inf')
        for smallest in groups.index[groups.index.isin(current['_group'])]:
            selected = self._select_at_fraction(current, self._solve_fraction(current, floor), floor)
            excess = self._achieved(selected) - self._target
            if abs(excess) < abs(best_excess):
                best, best_excess = selected, excess
            if excess < 0.05 or self._solve_fraction(current, None) * groups[smallest] >= floor - 0.005:
                break
            current = current[current['_group'] != smallest]

        self.excluded_groups = [str(group) for group in groups.index if group not in set(best['_group'])]
        return best

    def _solve_fraction(self, df: pd.DataFrame, floor: Money | None) -> float:
        low, high = 0.0, 1.0
        for _ in range(60):
            mid = (low + high) / 2
            selected = self._select_at_fraction(df, mid, floor)
            if self._achieved(selected) < self._target:
                low = mid
            else:
                high = mid
        return high

    def _select_at_fraction(self, df: pd.DataFrame, fraction: float, floor: Money | None) -> pd.DataFrame:
        parts = []
        for _group, group in df.groupby('_group', sort=False):
            target_gross = fraction * group['grossProceeds'].sum()
            selected = self._consume_group_with_floor(group, target_gross, floor) if floor else _consume_lots_to_gross(group, target_gross)
            if not selected.empty:
                parts.append(selected)
        return pd.concat(parts) if parts else df.iloc[0:0].copy()

    @staticmethod
    def _consume_group_with_floor(group: pd.DataFrame, target_gross: float, floor: float) -> pd.DataFrame:
        """Fill a group's quota consolidating onto whole orders that each clear the per-order floor."""
        orders = {cast(tuple[str, str], key): sub for key, sub in group.groupby(['accountId', 'securityId'], sort=False)}
        allocations = AllocationPreservingStrategy._allocate_gross(orders, target_gross, floor)
        parts = [_consume_lots_to_gross(orders[key], gross) for key, gross in allocations.items()]
        return pd.concat(parts) if parts else group.iloc[0:0].copy()

    @staticmethod
    def _allocate_gross(orders: dict[tuple[str, str], pd.DataFrame], target_gross: float, floor: float) -> dict[tuple[str, str], float]:
        """Fill the quota order by order, each time with the order whose sale of the amount still needed costs the
        least tax; a holding whose full sale stays below the floor is never a valid order."""
        capacities = {key: float(lots['grossProceeds'].sum()) for key, lots in orders.items()}
        candidates = [key for key, capacity in capacities.items() if capacity >= floor - 0.005]
        remaining = target_gross
        allocations: dict[tuple[str, str], float] = {}
        while remaining > 0.005 and candidates:
            best = min(candidates, key=lambda key: (
                _fifo_tax_ratio(orders[key], min(capacities[key], remaining)), -capacities[key]
            ))
            allocations[best] = min(capacities[best], remaining)
            remaining -= allocations[best]
            candidates.remove(best)
        AllocationPreservingStrategy._raise_marginal_to_floor(allocations, floor)
        return allocations

    @staticmethod
    def _raise_marginal_to_floor(allocations: dict[tuple[str, str], float], floor: float) -> None:
        """Lift the single sub-floor partial order to the floor by shifting the shortfall onto larger orders."""
        for key in [key for key, gross in allocations.items() if gross < floor - 0.005]:
            deficit = floor - allocations[key]
            donors = sorted((other for other in allocations if other != key and allocations[other] - floor > 0.005),
                            key=lambda other: allocations[other], reverse=True)
            if sum(allocations[other] - floor for other in donors) >= deficit - 0.005:
                allocations[key] = floor
                for donor in donors:
                    shifted = min(allocations[donor] - floor, deficit)
                    allocations[donor] -= shifted
                    deficit -= shifted
                    if deficit <= 0.005:
                        break
            else:
                del allocations[key]  # cannot form a valid order here; leave this sliver (< floor) unsold
