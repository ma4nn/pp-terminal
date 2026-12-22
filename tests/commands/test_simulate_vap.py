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
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from pp_terminal.commands.simulate_vap import _get_base_rate_percent_by_year, set_begin
from pp_terminal.main import app
from tests.conftest import KOMMER_FUND_TOML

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
    csv_file = tmp_path / 'paid_taxes.csv'
    csv_file.write_text('isin;year;deemed_income\nUS0231351067;2024;2.4033779\n', encoding='utf-8')
    config_file = tmp_path / 'config.toml'
    config_file.write_text(f'[tax]\nfiles = ["{csv_file}"]\n{KOMMER_FUND_TOML}[commands.validate.securities]\n'
                           f'rules = [{{type = "paid-tax-validation", severity = "warning", valid-months = [{valid_month}]}}]\n', encoding='utf-8')

    result = CliRunner().invoke(app, [
        '--file', str(FIXTURES / 'kommer.ids.xml'),
        '--config', str(config_file),
        '--output', 'json',
        '--no-cache',
        'simulate', 'vap', '--year', '2024', '--base-rate', '2.29', '--tax-rate', '26.375', '--allowance', '0',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert any(row.get('messages') for row in json.loads(result.stdout)) is is_shown


def test_vap_marks_the_securities_whose_paid_tax_deviates_in_that_year(tmp_path: Path) -> None:
    csv_file = tmp_path / 'paid_taxes.csv'
    csv_file.write_text('isin;year;deemed_income\nUS0231351067;2023;0.1\nUS0231351067;2024;2.4033779\n', encoding='utf-8')  # Amazon, only 2023 deviates
    config_file = tmp_path / 'config.toml'
    config_file.write_text(f'[tax]\nfiles = ["{csv_file}"]\n{KOMMER_FUND_TOML}[commands.validate.securities]\n'
                           'rules = [{type = "paid-tax-validation", severity = "warning", tolerance = 0.001}]\n', encoding='utf-8')

    result = CliRunner().invoke(app, [
        '--file', str(FIXTURES / 'kommer.ids.xml'),
        '--config', str(config_file),
        '--output', 'json',
        '--no-cache',
        'simulate', 'vap', '--year', '2024', '--base-rate', '2.29', '--tax-rate', '26.375', '--allowance', '0',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    messages = {row['name']: row['messages'] for row in json.loads(result.stdout)}
    assert 'Amazon.com Inc.' not in messages  # no fund
    assert messages['iShares Core MSCI Europe UCITS ETF EUR (Dist)'] == {
        'severity': 'warning', 'text': 'unexpected/missing paid tax values: 2024 (calc: 0.39, csv: 0.00, +inf%)'}  # not the other years


def test_vap_without_paid_tax_validation_has_no_messages() -> None:
    result = CliRunner().invoke(app, [
        '--file', str(FIXTURES / 'kommer.ids.xml'),
        '--config', str(FIXTURES / 'kommer_funds.toml'),
        '--output', 'json',
        '--no-cache',
        'simulate', 'vap', '--year', '2024', '--base-rate', '2.29', '--tax-rate', '26.375', '--allowance', '0',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert json.loads(result.stdout)
    assert all('messages' not in row for row in json.loads(result.stdout))


@pytest.mark.parametrize('tax_config, hinted', [('fund-taxonomy = "Anlagekategorien"\n[tax.exemption-rates]\nFremdkapital = 0\n', False), ('', True)])
def test_vap_hints_at_the_fund_taxonomy_only_without_one(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tax_config: str, hinted: bool) -> None:
    monkeypatch.chdir(FIXTURES)
    config = tmp_path / 'config.toml'
    config.write_text(f'[tax]\n{tax_config}', encoding='utf-8')

    result = CliRunner().invoke(app, [
        '--file', 'kommer.ids.xml', '--config', str(config), '--output', 'table', '--no-cache',
        'simulate', 'vap', '--year', '2024', '--base-rate', '2.29', '--tax-rate', '26.375', '--allowance', '0'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert ('fund-taxonomy' in result.output) is hinted
    assert ('Amazon' in result.output) is hinted  # no fund, as it is not assigned to a category with an exempt rate
    assert 'iShares' in result.output


def test_vap_shows_the_exempt_rate_of_each_fund_also_if_zero() -> None:
    arguments = ['--file', str(FIXTURES / 'kommer.ids.xml'), '--config', str(FIXTURES / 'kommer.toml'), '--no-cache']
    command = ['simulate', 'vap', '--year', '2024', '--base-rate', '2.29', '--tax-rate', '26.375', '--allowance', '0']

    records = json.loads(CliRunner().invoke(app, [*arguments, '--output', 'json', *command]).stdout)
    table = CliRunner().invoke(app, [*arguments, '--output', 'table', *command]).output

    assert {row['wkn']: row['exemptRate'] for row in records if row['wkn']} == {
        'ETF013': 30.0, 'A0RL83': 0.0, 'A0MZWQ': 30.0, 'A2DK6R': 0.0, 'A0HGWC': 30.0, 'A0J201': 30.0}
    assert table.count('30%') == 4 and table.count(' 0%') == 2  # not in the total and the account balance


@pytest.mark.parametrize('year, outdated', [('2024', False), ('2025', True)])
def test_vap_warns_on_outdated_year_end_prices(caplog: pytest.LogCaptureFixture, year: str, outdated: bool) -> None:
    xml_file = FIXTURES / 'kommer.ids.xml'  # its prices end on 2025-01-20

    with caplog.at_level(logging.WARNING, logger='pp_terminal.commands.simulate_vap'):
        result = CliRunner().invoke(app, [
            '--file', str(xml_file), '--config', str(FIXTURES / 'kommer_funds.toml'), '--output', 'csv', '--no-cache',
            'simulate', 'vap', '--year', year, '--base-rate', '2.29', '--tax-rate', '26.375', '--allowance', '0'
        ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert ('outdated prices on 2025-12-31' in caplog.text) is outdated
    assert ('iShares MSCI EM UCITS ETF (Dist) (2025-01-20)' in caplog.text) is outdated
