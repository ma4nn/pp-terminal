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
import json
from pathlib import Path

from textual.color import Color

from pp_terminal.tui import PortfolioTerminalApp
from pp_terminal.utils.helper import format_money

from tests.tui.helpers import _tui, _table, _colored_cells, _backgrounds, _settle, _inspect, _run

_BALANCE_LIMIT = {'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 400.0}]}}}}


def _choose_theme(theme: str) -> None:
    def choose(tui: PortfolioTerminalApp) -> None:
        tui.theme = theme

    _inspect(_tui(), choose)


def test_chosen_theme_is_the_theme_of_the_next_start() -> None:
    _choose_theme('nord')

    assert _inspect(_tui(), lambda tui: tui.theme) == 'nord'


def test_chosen_theme_is_shared_by_all_portfolio_files() -> None:
    _choose_theme('gruvbox')

    assert _inspect(_tui(xml_file='kommer.xml'), lambda tui: tui.theme) == 'gruvbox'


def test_chosen_theme_colors_the_cells() -> None:
    _choose_theme('nord')
    tui = _tui()
    _run(tui)

    assert str(tui.console.get_style('negative')) == tui.get_css_variables()['error'].lower()


def test_unknown_saved_theme_falls_back_to_the_default(tmp_path: Path) -> None:
    (tmp_path / 'pp-terminal').mkdir()
    (tmp_path / 'pp-terminal' / 'tui.json').write_text(json.dumps({'theme': 'bloomberg'}), encoding='utf-8')

    assert _inspect(_tui(), lambda tui: tui.theme) == 'amber'


def test_checked_values_are_colored_in_an_ansi_theme() -> None:
    _choose_theme('ansi-dark')

    assert format_money(500.0, 'EUR') in _inspect(_tui(_BALANCE_LIMIT), lambda app: _colored_cells(_table(app)))


def test_switched_theme_colors_the_cells_already_shown() -> None:
    tui = _tui(_BALANCE_LIMIT)

    async def drive() -> tuple[set[str], str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            for theme in ('nord', 'gruvbox'):
                tui.theme = theme
                await pilot.pause()
            error = tui.get_css_variables()['error']
            return _backgrounds(_table(tui)), error, str(tui.console.get_style('negative'))

    backgrounds, error, negative = asyncio.run(drive())

    assert backgrounds == {Color.parse(error).rich_color.name}
    assert negative == error.lower()
