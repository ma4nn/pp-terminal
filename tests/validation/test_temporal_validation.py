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

from datetime import datetime
from typing import Any

import pandas as pd
import pytest

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.validation.rules import BalanceLimitRule


@pytest.fixture(name='entity')
def fixture_entity() -> pd.Series:
    return pd.Series({'name': 'Test Account', 'balance': 10000.0})


def _rule(valid_months: list[int] | None) -> BalanceLimitRule:
    return BalanceLimitRule(rule_type='balance-limit', value=5000.0, severity='error', applies_to=None, valid_months=valid_months)


def _context(per_date: datetime) -> dict[str, Any]:
    return {'balance': 10000.0, 'snapshot': PortfolioSnapshot(Portfolio(), per_date)}


def test_rule_without_valid_months_always_runs(entity: pd.Series) -> None:
    is_error, message = _rule(None).validate(entity, 'account-1', {'balance': 10000.0})

    assert is_error is True
    assert message is not None
    assert 'exceeds limit' in message


@pytest.mark.parametrize('per_date', [datetime(2025, 12, 15), datetime(2026, 1, 15)])
def test_rule_runs_in_configured_months_of_the_reporting_date(entity: pd.Series, per_date: datetime) -> None:
    is_error, message = _rule([12, 1]).validate(entity, 'account-1', _context(per_date))

    assert is_error is True
    assert message is not None
    assert 'exceeds limit' in message


@pytest.mark.parametrize('month', [2, 6, 11])
def test_rule_skips_in_non_configured_months_of_the_reporting_date(entity: pd.Series, month: int) -> None:
    assert _rule([12, 1]).validate(entity, 'account-1', _context(datetime(2026, month, 15))) == (False, None)


def test_rule_with_single_month(entity: pd.Series) -> None:
    rule = _rule([3])

    assert rule.validate(entity, 'account-1', _context(datetime(2026, 3, 1)))[0] is True
    assert rule.validate(entity, 'account-1', _context(datetime(2026, 4, 1))) == (False, None)


@pytest.mark.parametrize('month', range(1, 13))
def test_rule_with_empty_months_list_never_runs(entity: pd.Series, month: int) -> None:
    assert _rule([]).validate(entity, 'account-1', _context(datetime(2026, month, 15))) == (False, None)
