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

from datetime import date
from pathlib import Path
from typing import Self

import pytest

from pp_terminal.tui import PortfolioTerminalApp

from tests.tui.helpers import _tui


@pytest.fixture(autouse=True)
def isolate_saved_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path))


class _Today(date):
    @classmethod
    def today(cls) -> Self:
        return cls(2026, 6, 1)


@pytest.fixture(autouse=True)
def default_to_a_year_with_prices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('pp_terminal.utils.helper.date', _Today)  # the fixtures hold no prices after January 2025


@pytest.fixture(name='tui')
def provide_tui() -> PortfolioTerminalApp:
    return _tui()


@pytest.fixture(name='run_lines')
def record_run_lines(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    lines: list[str] = []
    run_command = tui.run_command

    def recorded(line: str, panel: object) -> object:
        lines.append(line)
        return run_command(line, panel)

    monkeypatch.setattr(tui, 'run_command', recorded)
    return lines
