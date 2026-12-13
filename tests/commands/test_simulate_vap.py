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

# pylint: disable=duplicate-code

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from pp_terminal.commands.simulate_vap import _get_base_rate_percent_by_year, set_begin
from pp_terminal.main import app

FIXTURES = Path(__file__).parent.parent / 'fixtures'


def test_year_of_another_thread_does_not_change_the_default_base_rate() -> None:
    set_begin(datetime(2023, 1, 1))
    other = threading.Thread(target=set_begin, args=(datetime(2024, 1, 1),))  # e.g. the tui resolving another panel while this one runs
    other.start()
    other.join()

    assert _get_base_rate_percent_by_year() == 2.55


class _February(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> '_February':
        return cls(2025, 2, 15)


@pytest.mark.parametrize('valid_month, is_shown', [(2, True), (12, False)])
def test_vap_checks_the_valid_months_of_the_paid_tax_validation_against_today(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                              valid_month: int, is_shown: bool) -> None:
    monkeypatch.setattr('pp_terminal.domain.portfolio_snapshot.datetime', _February)
    config_file = tmp_path / 'config.toml'
    config_file.write_text(f'[tax]\nfiles = ["{FIXTURES / "paid_taxes_kommer.csv"}"]\n\n[commands.validate.securities]\n'
                           f'rules = [{{type = "paid-tax-validation", severity = "warning", valid-months = [{valid_month}]}}]\n', encoding='utf-8')

    result = CliRunner().invoke(app, [
        '--file', str(FIXTURES / 'kommer.ids.xml'),
        '--config', str(config_file),
        '--output', 'json',
        '--no-cache',
        'simulate', 'vap', '--year', '2024', '--base-rate', '2.29', '--tax-rate', '26.375', '--exempt-rate', '0', '--allowance', '0',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert any(row.get('messages') for row in json.loads(result.stdout)) is is_shown
