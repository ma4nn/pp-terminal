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

from datetime import datetime, timedelta

import pandas as pd
import pytest

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.validation.base import ValidationRule
from pp_terminal.validation.rules import (
    BalanceLimitRule,
    CostBasisLimitRule,
    DatePassedRule,
    PriceLimitRule,
    PriceStalenessRule,
    get_applicable_rules
)
from pp_terminal.validation.engine import ValidationResult

SNAPSHOT_DATE = datetime(2025, 3, 31)


def _snapshot_context() -> dict[str, PortfolioSnapshot]:
    return {'snapshot': PortfolioSnapshot(Portfolio(), SNAPSHOT_DATE)}


def test_empty_rules_list() -> None:
    """Test that empty rules list returns empty result."""
    entity = pd.Series({'name': 'Test Entity', 'balance': 1000.0})
    entity_id = 'entity-1'

    result = get_applicable_rules(entity_id, entity, [])

    assert not result


def test_targeted_rule_matching() -> None:
    """Test that rule with applies_to matches only specified entities."""
    rule = BalanceLimitRule(
        rule_type='balance-limit',
        value=5000.0,
        severity='error',
        applies_to=['entity-1', 'entity-3']
    )

    entity1 = pd.Series({'name': 'Entity 1', 'balance': 1000.0})
    entity2 = pd.Series({'name': 'Entity 2', 'balance': 2000.0})
    entity3 = pd.Series({'name': 'Entity 3', 'balance': 3000.0})

    result1 = get_applicable_rules('entity-1', entity1, [rule])
    result2 = get_applicable_rules('entity-2', entity2, [rule])
    result3 = get_applicable_rules('entity-3', entity3, [rule])

    assert len(result1) == 1
    assert result1[0] == rule
    assert len(result2) == 0
    assert len(result3) == 1
    assert result3[0] == rule


def test_from_attribute_rule_matching() -> None:
    """Test that from-attribute rule matches when attribute exists and is not NA."""
    attr_uuid = 'custom-attr-uuid-123'
    rule = BalanceLimitRule(
        rule_type='balance-limit-from-attribute',
        value=attr_uuid,
        severity='error',
        applies_to=None
    )

    entity_with_attr = pd.Series({
        'name': 'Entity With Attr',
        'balance': 1000.0,
        attr_uuid: 8000.0
    })

    entity_without_attr = pd.Series({
        'name': 'Entity Without Attr',
        'balance': 1000.0
    })

    result_with = get_applicable_rules('entity-1', entity_with_attr, [rule])
    result_without = get_applicable_rules('entity-2', entity_without_attr, [rule])

    assert len(result_with) == 1
    assert result_with[0] == rule
    assert len(result_without) == 0


def test_from_attribute_rule_with_na_value() -> None:
    """Test that from-attribute rule does not match when attribute value is NA."""
    attr_uuid = 'custom-attr-uuid-456'
    rule = PriceLimitRule(
        rule_type='price-limit-from-attribute',
        value=attr_uuid,
        severity='error',
        applies_to=None
    )

    entity_with_na = pd.Series({
        'name': 'Entity With NA',
        'price': 100.0,
        attr_uuid: pd.NA
    })

    result = get_applicable_rules('entity-1', entity_with_na, [rule])

    assert len(result) == 0


def test_multiple_rules_mixed_matching() -> None:
    """Test filtering with multiple rules where some match and some don't."""
    universal_rule = BalanceLimitRule(
        rule_type='balance-limit',
        value=5000.0,
        severity='error',
        applies_to=None
    )

    targeted_rule_match = BalanceLimitRule(
        rule_type='balance-limit',
        value=3000.0,
        severity='warning',
        applies_to=['entity-1']
    )

    targeted_rule_no_match = BalanceLimitRule(
        rule_type='balance-limit',
        value=2000.0,
        severity='error',
        applies_to=['entity-2']
    )

    attr_uuid = 'custom-attr-789'
    attr_rule_match = PriceLimitRule(
        rule_type='price-limit-from-attribute',
        value=attr_uuid,
        severity='error',
        applies_to=None
    )

    entity = pd.Series({
        'name': 'Entity 1',
        'balance': 1000.0,
        attr_uuid: 150.0
    })

    rules = [universal_rule, targeted_rule_match, targeted_rule_no_match, attr_rule_match]
    result = get_applicable_rules('entity-1', entity, rules)

    assert len(result) == 3
    assert universal_rule in result
    assert targeted_rule_match in result
    assert attr_rule_match in result
    assert targeted_rule_no_match not in result


def test_no_rules_match() -> None:
    """Test scenario where no rules match the entity."""
    targeted_rule1 = BalanceLimitRule(
        rule_type='balance-limit',
        value=5000.0,
        severity='error',
        applies_to=['entity-2', 'entity-3']
    )

    targeted_rule2 = BalanceLimitRule(
        rule_type='balance-limit',
        value=3000.0,
        severity='warning',
        applies_to=['entity-4']
    )

    attr_uuid = 'non-existent-attr'
    attr_rule = PriceLimitRule(
        rule_type='price-limit-from-attribute',
        value=attr_uuid,
        severity='error',
        applies_to=None
    )

    entity = pd.Series({
        'name': 'Entity 1',
        'balance': 1000.0
    })

    rules = [targeted_rule1, targeted_rule2, attr_rule]
    result = get_applicable_rules('entity-1', entity, rules)

    assert len(result) == 0


def test_from_attribute_rule_ignores_applies_to() -> None:
    """Test that from-attribute rules check attribute presence, not applies_to."""
    attr_uuid = 'custom-attr-100'
    rule = BalanceLimitRule(
        rule_type='balance-limit-from-attribute',
        value=attr_uuid,
        severity='error',
        applies_to=['entity-2']  # This should be ignored for from-attribute rules
    )

    entity_with_attr = pd.Series({
        'name': 'Entity 1',
        'balance': 1000.0,
        attr_uuid: 8000.0
    })

    result = get_applicable_rules('entity-1', entity_with_attr, [rule])

    # Should match because attribute exists, even though entity-1 is not in applies_to
    assert len(result) == 1
    assert result[0] == rule


def test_balance_limit_under_limit_passes() -> None:
    rule = BalanceLimitRule(rule_type='balance-limit', value=5000.0, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Entity 1', 'balance': 1000.0}), 'account-1', {'balance': 1000.0})

    assert message is None


def test_date_passed_future_date_passes() -> None:
    attr_uuid = 'custom-attr-date'
    rule = DatePassedRule(rule_type='date-passed-from-attribute', value=attr_uuid, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Entity 1', attr_uuid: datetime(2100, 1, 1)}), 'sec-1', _snapshot_context())

    assert message is None


def test_date_passed_counts_from_the_snapshot_date() -> None:
    attr_uuid = 'custom-attr-date'
    rule = DatePassedRule(rule_type='date-passed-from-attribute', value=attr_uuid, severity='error', applies_to=None)
    entity = pd.Series({'name': 'Entity 1', attr_uuid: datetime(2025, 6, 30)})

    assert rule.validate(entity, 'sec-1', _snapshot_context()) is None  # passed today, but not as of the snapshot
    assert rule.validate(entity, 'sec-1', {'snapshot': PortfolioSnapshot(Portfolio(), datetime(2025, 7, 1))}) == 'date attribute has passed 2025-06-30'


def test_date_passed_na_value_passes() -> None:
    attr_uuid = 'custom-attr-date'
    rule = DatePassedRule(rule_type='date-passed-from-attribute', value=attr_uuid, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Entity 1', attr_uuid: pd.NA}), 'sec-1', {})

    assert message is None


def test_price_staleness_fresh_price_passes() -> None:
    rule = PriceStalenessRule(rule_type='price-staleness', value=30, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Security 1', 'date': SNAPSHOT_DATE - timedelta(days=1)}), 'sec-1', _snapshot_context())

    assert message is None


def test_price_staleness_stale_price_fails() -> None:
    rule = PriceStalenessRule(rule_type='price-staleness', value=30, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Security 1', 'date': SNAPSHOT_DATE - timedelta(days=100)}), 'sec-1', _snapshot_context())

    assert message is not None
    assert '100 days' in message


def test_price_staleness_missing_price_fails() -> None:
    rule = PriceStalenessRule(rule_type='price-staleness', value=30, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Security 1', 'date': pd.NaT}), 'sec-1', _snapshot_context())

    assert message == 'no price data'


def test_price_limit_below_limit_passes() -> None:
    rule = PriceLimitRule(rule_type='price-limit', value=100.0, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Security 1', 'price': 99.99}), 'sec-1', {})

    assert message is None


def test_price_limit_at_limit_fails() -> None:
    rule = PriceLimitRule(rule_type='price-limit', value=100.0, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Security 1', 'price': 100.0}), 'sec-1', {})

    assert message is not None


def test_price_limit_above_limit_fails() -> None:
    rule = PriceLimitRule(rule_type='price-limit', value=100.0, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Security 1', 'price': 150.5}), 'sec-1', {})

    assert message is not None
    assert '150.50' in message
    assert '100.00' in message


def test_price_limit_nan_price_fails() -> None:
    rule = PriceLimitRule(rule_type='price-limit', value=100.0, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Security 1', 'price': float('nan')}), 'sec-1', {})

    assert message == 'no price data'


@pytest.mark.parametrize('limit, balance', [(5000.0, 5000.0), (0.3, 0.1 + 0.2)])  # the latter with a float residue
def test_balance_limit_at_limit_passes(limit: float, balance: float) -> None:
    # unlike price-limit, balance-limit deliberately only fires above the limit
    rule = BalanceLimitRule(rule_type='balance-limit', value=limit, severity='error', applies_to=None)

    message = rule.validate(pd.Series({'name': 'Entity 1', 'balance': balance}), 'account-1', {'balance': balance})

    assert message is None


@pytest.mark.parametrize('rule', [
    BalanceLimitRule(rule_type='balance-limit-from-attribute', value='attribute-1'),
    PriceLimitRule(rule_type='price-limit-from-attribute', value='attribute-1'),
    CostBasisLimitRule(rule_type='cost-basis-limit-from-attribute', value='attribute-1'),
])
def test_limit_from_an_attribute_without_a_number_is_reported(rule: ValidationRule) -> None:
    entity = pd.Series({'name': 'Entity 1', 'price': 99.0, 'attribute-1': '>= 100'})  # e.g. the limit price attribute of Portfolio Performance

    message = rule.validate(entity, 'entity-1', {'balance': 1000.0, 'cost_basis_by_security': pd.Series({'entity-1': 1000.0})})

    assert message == 'the limit ">= 100" is not a number'


def test_violations_name_the_columns_of_the_checked_values_with_errors_first() -> None:
    result = ValidationResult(violations=[
        (PriceLimitRule(rule_type='price-limit', value=10.0, severity='warning'), 'price has reached limit'),
        (PriceLimitRule(rule_type='price-limit', value=20.0, severity='error'), 'price has reached limit'),
        (DatePassedRule(rule_type='date-passed-from-attribute', value='attribute-1', severity='warning'), 'date has passed'),
    ])

    assert result.columns == {'latestPrice': True, 'attribute-1': False}


def test_stale_price_is_not_highlighted_as_its_freshness_is_shown_instead() -> None:
    result = ValidationResult(violations=[(PriceStalenessRule(rule_type='price-staleness', value=7, severity='error'), 'price is old')])

    assert not result.columns
