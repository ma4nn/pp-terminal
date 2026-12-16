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

import pytest
from textual.color import Color

from pp_terminal.exceptions import InputError
from pp_terminal.utils.helper import format_money

from tests.tui.helpers import _tui, _table, _colored_cells, _backgrounds, _settle, _inspect, _run

_BALANCE_LIMIT = {'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 400.0}]}}}}


def test_configured_theme_colors_the_cells() -> None:
    tui = _tui({'tui': {'theme': 'nord'}})
    _run(tui)

    assert tui.theme == 'nord'
    assert str(tui.console.get_style('negative')) == tui.get_css_variables()['error'].lower()


def test_unknown_theme_is_rejected() -> None:
    with pytest.raises(InputError, match='tui theme "bloomberg" not found'):
        _tui({'tui': {'theme': 'bloomberg'}})


def test_checked_values_are_colored_in_an_ansi_theme() -> None:
    tui = _tui({'tui': {'theme': 'ansi-dark'}} | _BALANCE_LIMIT)

    assert format_money(500.0, 'EUR') in _inspect(tui, lambda app: _colored_cells(_table(app)))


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
