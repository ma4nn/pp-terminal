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

from textual.binding import Binding, BindingType
from textual.events import Key
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Input

from pp_terminal.tui.layout import MAX_PANELS


class PanelMode(Widget):
    """Takes all keys while the panels are arranged, until it is left"""

    DEFAULT_CSS = 'PanelMode { width: 0; height: 0; }'

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding('escape,enter', 'leave', 'Done'),
        Binding('right', "arrange('resize(False, 1)')", 'Wider'),
        Binding('left', "arrange('resize(False, -1)')", 'Narrower'),
        Binding('down', "arrange('resize(True, 1)')", 'Taller'),
        Binding('up', "arrange('resize(True, -1)')", 'Shorter'),
        Binding('shift+right', "arrange('swap(1, 0)')", 'Swap right', show=False),
        Binding('shift+left', "arrange('swap(-1, 0)')", 'Swap left', show=False),
        Binding('shift+down', "arrange('swap(0, 1)')", 'Swap down', show=False),
        Binding('shift+up', "arrange('swap(0, -1)')", 'Swap ⇧+←↑↓→'),
        Binding('v', "arrange('split')", 'Split beside'),
        Binding('s', "arrange('split(True)')", 'Split below'),
        Binding('z', "arrange('zoom')", 'Zoom'),
        Binding('tab', "arrange('next')", 'Next'),
        *(Binding(f'alt+{number}', f"arrange('activate({number})')", f'Panel {number}', show=False) for number in range(1, MAX_PANELS + 1)),
    ]

    _KEYS = {key for binding in BINDINGS if isinstance(binding, Binding) for key in binding.key.split(',')}

    class Changed(Message):
        def __init__(self, is_on: bool) -> None:
            super().__init__()
            self.is_on = is_on

    def __init__(self, fallback: str) -> None:
        super().__init__()
        self.is_on = False
        self.is_arranging = False  # one of its actions runs
        self._fallback = fallback  # focused when the widget focused before is gone or hidden
        self._focused_before: Widget | None = None

    def allow_focus(self) -> bool:
        return self.is_on  # the tab key would get stuck in it otherwise

    def enter(self) -> None:
        if self.is_on:
            return

        self.is_on, self._focused_before = True, self.app.focused
        self.focus()
        self.post_message(self.Changed(True))

    def leave(self) -> None:
        if not self.is_on:
            return

        self.is_on = False
        self.post_message(self.Changed(False))
        before = self._focused_before
        if before is None or before not in self.app.screen.focus_chain:  # e.g. a parameter of a panel no longer active
            before = self.app.query_one(self._fallback)
        selection = before.selection if isinstance(before, Input) else None
        before.focus()
        if selection is not None:  # after the focus, which selects the whole input
            self.app.call_later(before.call_later, setattr, before, 'selection', selection)

    def on_key(self, event: Key) -> None:
        if event.key not in self._KEYS:
            event.stop()
            event.prevent_default()
            self.app.bell()

    def on_blur(self) -> None:
        if self.is_on:  # e.g. a table clicked to choose its panel
            self.call_later(self.focus)

    def action_leave(self) -> None:
        self.leave()

    async def action_arrange(self, action: str) -> None:
        self.is_arranging = True  # unlike its keys, the ones of the app are off meanwhile
        try:
            await self.app.run_action(action)
        finally:
            self.is_arranging = False
