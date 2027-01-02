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

from typing import Any

import pandas as pd
import pytest

from pp_terminal.domain.allocation import allocation_by_category, build_category_map, category_tree, target_allocation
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
    return pd.DataFrame([[*row, rank] for rank, row in enumerate(rows)],
                        columns=['categoryId', 'taxonomyName', 'parent', 'name', 'weight', 'rank']).set_index('categoryId')


_TREE: list[list[Any]] = [
    ['root', 'Allocation', None, 'Allocation', 10000],
    ['safe', 'Allocation', 'root', 'Safe', 3000],
    ['risky', 'Allocation', 'root', 'Risky', 7000],
    ['equity', 'Allocation', 'risky', 'Equity', 6000],
    ['bonds', 'Allocation', 'risky', 'Bonds', 4000],
]


def test_target_allocation_multiplies_the_weights_of_the_parents() -> None:
    target = target_allocation(_categories(_TREE))

    assert target['root'] == pytest.approx(1.0)
    assert target['safe'] == pytest.approx(0.3)
    assert target['equity'] == pytest.approx(0.42)
    assert target['bonds'] == pytest.approx(0.28)


def test_taxonomy_whose_weights_do_not_add_up_has_no_target_allocation() -> None:
    target = target_allocation(_categories([
        ['root-1', 'Classes', None, 'Classes', 10000],
        ['equity', 'Classes', 'root-1', 'Equity', 10000],
        ['bonds', 'Classes', 'root-1', 'Bonds', 10000],  # left at the default of 100%
        ['root-2', 'Regions', None, 'Regions', 10000],
        ['europe', 'Regions', 'root-2', 'Europe', 10000],
    ]))

    assert target[['root-1', 'equity', 'bonds']].isna().all()
    assert target['europe'] == pytest.approx(1.0)


def test_category_tree_lists_each_category_after_its_parent_by_rank() -> None:
    tree = category_tree(_categories(list(reversed(_TREE))))  # ranked the other way round

    assert list(tree.index) == ['root', 'risky', 'bonds', 'equity', 'safe']
    assert list(tree['depth']) == [0, 1, 2, 2, 1]


def _assigned(rows: list[list[Any]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=['itemId', 'itemType', 'categoryId', 'weight'])


def test_allocation_adds_up_the_subcategories_and_splits_an_item_by_its_weights() -> None:
    assignments = _assigned([
        ['sec-1', 'security', 'equity', 6000],
        ['sec-1', 'security', 'bonds', 4000],
        ['acc-1', 'account', 'safe', 10000],
    ])

    allocation = allocation_by_category(_categories(_TREE), assignments, pd.Series({'sec-1': 1000.0, 'acc-1': 200.0, 'sec-2': 800.0}))

    assert allocation.loc['equity', 'marketValue'] == pytest.approx(600.0)
    assert allocation.loc['risky', 'marketValue'] == pytest.approx(1000.0)
    assert allocation.loc['risky', 'securities'] == 1  # split, but one security
    assert allocation.loc['root', 'accounts'] == 1
    assert allocation.loc['root', 'allocation'] == pytest.approx(0.6)  # the unclassified sec-2 counts in the total
    assert allocation.loc['risky', 'targetAllocation'] == pytest.approx(0.7)


def test_no_value_makes_no_allocation() -> None:
    allocation = allocation_by_category(_categories(_TREE), _assigned([['sec-1', 'security', 'equity', 10000]]), pd.Series(dtype='float64'))

    assert allocation['allocation'].isna().all()
    assert allocation.loc['equity', 'securities'] == 1


def test_no_categories_make_no_allocation() -> None:
    assert allocation_by_category(pd.DataFrame(), pd.DataFrame(), pd.Series(dtype='float64')).empty
