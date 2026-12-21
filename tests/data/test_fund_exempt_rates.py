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
import pytest

from pp_terminal.data.tax import fund_exempt_rates
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.exceptions import InputError
from pp_terminal.utils.config import load_config

RATES = {'Aktienfonds': 30.0, 'Sonstige Fonds': 0.0}


def _classified(portfolio: Portfolio, *category_names: str) -> Portfolio:
    """The portfolio with its security sec-1 assigned to the given categories of the taxonomy "Fondsart"."""
    parents = {'Fondsart': None, 'Aktienfonds': 'Fondsart', 'Branchenfonds': 'Aktienfonds', 'Sonstige Fonds': 'Fondsart', 'Aktie': 'Fondsart'}
    categories = pd.DataFrame([['Fondsart', name, parent] for name, parent in parents.items()], columns=['taxonomyName', 'name', 'parent'], index=list(parents))
    assignments = pd.DataFrame([['Fondsart', 'sec-1', 'security', name, name] for name in category_names],
                               columns=['taxonomyName', 'itemId', 'itemType', 'categoryName', 'categoryId'])
    return Portfolio(accounts=portfolio.securities_accounts, transactions=portfolio.securities_account_transactions,
                     securities=portfolio.securities, taxonomy_categories=categories, taxonomy_assignments=assignments)


def test_every_security_is_a_fund_with_the_default_rate_without_a_fund_taxonomy(portfolio_with_purchases: Portfolio) -> None:
    assert fund_exempt_rates(portfolio_with_purchases, 30.0).to_dict() == dict.fromkeys(portfolio_with_purchases.securities.index, 30.0)


@pytest.mark.parametrize('category, expected', [
    ('Aktienfonds', {'sec-1': 30.0}), ('Sonstige Fonds', {'sec-1': 0.0}), ('Branchenfonds', {'sec-1': 30.0}), ('Aktie', {}), (None, {})
])
def test_only_securities_in_a_category_with_a_rate_of_its_own_or_a_parent_are_funds(portfolio_with_purchases: Portfolio, category: str | None, expected: dict[str, float]) -> None:
    portfolio = _classified(portfolio_with_purchases, *([category] if category else []))

    assert fund_exempt_rates(portfolio, 15.0, 'Fondsart', RATES).to_dict() == expected


def test_rate_of_a_subcategory_precedes_the_one_of_its_parent(portfolio_with_purchases: Portfolio) -> None:
    portfolio = _classified(portfolio_with_purchases, 'Branchenfonds')

    assert fund_exempt_rates(portfolio, 15.0, 'Fondsart', {**RATES, 'Branchenfonds': 80.0}).to_dict() == {'sec-1': 80.0}


def test_security_in_several_categories_is_rejected(portfolio_with_purchases: Portfolio) -> None:
    portfolio = _classified(portfolio_with_purchases, 'Aktienfonds', 'Sonstige Fonds')

    with pytest.raises(InputError, match='only one category of "Fondsart"'):
        fund_exempt_rates(portfolio, 30.0, 'Fondsart', RATES)


@pytest.mark.parametrize('taxonomy, rates, message', [
    ('Steuern', RATES, 'fund taxonomy "Steuern" does not exist'),
    ('Fondsart', {'Mischfonds': 15.0}, 'has no category "Mischfonds"'),
])
def test_unknown_taxonomy_or_category_is_rejected(portfolio_with_purchases: Portfolio, taxonomy: str, rates: dict[str, float], message: str) -> None:
    with pytest.raises(InputError, match=message):
        fund_exempt_rates(_classified(portfolio_with_purchases, 'Aktienfonds'), 30.0, taxonomy, rates)


@pytest.mark.parametrize('tax', [{'exemption-rates': RATES}, {'fund-taxonomy': 'Fondsart'}])
def test_fund_taxonomy_and_exemption_rates_require_each_other(tax: dict[str, object]) -> None:
    with pytest.raises(ValueError, match='fund-taxonomy and exemption-rates require each other'):
        load_config({'tax': tax})
