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

from typing import Any

import pandas as pd
import pytest

from pp_terminal.domain.allocation import allocation_by_category, build_category_map, target_allocation
from pp_terminal.exceptions import InputError


def _assignments(rows: list[list[Any]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=['taxonomyName', 'itemId', 'itemType', 'categoryName', 'weight'])


def test_single_category_mapping() -> None:
    df = _assignments([
        ['Asset Allocation', 'sec-1', 'security', 'Equity', 10000],
        ['Asset Allocation', 'sec-2', 'security', 'Bonds', 10000],
    ])
    mapping, multi = build_category_map(df, 'Asset Allocation')

    assert mapping == {'sec-1': 'Equity', 'sec-2': 'Bonds'}
    assert not multi


def test_dominant_category_for_multi_assignment() -> None:
    df = _assignments([
        ['Regionen', 'sec-1', 'security', 'Developed', 7000],
        ['Regionen', 'sec-1', 'security', 'Emerging', 3000],
    ])
    mapping, multi = build_category_map(df, 'Regionen')

    assert mapping == {'sec-1': 'Developed'}  # highest weight wins
    assert multi == ['sec-1']


def test_ignores_account_assignments_and_other_taxonomies() -> None:
    df = _assignments([
        ['Asset Allocation', 'sec-1', 'security', 'Equity', 10000],
        ['Asset Allocation', 'acc-1', 'account', 'Cash', 10000],
        ['Regionen', 'sec-1', 'security', 'Developed', 10000],
    ])
    mapping, multi = build_category_map(df, 'Asset Allocation')

    assert mapping == {'sec-1': 'Equity'}
    assert not multi


def test_unknown_taxonomy_lists_available() -> None:
    df = _assignments([['Asset Allocation', 'sec-1', 'security', 'Equity', 10000]])

    with pytest.raises(InputError, match="Unknown taxonomy 'Nope'. Available: Asset Allocation"):
        build_category_map(df, 'Nope')


def test_empty_assignments_raises() -> None:
    df = _assignments([]).astype({'weight': 'int64'})

    with pytest.raises(InputError, match="no taxonomies"):
        build_category_map(df, 'Asset Allocation')


def _categories(rows: list[list[Any]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=['uuid', 'taxonomy', 'parent', 'weight']).set_index('uuid')


def test_target_allocation_multiplies_the_weights_of_the_parents() -> None:
    target = target_allocation(_categories([
        ['root', 'tax-1', None, 10000],
        ['safe', 'tax-1', 'root', 3000],
        ['risky', 'tax-1', 'root', 7000],
        ['equity', 'tax-1', 'risky', 6000],
        ['bonds', 'tax-1', 'risky', 4000],
    ]))

    assert target['safe'] == pytest.approx(0.3)
    assert target['equity'] == pytest.approx(0.42)
    assert target['bonds'] == pytest.approx(0.28)


def test_taxonomy_whose_weights_do_not_add_up_has_no_target_allocation() -> None:
    target = target_allocation(_categories([
        ['root-1', 'tax-1', None, 10000],
        ['equity', 'tax-1', 'root-1', 10000],
        ['bonds', 'tax-1', 'root-1', 10000],  # left at the default of 100%
        ['root-2', 'tax-2', None, 10000],
        ['europe', 'tax-2', 'root-2', 10000],
    ]))

    assert target[['equity', 'bonds']].isna().all()
    assert target['europe'] == pytest.approx(1.0)


def test_allocation_splits_an_item_by_its_weights_and_relates_to_the_total_value() -> None:
    df = _assignments([
        ['Regions', 'sec-1', 'security', 'Europe', 6000],
        ['Regions', 'sec-1', 'security', 'America', 4000],
        ['Regions', 'acc-1', 'account', 'Europe', 10000],
    ])

    allocation = allocation_by_category(df, pd.Series({'sec-1': 1000.0, 'acc-1': 200.0, 'sec-2': 800.0})).set_index('categoryName')

    assert allocation.loc['Europe', 'marketValue'] == pytest.approx(800.0)
    assert allocation.loc['America', 'marketValue'] == pytest.approx(400.0)
    assert allocation.loc['Europe', 'allocation'] == pytest.approx(0.4)  # the unclassified sec-2 counts in the total
    assert allocation['targetAllocation'].isna().all()


def test_no_value_makes_no_allocation() -> None:
    df = _assignments([['Regions', 'sec-1', 'security', 'Europe', 10000]])

    assert allocation_by_category(df, pd.Series(dtype='float64')).empty
