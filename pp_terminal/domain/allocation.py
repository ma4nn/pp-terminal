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

    A taxonomy whose subcategories of a category do not add up to 100% has no target allocation, e.g. one left at the
    default of 100% for each category.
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
    unbalanced_taxonomies = categories.loc[sums.index[sums != _FULL_WEIGHT].intersection(categories.index), 'taxonomyName']
    target[categories['taxonomyName'].isin(unbalanced_taxonomies)] = float('nan')

    return target


def category_tree(categories: pd.DataFrame) -> pd.DataFrame:
    """The categories in tree order, each followed by its subcategories by rank, with their depth below the root."""
    children = {parent: list(group.index) for parent, group in categories.sort_values(['rank', 'name']).groupby('parent', sort=False)}
    order: list[tuple[str, int]] = []

    def visit(category_id: str, depth: int) -> None:
        order.append((category_id, depth))
        for child in children.get(category_id, []):
            visit(child, depth + 1)

    for root in categories[categories['parent'].isna()].sort_values('taxonomyName').index:
        visit(root, 0)

    return categories.loc[[category_id for category_id, _ in order]].assign(depth=[depth for _, depth in order])


def _lineage(categories: pd.DataFrame) -> dict[str, list[str]]:
    """Each category with all its parents up to the root."""
    parents = categories['parent'].dropna().to_dict()
    lineage = {}
    for category_id in categories.index:
        chain = [category_id]
        while chain[-1] in parents:
            chain.append(parents[chain[-1]])
        lineage[category_id] = chain
    return lineage


def allocation_by_category(categories: pd.DataFrame, taxonomy_assignments: pd.DataFrame, item_values: pd.Series) -> pd.DataFrame:
    """Each category in tree order with the securities, accounts and market value assigned to it or its subcategories,
    items split by their weights, and the share of the total value against its target allocation."""
    if categories.empty:
        return pd.DataFrame(columns=['taxonomyName', 'categoryName', 'depth', 'securities', 'accounts', 'marketValue', 'allocation', 'targetAllocation'])

    tree = category_tree(categories)
    assigned = taxonomy_assignments.assign(categoryId=taxonomy_assignments['categoryId'].map(_lineage(categories))).explode('categoryId')
    assigned['marketValue'] = assigned['itemId'].map(item_values).fillna(0.0) * assigned['weight'] / _FULL_WEIGHT

    def count(item_type: str) -> pd.Series:
        return assigned[assigned['itemType'] == item_type].groupby('categoryId')['itemId'].nunique().reindex(tree.index, fill_value=0)

    total = item_values.sum()
    market_value = assigned.groupby('categoryId')['marketValue'].sum().reindex(tree.index, fill_value=0.0)

    return pd.DataFrame({
        'taxonomyName': tree['taxonomyName'],
        'categoryName': tree['name'],
        'depth': tree['depth'],
        'securities': count('security'),
        'accounts': count('account'),
        'marketValue': market_value,
        'allocation': market_value / total if total > 0 else float('nan'),
        'targetAllocation': target_allocation(categories).reindex(tree.index),
    }, index=tree.index)
