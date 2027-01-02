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
from numbers import Real
from typing import Annotated, Any, Literal, Self, cast
import logging
import pandas as pd
from pydantic import Field, model_validator

from pp_terminal.domain.cost_basis import calculate_cost_basis_by_security
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.utils.config import Config, ConfigModel, UUIDStr
from pp_terminal.validation.base import ValidationRule
from pp_terminal.validation.vap_liquidity_rule import VapLiquidityRule
from pp_terminal.validation.paid_tax_validation_rule import PaidTaxValidationRule

log = logging.getLogger(__name__)


_LIMIT_RULE_TYPES = ('balance-limit', 'price-staleness', 'price-limit', 'cost-basis-limit')


class _RuleConfig(ConfigModel):
    type: str
    value: float | UUIDStr | None = None
    severity: Literal['warning', 'error'] = 'error'
    applies_to: Annotated[list[str], Field(min_length=1)] | None = None
    valid_months: list[Annotated[int, Field(ge=1, le=12)]] | None = None

    @model_validator(mode='after')
    def _require_value(self) -> Self:
        if self.type.endswith('-from-attribute') and not isinstance(self.value, str):
            raise ValueError(f'{self.type} needs the id of an attribute as value')
        if self.type in _LIMIT_RULE_TYPES and not isinstance(self.value, float):
            raise ValueError(f'{self.type} needs a number as value')
        return self


class AccountRuleConfig(_RuleConfig):
    type: Literal['balance-limit', 'balance-limit-from-attribute', 'date-passed-from-attribute', 'vap-liquidity']


class SecurityRuleConfig(_RuleConfig):
    type: Literal['price-staleness', 'price-limit', 'price-limit-from-attribute', 'cost-basis-limit', 'cost-basis-limit-from-attribute', 'paid-tax-validation', 'negative-share-balance']
    tolerance: float = Field(0.0, ge=0)


class _AccountRulesConfig(ConfigModel):
    rules: list[AccountRuleConfig] = []


class _SecurityRulesConfig(ConfigModel):
    rules: list[SecurityRuleConfig] = []


class ValidateConfig(ConfigModel):
    accounts: _AccountRulesConfig = Field(default_factory=_AccountRulesConfig)
    securities: _SecurityRulesConfig = Field(default_factory=_SecurityRulesConfig)


def _invalid_limit(limit: Any) -> str | None:
    return None if isinstance(limit, Real) else f'the limit "{limit}" is not a number'


class BalanceLimitRule(ValidationRule):
    column = 'balance'

    def validate(self, entity: pd.Series, entity_id: str, context: dict[str, Any]) -> str | None:
        limit = self._get_value(entity)
        if message := _invalid_limit(limit):
            return message
        balance = round(context['balance'], 2)  # the sum of the bookings is not exact

        if balance > limit:
            return f'balance {balance:.2f} exceeds limit {limit:.2f}'
        return None


class DatePassedRule(ValidationRule):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.column = self._value  # the date attribute

    def validate(self, entity: pd.Series, entity_id: str, context: dict[str, Any]) -> str | None:
        date_value = self._get_value(entity)

        if pd.isna(date_value):
            return None

        if not isinstance(date_value, datetime):
            try:
                date_value = pd.to_datetime(date_value)
            except (ValueError, TypeError):
                log.warning('"%s" has invalid date value: %s', entity["name"], date_value)
                return None

        attribute_name = 'date attribute'
        portfolio = cast(Portfolio, context.get('portfolio')) if context else None
        if portfolio is not None:
            attribute_name = portfolio.all_attributes.get(self._value, attribute_name)

        if date_value < context['snapshot'].date:
            return f'{attribute_name} has passed {date_value.strftime("%Y-%m-%d")}'
        return None


class PriceStalenessRule(ValidationRule):  # leaves the price unmarked, its freshness shows next to it instead
    def validate(self, entity: pd.Series, entity_id: str, context: dict[str, Any]) -> str | None:
        max_days = self._get_value(entity)
        latest_price_date = entity.get('date')

        if pd.isna(latest_price_date) or latest_price_date is None:
            return 'no price data'

        days_old = (context['snapshot'].date - latest_price_date).days

        if days_old > max_days:
            return f'price is {days_old} days old (latest: {latest_price_date.strftime("%Y-%m-%d")})'
        return None


class PriceLimitRule(ValidationRule):
    column = 'latestPrice'

    def validate(self, entity: pd.Series, entity_id: str, context: dict[str, Any]) -> str | None:
        limit = self._get_value(entity)
        if message := _invalid_limit(limit):
            return message
        current_price = entity.get('price')

        if pd.isna(current_price):
            return 'no price data'

        if current_price >= limit:
            return f'price {current_price:.2f} has reached limit {limit:.2f}'
        return None


class CostBasisLimitRule(ValidationRule):
    column = 'costBasis'

    @classmethod
    def provide_context(cls, portfolio: Portfolio, snapshot: PortfolioSnapshot, config: Config) -> dict[str, Any]:
        return {'cost_basis_by_security': calculate_cost_basis_by_security(snapshot.securities_account_transactions)}

    def validate(self, entity: pd.Series, entity_id: str, context: dict[str, Any]) -> str | None:
        limit = self._get_value(entity)
        if message := _invalid_limit(limit):
            return message
        cost_basis_by_security = context.get('cost_basis_by_security')

        if cost_basis_by_security is None:
            raise RuntimeError('No cost basis in context for cost-basis-limit validation')

        current_cost = round(float(cost_basis_by_security.get(entity_id, 0.0)), 2)

        if current_cost > limit:
            currency = entity.get('currency', 'EUR')
            return f'current cost basis {current_cost:.2f} {currency} exceeds limit {limit:.2f} {currency}'

        return None


class NegativeShareBalanceRule(ValidationRule):
    """Flags securities with a negative share balance in any account, which indicates
    missing or inconsistent transactions (e.g. sells exceeding buys) since short positions
    are not supported by Portfolio Performance."""

    column = 'shares'

    @classmethod
    def provide_context(cls, portfolio: Portfolio, snapshot: PortfolioSnapshot, config: Config) -> dict[str, Any]:
        # share counts are currency-independent, so net out forex/native transaction legs
        balances = snapshot.share_balances.groupby(['accountId', 'securityId']).sum()
        return {
            'negative_share_balances': balances[balances < 0],
            'account_names': portfolio.securities_accounts['name'],
        }

    def validate(self, entity: pd.Series, entity_id: str, context: dict[str, Any]) -> str | None:
        balances = context['negative_share_balances']
        negative_balances = balances[
            (balances.index.get_level_values('securityId') == entity_id) & (balances < -self.tolerance)
        ]
        if negative_balances.empty:
            return None

        account_names = context['account_names']
        details = ', '.join(
            f'{share_count:.2f} in "{account_names.get(account_id, account_id)}"'
            for (account_id, _), share_count in negative_balances.items()
        )
        return f'has negative share balance ({details}), transactions seem to be missing or inconsistent'


def create_built_in_securities_rules() -> list[ValidationRule]:
    """Data-integrity rules that run by default; a user-configured rule of the same type replaces the built-in one."""
    return [
        NegativeShareBalanceRule(rule_type='negative-share-balance', value=None, severity='warning', tolerance=0.001),
    ]


_RULE_TYPES: dict[str, type[ValidationRule]] = {
    'balance-limit': BalanceLimitRule,
    'balance-limit-from-attribute': BalanceLimitRule,
    'date-passed-from-attribute': DatePassedRule,
    'price-staleness': PriceStalenessRule,
    'price-limit': PriceLimitRule,
    'price-limit-from-attribute': PriceLimitRule,
    'cost-basis-limit': CostBasisLimitRule,
    'cost-basis-limit-from-attribute': CostBasisLimitRule,
    'vap-liquidity': VapLiquidityRule,
    'paid-tax-validation': PaidTaxValidationRule,
    'negative-share-balance': NegativeShareBalanceRule,
}


def known_rule_types() -> set[str]:
    return set(_RULE_TYPES)


def create_rule(rule_config: AccountRuleConfig | SecurityRuleConfig) -> ValidationRule:
    rule_class = _RULE_TYPES[rule_config.type]

    return rule_class(
        rule_type=rule_config.type,
        value=rule_config.value,
        severity=rule_config.severity,
        applies_to=rule_config.applies_to,
        valid_months=rule_config.valid_months,
        tolerance=getattr(rule_config, 'tolerance', 0.0)
    )


def get_applicable_rules(entity_id: str, entity: pd.Series, rules: list[ValidationRule]) -> list[ValidationRule]:
    applicable_rules: list[ValidationRule] = []

    for rule in rules:
        if rule.matches_entity(entity, entity_id):
            applicable_rules.append(rule)

    return applicable_rules
