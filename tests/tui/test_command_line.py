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

import asyncio
import sys

import pytest
from textual.widgets import Input

from pp_terminal.tui import PortfolioTerminalApp

from tests.tui.helpers import _output_text, _table, _line, _active_tab, _messages, _settle, _enter, _inspect, _run


def test_typed_command_shows_its_output(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, 'view securities --in-stock')

    assert 'ACTIVE SECURITIES' in output
    assert 'NVIDIA Corp. 918422 2.0000' in output
    assert 'TOTAL' in output


def test_mnemonic_runs_its_command_with_the_given_options(tui: PortfolioTerminalApp) -> None:
    line, command = _inspect(tui, lambda app: (_line(app), app.query_one('#command', Input).value), 'sec --in-stock')

    assert line == 'view securities --in-stock'
    assert command == ''


def test_command_without_its_optional_argument_shows_its_output(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, 'SELL')

    assert 'SHARE' in output


def test_clicked_tab_runs_its_command(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.click('#menu-1')
            await _settle(tui, pilot)
            return _line(tui), _output_text(tui)

    line, output = asyncio.run(drive())

    assert line == 'view securities'
    assert 'ACTIVE SECURITIES' in output


def test_tab_of_a_typed_command_is_selected(tui: PortfolioTerminalApp) -> None:
    tab = _inspect(tui, _active_tab, 'simulate pmt-outlook --return 4 --end-date 2060-01-01 --expected-return 5 --volatility 15 --paths 10')

    assert tab == 'OUTL'


def test_command_and_option_are_completed(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, keys=(*'view sec', 'right', *' --fields Name,Shares --in-', 'right', 'enter'))

    assert 'ACTIVE SECURITIES' in output
    assert 'NVIDIA Corp. 2.0000' in output
    assert 'Dow Jones' not in output


def test_help_of_a_command_fits_into_the_panel(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, 'view accounts --help')

    assert 'Usage' in output
    assert max(len(line) for line in output.splitlines()) <= 146


@pytest.mark.parametrize('line, message', [
    ('nonsense', "No such command 'nonsense'"),
    ('view nonsense', "No such command 'nonsense'"),
    ('simulate interest --year 2024', 'Missing: Interest Rate (%), enter it in the parameters (F3)'),
    ('--version', '"--version" is not available inside the tui'),
    ('mcp', '"mcp" is not available inside the tui'),
    ("""view accounts --fields '[/x],[A="'""", 'not found'),
], ids=['unknown-command', 'unknown-subcommand', 'missing-value-without-default', 'root-option', 'command-taking-over-the-terminal', 'brackets'])
def test_invalid_command_line_is_reported_instead_of_crashing(tui: PortfolioTerminalApp, line: str, message: str) -> None:
    assert message in _run(tui, line)


def test_questions_are_answered_with_their_default(tui: PortfolioTerminalApp) -> None:
    output, messages = _inspect(tui, lambda app: (_output_text(app), _messages(app)), 'VAP')

    assert 'ESTIMATED TAXES ON VORABPAUSCHALE' in output
    assert 'Tax Rate' not in output + messages


def test_function_key_jumps_to_the_command_line(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[bool, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            _table(tui).focus()
            await pilot.pause()
            has_left = not tui.query_one('#command', Input).has_focus
            await pilot.press('f2')
            await _enter(tui, pilot, 'SEC')  # fails unless the command line is focused
            return has_left, _output_text(tui)

    has_left, output = asyncio.run(drive())

    assert has_left
    assert 'ACTIVE SECURITIES' in output


def test_function_key_reruns_the_command(tui: PortfolioTerminalApp, run_lines: list[str]) -> None:
    _inspect(tui, lambda app: None, keys=('f5',))

    assert run_lines == ['view accounts', 'view accounts']  # on start and once more


def test_function_key_shows_and_hides_the_keys(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[int]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            shown = []
            for _ in range(2):
                await pilot.press('f1')
                await pilot.pause()
                shown.append(len(tui.screen.query('HelpPanel')))
            return shown

    assert asyncio.run(drive()) == [1, 0]


def test_command_chosen_while_another_one_runs_follows_it(tui: PortfolioTerminalApp) -> None:
    stdin = sys.stdin

    output = _run(tui, overlapping_commands=('view accounts', 'view securities'))

    assert 'ACTIVE SECURITIES' in output
    assert sys.stdin is stdin
