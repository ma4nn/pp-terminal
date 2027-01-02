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

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import ModalScreen
from textual.widgets import Footer

from pp_terminal.tui.layout import MAX_PANELS


class PanelMode(ModalScreen[None]):
    """Arranges the panels of the screen below, until it is left"""

    DEFAULT_CSS = 'PanelMode { background: transparent; }'

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding('escape,enter', 'dismiss', 'Done'),
        Binding('right', 'app.resize(False, 1)', 'Wider'),
        Binding('left', 'app.resize(False, -1)', 'Narrower'),
        Binding('down', 'app.resize(True, 1)', 'Taller'),
        Binding('up', 'app.resize(True, -1)', 'Shorter'),
        Binding('shift+right', 'app.swap(1, 0)', 'Swap right', show=False),
        Binding('shift+left', 'app.swap(-1, 0)', 'Swap left', show=False),
        Binding('shift+down', 'app.swap(0, 1)', 'Swap down', show=False),
        Binding('shift+up', 'app.swap(0, -1)', 'Swap ⇧+←↑↓→'),
        Binding('v', 'app.split', 'Split beside'),
        Binding('s', 'app.split(True)', 'Split below'),
        Binding('z', 'app.zoom', 'Zoom'),
        Binding('tab', 'app.next', 'Next'),
        *(Binding(f'alt+{number}', f'app.activate({number})', f'Panel {number}', show=False) for number in range(1, MAX_PANELS + 1)),
    ]

    def compose(self) -> ComposeResult:
        yield Footer()
