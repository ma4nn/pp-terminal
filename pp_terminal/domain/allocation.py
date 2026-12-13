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

import pandas as pd

from pp_terminal.exceptions import InputError


def build_category_map(taxonomy_assignments: pd.DataFrame, taxonomy_name: str, item_type: str = 'security') -> tuple[dict[str, str], list[str]]:
    """Map each item of the given type (security or account) to its category in the given taxonomy.

    Items assigned to several categories are mapped to their highest-weight
    (dominant) category; their ids are returned separately so the caller can warn
    about possible allocation drift.
    """
    if taxonomy_assignments.empty:
        raise InputError("Portfolio has no taxonomies to preserve allocation against")

    available = sorted(taxonomy_assignments['taxonomyName'].unique())
    if taxonomy_name not in available:
        raise InputError(f"Unknown taxonomy '{taxonomy_name}'. Available: {', '.join(available)}")

    assignments = taxonomy_assignments[
        (taxonomy_assignments['taxonomyName'] == taxonomy_name)
        & (taxonomy_assignments['itemType'] == item_type)
    ]

    category_by_item: dict[str, str] = {}
    multi_category_items: list[str] = []
    for item_id, group in assignments.groupby('itemId'):
        if len(group) > 1:
            multi_category_items.append(str(item_id))
            dominant = group.loc[group['weight'].idxmax()]
            category_by_item[str(item_id)] = str(dominant['categoryName'])
        else:
            category_by_item[str(item_id)] = str(group.iloc[0]['categoryName'])

    return category_by_item, multi_category_items


_FULL_WEIGHT = 10000


def target_allocation(categories: pd.DataFrame) -> pd.Series:
    """Share of the portfolio each category aims at, its weight multiplied by those of its parents.

    Categories are indexed by their id with the columns taxonomy, parent and weight. A taxonomy whose subcategories of a
    category do not add up to 100% has no target allocation, e.g. one left at the default of 100% for each category.
    """
    target = pd.Series(float('nan'), index=categories.index, dtype='float64')
    if categories.empty:
        return target

    is_root = categories['parent'].isna()
    target[is_root] = 1.0
    share = categories['weight'] / _FULL_WEIGHT
    for _ in range(len(categories)):
        unresolved = target.isna() & ~is_root
        if not unresolved.any():
            break
        target[unresolved] = categories.loc[unresolved, 'parent'].map(target) * share[unresolved]

    sums = categories[~is_root].groupby('parent')['weight'].sum()
    unbalanced_taxonomies = categories.loc[sums.index[sums != _FULL_WEIGHT].intersection(categories.index), 'taxonomy']
    target[categories['taxonomy'].isin(unbalanced_taxonomies)] = float('nan')

    return target


def allocation_by_category(taxonomy_assignments: pd.DataFrame, item_values: pd.Series) -> pd.DataFrame:
    """Market value per category of each taxonomy, items split by their weights, and its share of the total value."""
    columns = ['taxonomyName', 'categoryName', 'marketValue', 'allocation', 'targetAllocation']
    total = item_values.sum()
    if taxonomy_assignments.empty or total <= 0:
        return pd.DataFrame(columns=columns)

    assignments = taxonomy_assignments.assign(
        marketValue=taxonomy_assignments['itemId'].map(item_values).fillna(0.0) * taxonomy_assignments['weight'] / _FULL_WEIGHT
    )
    if 'targetAllocation' not in assignments.columns:
        assignments['targetAllocation'] = float('nan')

    result = (assignments.groupby(['taxonomyName', 'categoryName'])
              .agg(marketValue=('marketValue', 'sum'), targetAllocation=('targetAllocation', 'first'))
              .reset_index())
    result['allocation'] = result['marketValue'] / total

    return result[columns]
