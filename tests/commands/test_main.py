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

import json
import logging
import os
import subprocess  # nosec B404
import sys
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import pytest
from _pytest.fixtures import TopRequest
from typer.testing import CliRunner

from pp_terminal.data.ecb_exchange_rates import exchange_rates_of
from pp_terminal.main import app
from pp_terminal.tui import PortfolioTerminalApp


def test_should_print_version() -> None:
    runner = CliRunner()

    result = runner.invoke(app, ['--version'])

    assert result.exit_code == 0
    assert f'version: {version("pp-terminal")}' in result.output

def test_should_abort_without_traceback_on_malformed_xml(request: TopRequest, caplog: pytest.LogCaptureFixture) -> None:
    runner = CliRunner()
    xml_file = request.path.parent.parent / 'fixtures' / 'invalid.xml'

    with caplog.at_level(logging.CRITICAL):
        result = runner.invoke(app, ['--file', str(xml_file), 'view', 'accounts'])

    assert result.exit_code != 0
    assert 'unable to import the Portfolio Performance xml file' in caplog.text
    assert 'Traceback' not in result.output


def test_should_print_help_without_command_and_file() -> None:
    result = CliRunner().invoke(app, [])

    assert result.exit_code == 2
    assert 'Usage:' in result.output


def test_should_print_help_without_command_when_not_on_a_terminal(request: TopRequest) -> None:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'

    result = CliRunner().invoke(app, ['--file', str(xml_file)])

    assert result.exit_code == 2
    assert 'Usage:' in result.output


def test_should_start_the_tui_without_command(request: TopRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[PortfolioTerminalApp] = []
    monkeypatch.setattr('pp_terminal.main.is_interactive', lambda: True)
    monkeypatch.setattr(PortfolioTerminalApp, 'run', lambda tui: started.append(tui))  # pylint: disable=unnecessary-lambda
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'

    result = CliRunner().invoke(app, ['--file', str(xml_file)])

    assert result.exit_code == 0
    assert len(started) == 1


def test_should_serve_the_file_with_the_mcp_command(request: TopRequest) -> None:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'

    with patch('mcp.server.mcpserver.MCPServer.run') as run:
        result = CliRunner().invoke(app, ['--file', str(xml_file), 'mcp'])

    assert result.exit_code == 0
    run.assert_called_once_with(transport='stdio')


def test_commands_start_without_loading_what_only_single_ones_need() -> None:
    """The MCP server, the terminal app, the Excel output and the anonymizer took about a third of the start time."""
    code = 'import sys, pp_terminal.main; print(*sorted({"mcp", "textual", "openpyxl", "faker"} & set(sys.modules)))'

    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)  # nosec B603

    assert result.stdout.strip() == ''


def test_starts_with_a_locale_that_is_not_installed() -> None:
    result = subprocess.run([sys.executable, '-m', 'pp_terminal.main', '--version'], capture_output=True, text=True, check=False,  # nosec B603
                            env={**os.environ, 'LC_ALL': 'xx_XX.UTF-8'})

    assert result.returncode == 0, result.stderr
    assert version('pp-terminal') in result.stdout


_ECB_FEED = (
    b'<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
    b'<Cube><Cube time="2020-01-02"><Cube currency="USD" rate="1.25"/><Cube currency="GBP" rate="0.8"/></Cube></Cube></gesmes:Envelope>'
)


def _pmt_start_capital(request: TopRequest, *options: str) -> tuple[float, str]:
    fixtures_dir = request.path.parent.parent / 'fixtures'
    result = CliRunner().invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'), '--output', 'json', *options,
        'simulate', 'pmt', '--return', '5', '--end-date', '2056-01-01', '--tax-rate', '26.375',
    ])
    assert result.exit_code == 0, f"Command failed with: {result.output}"
    return json.loads(result.stdout)[0]['startCapital'], result.output


def test_values_in_other_currencies_are_converted_with_the_ecb_exchange_rates(request: TopRequest) -> None:
    """The sample holds 16471.99 EUR, 2000 GBP and 4892 USD."""
    with patch('pp_terminal.main.exchange_rates_of', exchange_rates_of), patch('pp_terminal.data.ecb_exchange_rates.fetch', return_value=_ECB_FEED):
        start_capital, output = _pmt_start_capital(request)

    assert start_capital == pytest.approx(16471.99 + 2000 / 0.8 + 4892 / 1.25)
    assert 'without conversion' not in output


@pytest.mark.parametrize('use_config', [False, True])
def test_exchange_rates_are_not_loaded_if_switched_off(request: TopRequest, tmp_path: Path, use_config: bool) -> None:
    config_file = tmp_path / 'config.toml'
    config_file.write_text('exchange-rates = false', encoding='utf-8')

    with patch('pp_terminal.main.exchange_rates_of') as load:
        start_capital, _ = _pmt_start_capital(request, *(('--config', str(config_file)) if use_config else ('--no-exchange-rates',)))

    load.assert_not_called()
    assert start_capital == pytest.approx(16471.99 + 2000 + 4892)


def test_the_option_overrides_the_config_for_exchange_rates(request: TopRequest, tmp_path: Path) -> None:
    config_file = tmp_path / 'config.toml'
    config_file.write_text('exchange-rates = false', encoding='utf-8')

    with patch('pp_terminal.main.exchange_rates_of', exchange_rates_of), patch('pp_terminal.data.ecb_exchange_rates.fetch', return_value=_ECB_FEED):
        start_capital, _ = _pmt_start_capital(request, '--config', str(config_file), '--exchange-rates')

    assert start_capital == pytest.approx(16471.99 + 2000 / 0.8 + 4892 / 1.25)


def test_exchange_rates_are_not_loaded_by_a_command_converting_nothing(request: TopRequest) -> None:
    fixtures_dir = request.path.parent.parent / 'fixtures'

    with patch('pp_terminal.main.exchange_rates_of') as load:
        result = CliRunner().invoke(app, ['--file', str(fixtures_dir / 'kommer.ids.xml'), '--output', 'json', 'view', 'accounts'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    load.assert_not_called()
