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

import pytest
from textual.widgets import Collapsible, Static, Tab

from pp_terminal import __version__
from pp_terminal.exceptions import InputError
from pp_terminal.tui import PortfolioTerminalApp

from tests.tui.helpers import _tui, _output_text, _run, _inspect


def test_start_shows_the_accounts(tui: PortfolioTerminalApp) -> None:
    output = _run(tui)

    assert 'BALANCES ON ACTIVE ACCOUNTS' in output
    assert 'Tagesgeld' in output


def test_start_with_an_empty_portfolio_shows_no_data() -> None:
    output = _run(_tui(xml_file='empty.ids.xml'))

    assert 'No data' in output


def test_menu_lists_the_commands_by_mnemonic(tui: PortfolioTerminalApp) -> None:
    labels = _inspect(tui, lambda app: [str(tab.label) for tab in app.query('#menu Tab').results(Tab)])

    assert labels[:2] == ['ACCT', 'SEC']
    assert 'VAP' in labels
    assert not {'VAL', 'VALIDATE', 'INIT', 'EXPORT', 'MCP'} & set(labels)


def test_title_shows_the_version(tui: PortfolioTerminalApp) -> None:
    title = _inspect(tui, lambda app: str(app.query_one('#title', Static).render()))

    assert title.startswith(f'PP-TERMINAL {__version__} │ kommer.ids.xml')


def test_disclaimer_is_shown_once_instead_of_per_output(tui: PortfolioTerminalApp) -> None:
    output, disclaimer = _inspect(tui, lambda app: (_output_text(app), str(app.query_one('#disclaimer', Static).render())))

    assert 'non-binding' not in output
    assert disclaimer.startswith('All results are non-binding')


def test_fields_of_the_start_are_chosen_from_the_list_once_listed(tui: PortfolioTerminalApp) -> None:
    assert _inspect(tui, lambda app: len(app.query('_Panel.-active Parameters Button'))) == 1


def test_failing_field_list_does_not_close_the_tui(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def prepare_accounts_df(*_: object, **__: object) -> None:
        raise InputError('broken accounts')

    monkeypatch.setattr('pp_terminal.commands.view_accounts.prepare_accounts_df', prepare_accounts_df)

    assert _inspect(tui, lambda app: app.is_running)


@pytest.mark.parametrize('height, is_collapsed', [(24, True), (40, False)])
def test_notes_leave_the_most_rows_to_the_results(tui: PortfolioTerminalApp, height: int, is_collapsed: bool) -> None:
    def look(app: PortfolioTerminalApp) -> tuple[bool, int, int]:
        notes = app.query_one('#notes', Collapsible)
        return notes.collapsed, notes.outer_size.height, app.query_one('#results').size.height

    collapsed, notes, results = _inspect(tui, look, size=(80, height))

    assert collapsed == is_collapsed
    assert results > notes * 2


@pytest.mark.parametrize('width, command_width', [(80, 23), (106, 49), (107, 50), (160, 50)])
def test_command_line_is_aligned_to_the_right_beside_the_menu(tui: PortfolioTerminalApp, width: int, command_width: int) -> None:
    menu_end, command = _inspect(tui, lambda app: (max(tab.region.right for tab in app.query('#menu Tab')), app.query_one('#command').region), size=(width, 24))

    assert menu_end < command.x
    assert (command.right, command.width) == (width, command_width)
