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

import copy
import io
import json
import logging
import os
import shlex
import sys
import threading
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, ClassVar, Iterator, cast

import pandas as pd
import typer
from rich.markup import escape
from rich.text import Text
from rich.theme import Theme as RichTheme
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.events import Click, Mount
from textual.geometry import Region
from textual.suggester import Suggester
from textual.theme import Theme
from textual.widget import Widget
from textual.widgets import Button, HelpPanel, Checkbox, Collapsible, DataTable, Footer, Input, Select, Static, Tab, TabbedContent, TabPane, Tabs
from typer import rich_utils
from typer.core import TyperArgument, TyperCommand, TyperGroup, TyperOption
from typer.exceptions import TyperException

from pp_terminal import __version__
from pp_terminal.commands.metadata import CommandMetadata, DrillDown, Link, get_command_metadata
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import RED, THEME, RichOutputStrategy
from pp_terminal.output.table_decorator import TableOptions, camel_case_to_title
from pp_terminal.utils.config import Config
from pp_terminal.utils.helper import footer
from pp_terminal.tui.layout import MAX_PANELS, Layout
from pp_terminal.tui.live import FileWatch
from pp_terminal.tui.panel_mode import PanelMode
from pp_terminal.tui.parameters import Choices, Parameters
from pp_terminal.tui.widgets import Fields, FieldsDialog, ResultChart, ResultTable
from pp_terminal.validation.engine import validate_accounts, validate_securities

_MAX_HISTORY = 50
_RESIZE_STEP = .05
_PANEL_MIN_WIDTH = 40
_PANEL_MIN_HEIGHT = 6
_NOTES_MIN_HEIGHT = 30  # of the terminal, to start with the notes expanded
_POLL_SECONDS = 1.0
_BACKGROUND = 'background'  # its workers do not redirect the process-wide streams


class _TerminalBuffer(io.StringIO):
    _taken_until = 0

    def isatty(self) -> bool:
        return True  # the Rich consoles of the commands keep their colors

    def take_new(self) -> str:
        value = self.getvalue()
        new, self._taken_until = value[self._taken_until:], len(value)
        return new

    def take_prompt(self) -> str:
        value = self.getvalue()
        start = max(value.rfind('\n') + 1, self._taken_until)  # the question just written is the unfinished last line
        self.seek(start)
        self.truncate()
        return value[start:].strip()


_DEFAULT_THEME = 'amber'


def _state_file() -> Path:
    xdg = os.environ.get('XDG_STATE_HOME')
    return (Path(xdg) if xdg else Path.home() / '.local' / 'state') / 'pp-terminal' / 'tui.json'


def _saved_state() -> dict[str, Any]:
    try:
        state = json.loads(_state_file().read_text(encoding='utf-8'))
    except (OSError, ValueError):  # e.g. edited by hand
        return {}
    return state if isinstance(state, dict) else {}


def _portfolios(state: dict[str, Any]) -> dict[str, Any]:
    portfolios = state.get('portfolios')
    return portfolios if isinstance(portfolios, dict) else {}


def _saved_portfolio_state(key: str) -> dict[str, Any]:
    state = _portfolios(_saved_state()).get(key)
    return state if isinstance(state, dict) else {}


def _commands(group: TyperGroup, prefix: str = '') -> Iterator[tuple[str, TyperCommand]]:
    for name, command in group.commands.items():
        if isinstance(command, TyperGroup):
            yield from _commands(command, f'{prefix}{name} ')
        elif get_command_metadata(cast(TyperCommand, command)).is_in_tui:
            yield prefix + name, cast(TyperCommand, command)


def _menu(group: TyperGroup, include_hidden: bool = False) -> list[tuple[str, TyperCommand, CommandMetadata]]:
    entries = [(path, command, get_command_metadata(command)) for path, command in _commands(group)]
    return sorted((entry for entry in entries if include_hidden or entry[2].is_in_menu),
                  key=lambda entry: len(entries) if entry[2].menu_position is None else entry[2].menu_position)


def _mnemonic(path: str, metadata: CommandMetadata) -> str:
    return metadata.mnemonic or path.rpartition(' ')[2].upper()


def _title(command: TyperCommand) -> str:
    return get_command_metadata(command).title or command.get_short_help_str()


class _CommandSuggester(Suggester):  # pylint: disable=too-few-public-methods
    def __init__(self, commands: TyperGroup) -> None:
        super().__init__(case_sensitive=True)  # otherwise an accepted suggestion lowercases the typed values
        self._options = {path: [option for parameter in command.params for option in parameter.opts if option.startswith('--')]
                         for path, command in _commands(commands)}

    async def get_suggestion(self, value: str) -> str | None:
        word = value.rpartition(' ')[2]
        for command, options in self._options.items():
            if command.startswith(value):
                return command

            if value.startswith(f'{command} ') and word.startswith('-'):
                option = next((option for option in options if option.startswith(word)), None)
                return value.removesuffix(word) + option if option else None

        return None


class _TuiOutputStrategy(RichOutputStrategy):
    def __init__(self, show_table: Callable[[pd.DataFrame, TableOptions], None], show_message: Callable[[str], None]) -> None:
        self._show_table = show_table
        self._show_message = show_message

    def hint(self, message: str) -> str:
        self._show_message(super().hint(message))
        return ''

    def warning(self, message: str) -> str:
        self._show_message(super().warning(message))
        return ''

    def text(self, message: str) -> str:
        return '' if message == footer() else super().text(message)  # the app shows the disclaimer once

    def render_violations(self, messages: list[str], is_error: bool, columns: dict[str, bool]) -> Any:
        # the table marks the row and shows them once highlighted
        return {'isError': is_error, 'text': '; '.join(messages), 'columns': {camel_case_to_title(column).upper(): is_column_error for column, is_column_error in columns.items()}} \
            if messages else None  # a tuple would be taken as a MultiIndex by pandas

    def result_table(self, df: pd.DataFrame | None, options: TableOptions) -> Any:
        if df is None or df.empty:
            return super().result_table(df, options)

        self._show_table(df, replace(options, table_hidden_columns=(*options.table_hidden_columns, 'messages')))
        return ()


class _MessageHandler(logging.Handler):
    def __init__(self, take: Callable[[logging.LogRecord], None]) -> None:
        super().__init__(logging.WARNING)
        self._take = take
        thread = threading.get_ident()
        self.addFilter(lambda record: record.thread == thread)  # only the ones of the thread it is made in

    def emit(self, record: logging.LogRecord) -> None:
        self._take(record)


class _Menu(Tabs):
    def __init__(self, commands: TyperGroup) -> None:
        entries = _menu(commands)
        self.paths = {f'menu-{index}': path for index, (path, _, _) in enumerate(entries)}
        tabs = [Tab(_mnemonic(path, metadata), id=tab_id) for tab_id, (path, _, metadata) in zip(self.paths, entries)]
        for tab, (_, command, _) in zip(tabs, entries):
            tab.tooltip = _title(command)
        super().__init__(*tabs, id='menu')
        self.styles.min_width = sum(len(tab.label_text) + 2 for tab in tabs)  # with their padding, the command line shrinks first

    def _on_mount(self, event: Mount) -> None:
        with self.prevent(Tabs.TabActivated):  # the app runs the commands of its panels itself
            super()._on_mount(event)
        event.prevent_default()

    def select(self, path: str) -> None:
        with self.prevent(Tabs.TabActivated):  # the command of the tab runs already
            self.active = next((tab_id for tab_id, tab_path in self.paths.items() if tab_path == path), '')


class _Output(VerticalScroll):
    pass


def _update(output: Widget, widgets: list[Widget], is_in_place: bool, flash: bool) -> None:  # replaced if of another structure now, e.g. an error instead of the tables
    if not is_in_place:  # the children removed before are not gone yet
        output.mount(*widgets)
        return

    shown = list(output.children)
    if len(shown) != len(widgets) or any(type(old) is not type(new) or old.border_title != new.border_title for old, new in zip(shown, widgets)):
        output.remove_children()
        output.mount(*widgets)
        return

    for old, new in zip(shown, widgets):
        if isinstance(old, Static) and isinstance(new, Static):
            old.update(new.content)
        elif isinstance(old, ResultTable) and isinstance(new, ResultTable):
            old.update(new, flash)
        elif isinstance(old, ResultChart) and isinstance(new, ResultChart):
            old.update(new)


class _Reload:  # pylint: disable=too-few-public-methods  # queued, as it must not overlap with the commands
    pass


_RELOAD = _Reload()


class _Panel(Vertical):  # pylint: disable=too-many-instance-attributes
    def __init__(self, line: str, parameters: Parameters) -> None:
        super().__init__()
        self.parameters = parameters
        self.output = _Output()
        self.line = line
        self.path = ''
        self.shown_line = ''  # of the output shown, the line may be queued meanwhile
        self.heading = ''  # the title of its command
        self.messages: list[Text] = []
        self.history: list[str] = []  # the lines left by a drill-down or by opening another command, for going back
        self.updates: list[Widget] = []  # collected while running, the output shown is updated in place if of the same structure
        self.is_updating = False  # the same line runs again, e.g. after loading the file again

    def compose(self) -> ComposeResult:
        yield self.parameters
        yield self.output


class _Results(Widget):
    def __init__(self, panels: Layout[_Panel]) -> None:
        super().__init__(*panels.leaves(), id='results')
        self.panels = panels

    def on_resize(self) -> None:
        self.place()

    def place(self) -> None:
        if not self.content_size.area:
            return

        region = Region(0, 0, *self.content_size)
        placed = [(panel, region) for panel in self.query('_Panel.-active').results(_Panel)] if self.has_class('-zoomed') else self.panels.regions(region)
        for panel, panel_region in placed:
            panel.styles.offset = panel_region.offset
            panel.styles.width, panel.styles.height = panel_region.width, panel_region.height


class _DefaultStdin(io.StringIO):
    def __init__(self, answer: Callable[[], str]) -> None:
        super().__init__()
        self._answer = answer

    def readline(self, *_: Any) -> str:  # type: ignore[override]
        return self._answer()  # the keyboard belongs to the app


class PortfolioTerminalApp(App[None]):  # pylint: disable=too-many-public-methods,too-many-instance-attributes  # textual finds the actions and handlers by their public names
    CSS = """
    #title { height: 1; background: $primary; color: auto; text-style: bold; padding: 0 1; }
    ResultTable { border: solid $border-blurred; border-title-color: $primary; border-title-style: bold; }
    ResultTable:focus { border: solid $border; }
    ResultChart { height: 16; border: solid $border-blurred; border-title-color: $primary; border-title-style: bold; }
    Parameters { height: auto; padding: 0 1; border-bottom: solid $border-blurred; display: none; }  /* only the active panel is edited */
    Parameters:focus-within { border-bottom: solid $border; }
    _Panel.-active Parameters { display: block; }
    _Panel.-active Parameters.-collapsed, _Panel.-active Parameters.-empty { display: none; }
    #navigation { height: 2; }
    #menu { width: 1fr; }
    #command { width: 50; margin-left: 2; color: $accent; }
    .-narrow #command { width: 1fr; }
    Parameters Grid { grid-rows: 1; grid-columns: auto; height: auto; }
    Parameters Horizontal { height: 1; width: auto; }
    Parameters Fields { background: $panel; text-align: left; content-align: left middle; text-style: none; text-wrap: nowrap; text-overflow: ellipsis; }
    Parameters Label { width: auto; margin-right: 1; color: $text-muted; }
    Parameters Input, Parameters SelectCurrent { background: $panel; }
    #results { height: 1fr; overflow: hidden; }
    _Panel { position: absolute; }
    _Output { scrollbar-gutter: stable; padding: 0 1; }
    #results.-split _Panel { border: solid $border-blurred; border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    #results.-split _Panel.-active { border: solid $border; border-title-color: $primary; border-title-style: bold; }
    #results.-arranging _Panel.-active { border: double $accent; border-title-color: $accent; border-title-style: bold; }
    #results.-zoomed _Panel { display: none; }
    #results.-zoomed _Panel.-active { display: block; }
    #results ResultTable { height: auto; }
    #notes { max-height: 14; }
    #notes TabPane, #notes VerticalScroll { padding: 0; height: auto; max-height: 9; }
    #disclaimer { height: 1; color: $text-muted; padding: 0 1; }
    DataTable > .datatable--header { background: $surface; color: $primary; text-style: bold; }
    """

    HORIZONTAL_BREAKPOINTS = [(0, '-narrow'), (107, '-wide')]  # the menu and the full command line fit beside each other

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding('f1', 'keys', 'Keys'),
        Binding('f2', 'go', 'Go'),
        Binding('f3', 'parameters', 'Parameters'),
        Binding('f4', 'fields', 'Fields'),
        Binding('f5', 'rerun', 'Rerun'),
        Binding('f6', 'split', 'Split'),
        Binding('shift+f6', 'split(True)', 'Split below', show=False),
        Binding('f7', 'zoom', 'Zoom'),
        Binding('f8', 'close', 'Close'),
        Binding('f9', 'next', 'Next'),
        Binding('f10', 'quit', 'Quit'),
        Binding('backspace', 'drill_up', 'Back'),  # not while typing, the inputs delete with it
        Binding('ctrl+w', 'panel_mode', 'Arrange panels', show=False, priority=True),  # also while typing, unlike the arrows that edit there
        *(Binding(f'alt+{number}', f'activate({number})', f'Panel {number}', show=False) for number in range(1, MAX_PANELS + 1)),
    ]

    def __init__(self, ctx: typer.Context, watch: FileWatch) -> None:
        super().__init__()
        self._ctx = ctx
        self._validation_summary: str | None = None  # not started yet
        self._queue: list[_Panel | _Reload] = []  # the first one runs, commands must not overlap
        self._watch = watch
        self._loaded_at = datetime.now()
        self._load_failed_at: datetime | None = None
        self._load_messages: list[tuple[bool, str, str]] = []  # logged while loading the file again
        self._is_saving = True
        self._is_reload_due = False
        self._last_lines: dict[str, str] = _saved_portfolio_state(self._portfolio_key).get('lines', {})
        self._choices = Choices.of(ctx.obj.portfolio)

        for theme in [name for name in self.available_themes if name.startswith('ansi-')]:  # their colors cannot be blended, e.g. to tint a cell
            self.unregister_theme(theme)
        cursor, gray, light_gray = '#0050c8', '#555555', '#777777'
        self.register_theme(Theme(name=_DEFAULT_THEME, primary='#fb8b1e', accent='#00d7ff', error=RED, warning='#ffd700', success='green', foreground='#ffffff',
                                  background='#000000', surface='#000000', panel='#1c1c1c', dark=True, variables={
                                      'border-blurred': gray, 'block-cursor-background': cursor, 'block-cursor-foreground': 'white',
                                      'block-cursor-blurred-background': cursor, 'block-cursor-blurred-foreground': 'white',
                                      'scrollbar': gray, 'scrollbar-hover': light_gray, 'scrollbar-active': light_gray,
                                      'scrollbar-background': 'black'}))

    @property
    def _portfolio_key(self) -> str:
        return str(self._ctx.obj.source_file.resolve())

    @property
    def _commands(self) -> TyperGroup:
        return cast(TyperGroup, self._ctx.command)

    def _title_text(self) -> str:
        obj = self._ctx.obj
        loaded = f'LOAD FAILED {self._load_failed_at:%Y-%m-%d %H:%M}' if self._load_failed_at else f'LOADED {self._loaded_at:%Y-%m-%d %H:%M}'
        return f'PP-TERMINAL {__version__} │ {obj.source_file.name} │ {obj.portfolio.base_currency} │ {loaded}'

    def compose(self) -> ComposeResult:
        yield Static(self._title_text(), id='title')
        with Horizontal(id='navigation'):
            yield _Menu(self._commands)
            yield Input(placeholder='GO: ACCT, VAP, … or a command line', suggester=_CommandSuggester(self._commands), id='command', compact=True)
        yield _Results(self._saved_panels())
        with Collapsible(id='notes', collapsed=self.size.height < _NOTES_MIN_HEIGHT), TabbedContent():
            with TabPane('MESSAGES', id='messages'):
                yield VerticalScroll(Static())
            with TabPane('VALIDATION', id='validation'):
                yield DataTable(cursor_type='none', zebra_stripes=True, show_header=False)
        yield Static(footer(), id='disclaimer')
        yield Footer()

    def _saved_panels(self) -> Layout[_Panel]:
        saved = _saved_portfolio_state(self._portfolio_key)
        is_collapsed, start = bool(saved.get('parametersCollapsed', False)), _menu(self._commands)[0][0]

        def panel(data: dict[str, Any]) -> _Panel:
            if not isinstance(data.get('line'), str):
                raise ValueError(f'a panel needs a command line: {data}')
            return self._new_panel(data['line'], is_collapsed)

        try:
            panels = Layout.from_dict(saved['panels'], panel)
            if len(panels.leaves()) <= MAX_PANELS:
                return panels
        except (KeyError, ValueError):  # e.g. edited by hand
            pass
        return Layout(self._new_panel(self._last_lines.get(start, start), is_collapsed))

    def _new_panel(self, line: str, is_collapsed: bool) -> _Panel:
        return _Panel(line, Parameters(self._choices, is_collapsed))  # the panels share the choices

    @property
    def _results(self) -> _Results:
        return self.query_one(_Results)

    @property
    def _panels(self) -> list[_Panel]:
        return self._results.panels.leaves()

    @property
    def _active(self) -> _Panel:
        return self.query_one('_Panel.-active', _Panel)

    @property
    def _is_editing_parameters(self) -> bool:  # not shown again meanwhile, also not while choosing the fields in a dialog
        return self._active.parameters.has_focus_within or len(self.screen_stack) > 1 and not isinstance(self.screen, PanelMode)

    def on_mount(self) -> None:
        self._panels[0].add_class('-active')
        theme = _saved_state().get('theme')
        self.theme = theme if theme in self.available_themes else _DEFAULT_THEME  # e.g. edited by hand
        self.console.push_theme(self._cell_theme())
        self.theme_changed_signal.subscribe(self, self._restyle_cells)

        self.query_one('#command').focus()
        self._count_messages()
        self.call_after_refresh(self._run_panels)  # once their width is known
        self.set_interval(_POLL_SECONDS, self._poll)

    def _run_panels(self) -> None:
        for panel in self._panels:
            self.action_execute(panel.line, panel=panel)

    def _layout(self) -> None:
        results, panels = self._results, self._panels
        results.set_class(len(panels) > 1, '-split')
        for number, panel in enumerate(panels, 1):
            mode = ' │ ARRANGE' if panel.has_class('-active') and results.has_class('-arranging') else ''
            panel.border_title = Content(f'{number} │ {(panel.heading or panel.line).upper()}{mode}')
        results.place()

    def _activate(self, panel: _Panel) -> None:
        if panel is self._active:
            return

        self._active.remove_class('-active')
        panel.add_class('-active')
        self._layout()  # a zoomed one takes the whole place, the panel mode is shown on it
        self._show_parameters()
        self._show_messages()

    def on_click(self, event: Click) -> None:
        # the panel mode lies above the panels
        clicked = self.default_screen.get_widget_at(*event.screen_offset)[0] if isinstance(event.widget, PanelMode) else event.widget
        panel = next((node for node in clicked.ancestors_with_self if isinstance(node, _Panel)), None) if clicked is not None else None
        if panel is not None:
            self._activate(panel)

    def action_activate(self, number: int) -> None:
        panels = self._panels
        if number > len(panels):
            self.bell()
            return

        self._activate(panels[number - 1])
        if not isinstance(self.screen, PanelMode):  # which returns to the widget focused before
            tables = self._active.query(ResultTable)
            (tables.first() if tables else self._active.output).focus()

    def action_next(self) -> None:
        panels = self._panels
        self.action_activate((panels.index(self._active) + 1) % len(panels) + 1)

    def action_panel_mode(self) -> None:
        if isinstance(self.screen, PanelMode):
            self.screen.dismiss()
        elif len(self.screen_stack) == 1:  # e.g. not above a dialog
            focused = self.focused

            def leave(_: None) -> None:
                self._show_panel_mode(False)
                if focused not in self.default_screen.focus_chain:  # e.g. a parameter of a panel no longer active
                    self.action_go()

            self.push_screen(PanelMode(), leave)
            self._show_panel_mode(True)

    def _show_panel_mode(self, is_on: bool) -> None:
        self._results.set_class(is_on, '-arranging')
        self._layout()

    async def action_split(self, is_below: bool = False) -> None:
        region = self._active.region
        if len(self._panels) >= MAX_PANELS or (region.height // 2 < _PANEL_MIN_HEIGHT if is_below else region.width // 2 < _PANEL_MIN_WIDTH):
            self.bell()
            return

        panel = self._new_panel(self._active.line, self._active.parameters.collapsed)
        panel.history = list(self._active.history)
        self._results.panels.split(self._active, panel, is_below)
        await self._results.mount(panel, after=self._active)  # in the order of their numbers
        self._activate(panel)
        self._layout()
        self.action_execute(panel.line, panel=panel)

    async def action_close(self) -> None:
        panels = self._panels
        if len(panels) == 1:
            self.bell()
            return

        panel = self._active
        self._activate(panels[max(panels.index(panel) - 1, 0)] if panel is not panels[0] else panels[1])
        self._queue = self._queue[:1] + [queued for queued in self._queue[1:] if queued is not panel]
        self._results.panels.remove(panel)
        await panel.remove()
        self._layout()
        self._save()

    def action_resize(self, is_vertical: bool, direction: int) -> None:
        if self._results.has_class('-zoomed') or not self._results.panels.resize(self._active, is_vertical, direction * _RESIZE_STEP):
            self.bell()
            return

        self._layout()
        self._save()

    def action_swap(self, x: int, y: int) -> None:
        results, panel = self._results, self._active
        other = None if results.has_class('-zoomed') else results.panels.neighbour(panel, Region(0, 0, *results.content_size), (x, y))
        if other is None:
            self.bell()
            return

        results.panels.swap(panel, other)
        for previous, following in zip(self._panels, self._panels[1:]):  # in the order of their numbers
            results.move_child(following, after=previous)
        self._layout()
        self._save()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == 'parameters':
            return not self._active.parameters.is_empty or None  # None dims the key
        if action == 'fields':
            return self._active.parameters.fields_button is not None or None
        if action == 'drill_up':
            return bool(self._active.history) or None
        return True

    def action_go(self) -> None:
        self.query_one('#command', Input).focus()

    def action_parameters(self) -> None:
        parameters = self._active.parameters
        is_collapsed = not parameters.collapsed
        if is_collapsed and parameters.has_focus_within:
            tables = self._active.query(ResultTable)
            (tables.first() if tables else self._active.output).focus()
        for panel in self._panels:  # a preference, not one of the panel
            panel.parameters.collapsed = is_collapsed
        if not is_collapsed:
            parameters.focus_first()
        self._save()

    def action_fields(self) -> None:
        if (fields := self._active.parameters.fields_button) is not None:
            self._choose_fields(fields)

    def action_drill_up(self) -> None:
        if not self._active.history:
            self.bell()
            return

        self.action_execute(self._active.history.pop(), is_back=True)

    def action_rerun(self) -> None:
        self.action_execute(self._active.line)

    def action_keys(self) -> None:
        if self.screen.query(HelpPanel):
            self.action_hide_help_panel()
        else:
            self.action_show_help_panel()

    def action_zoom(self) -> None:
        self._results.toggle_class('-zoomed')
        self._layout()

    def _save(self) -> None:
        if not self._is_saving:
            return

        state_file = _state_file()
        state = {'lines': self._last_lines, 'panels': self._results.panels.to_dict(lambda panel: {'line': panel.line}), 'parametersCollapsed': self._active.parameters.collapsed}
        try:
            state_file.parent.mkdir(parents=True, exist_ok=True)
            # replaced in one go, so another instance never reads it cut off and drops the other portfolios
            written = state_file.with_name(f'.{state_file.name}.{os.getpid()}')
            saved = _saved_state()
            written.write_text(json.dumps(saved | {'theme': self.theme, 'portfolios': _portfolios(saved) | {self._portfolio_key: state}}), encoding='utf-8')
            os.replace(written, state_file)
        except OSError as e:
            self._is_saving = False  # told once
            self.notify(f'The values entered, the panels and the theme are not remembered: {e}', severity='warning')

    @work(thread=True, group=_BACKGROUND)
    def _list_fields(self) -> None:
        obj = self._ctx.obj
        portfolio = obj.portfolio
        try:
            field_names = {path: metadata.available_fields(portfolio, obj.config, obj.output)
                           for path, command in _commands(self._commands) if (metadata := get_command_metadata(command)).available_fields}
        except Exception as e:  # pylint: disable=broad-exception-caught
            self.call_from_thread(self.notify, f'The fields could not be listed: {e}', severity='error')  # must not take the app down
            return
        self.call_from_thread(self._show_field_names, field_names, portfolio)

    def _show_field_names(self, field_names: dict[str, list[str]], portfolio: Portfolio) -> None:
        if portfolio is not self._ctx.obj.portfolio:  # loaded again meanwhile
            return

        is_changed = field_names.get(self._active.path) != self._choices.field_names.get(self._active.path)  # e.g. not after a save without new attributes
        self._choices.field_names.update(field_names)
        if is_changed and not self._is_editing_parameters:
            self._show_parameters()

    @work(thread=True, group=_BACKGROUND)
    def _validate(self) -> None:
        portfolio, config = cast(Portfolio, self._ctx.obj.portfolio), cast(Config, self._ctx.obj.config)
        names = pd.concat([portfolio.deposit_accounts['name'], portfolio.securities_accounts['name'], portfolio.securities['name']])
        logged: list[tuple[bool, str, str]] = []  # e.g. invalid values in the portfolio
        handler = _MessageHandler(lambda record: logged.append((record.levelno >= logging.ERROR, '', record.getMessage())))
        logger = logging.getLogger('pp_terminal')  # the root logger is swapped while a command runs
        logger.addHandler(handler)
        try:
            snapshot = PortfolioSnapshot(portfolio, datetime.now())
            violations = [(rule.is_error(), str(names.get(entity_id, entity_id)), message)
                          for results in (validate_accounts(portfolio, snapshot, config), validate_securities(portfolio, snapshot, config))
                          for entity_id, result in results.items() for rule, message in result.violations]
        except Exception as e:  # pylint: disable=broad-exception-caught
            violations = [(True, '', f'The validation failed: {e}')]  # must not take the app down
        finally:
            logger.removeHandler(handler)
        self.call_from_thread(self._show_violations, logged + violations, portfolio)

    def _show_violations(self, violations: list[tuple[bool, str, str]], portfolio: Portfolio) -> None:
        if portfolio is not self._ctx.obj.portfolio:  # loaded again meanwhile
            return

        violations = self._load_messages + violations
        table = self.query_one('#validation DataTable', DataTable)
        table.clear(columns=True)
        table.add_columns('', '', '')
        table.add_rows((Text(' ERR ' if is_error else ' WARN ', style='tag.error' if is_error else 'tag.warning'), entity, message)
                       for is_error, entity, message in violations)
        errors = sum(is_error for is_error, _, _ in violations)
        self._validation_summary = f'{errors} errors, {len(violations) - errors} warnings'
        self._count_messages()

    def _count_messages(self) -> None:
        self.query_one('#notes', Collapsible).title = f'NOTES │ MESSAGES {len(self._active.messages)} │ VALIDATION {self._validation_summary or 'waiting…'}'

    def _show_messages(self) -> None:
        self.query_one('#messages Static', Static).update(Text('\n').join(self._active.messages))
        self._count_messages()

    def _cell_theme(self) -> RichTheme:
        # the styles of the command line output, in the colors of the theme
        primary, negative, positive = (self.get_css_variables()[name] for name in ('primary', 'error', 'success'))
        header = f'bold {primary}'
        return RichTheme({**THEME.styles, 'table.header': header, 'table.footer': header, 'negative': negative, 'positive': positive})

    def _restyle_cells(self, _: Theme) -> None:
        self.console.pop_theme()
        self.console.push_theme(self._cell_theme())
        self._save()

    @on(Input.Submitted, '#command')
    def execute_command_line(self, event: Input.Submitted) -> None:
        word, _, rest = event.value.strip().partition(' ')
        path = next((path for path, command in _commands(self._commands) if _mnemonic(path, get_command_metadata(command)) == word.upper()), word)
        if rest:
            self.action_execute(f'{path} {rest}', by_user=True)
        elif word:
            self.action_open(path)
        event.input.clear()

    def on_tabs_tab_activated(self, event: Tabs.TabActivated) -> None:
        self.action_open(self.query_one(_Menu).paths[str(event.tab.id)])

    def action_open(self, path: str) -> None:
        self.action_execute(self._last_lines.get(path, path), by_user=True)

    @on(Input.Submitted, 'Parameters Input')
    @on(Checkbox.Changed, 'Parameters Checkbox')
    @on(Select.Changed, 'Parameters Select')
    def execute_parameters(self) -> None:
        parameters = self._active.parameters
        if (line := parameters.command_line()) != parameters.shown_line:
            self.action_execute(line, from_parameters=True, by_user=True)

    @on(Button.Pressed, 'Parameters Fields')
    def choose_fields(self, event: Button.Pressed) -> None:
        self._choose_fields(cast(Fields, event.button))

    def _choose_fields(self, fields: Fields) -> None:
        def apply(selected: list[str] | None) -> None:
            fields.choose(selected or [])
            self.execute_parameters()

        self.push_screen(FieldsDialog(fields), apply)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        table, source = event.data_table, next((ancestor for ancestor in event.data_table.ancestors if isinstance(ancestor, _Panel)), None)
        if not isinstance(table, ResultTable) or source is None:
            return

        path, _, _, params = self._resolve(source.shown_line)
        drill_down = DrillDown(path, shlex.split(source.shown_line)[len(path.split()):], params, table.source_row(event.cursor_row), self._ctx.obj.portfolio)
        destinations = ((path, destination) for path, _, metadata in _menu(self._commands, include_hidden=True)
                        if metadata.drill_down and (destination := metadata.drill_down(drill_down)) is not None)
        path, args = next(destinations, ('', None))  # the first in menu order, if several commands open for the row
        if isinstance(args, Link):
            if args.is_web:
                self.open_url(args.url)
        elif args is not None:
            self.action_execute(shlex.join([*path.split(), *args]), panel=source)

    def _resolve(self, line: str) -> tuple[str, TyperCommand | TyperGroup, dict[str, Any], dict[str, Any]]:
        ctx, command = self._ctx, self._commands
        names: list[str] = []
        values: dict[str, Any] = {}
        defaults: dict[str, Any] = {}
        try:
            args = shlex.split(line)
            while isinstance(command, TyperGroup) and args and not args[0].startswith('-'):
                name, command, args = command.resolve_command(ctx, args)  # type: ignore[assignment]
                if command is None:  # an unknown subcommand, which resilient parsing does not raise for
                    break
                names.append(str(name))
                ctx = typer.Context(command, info_name=name, parent=ctx, resilient_parsing=True)
            if isinstance(command, TyperCommand):
                values = command.make_parser(ctx).parse_args(list(args))[0]  # the parser consumes the list it is given
                # with the defaults the option callbacks take from the config
                defaults = command.make_context(names[-1], args, parent=ctx.parent, resilient_parsing=True).params
        except (ValueError, TyperException):
            command = self._commands

        return ' '.join(names), command, values, defaults

    def _show_parameters(self, keep_fields: bool = False) -> None:
        parameters = self._active.parameters
        path, command, values, defaults = self._resolve(self._active.line)
        self.query_one(_Menu).select(path)
        self.refresh_bindings()
        if not isinstance(command, TyperCommand):
            return

        if keep_fields:  # the line comes from the fields, which keep their focus
            parameters.show_defaults(defaults)
            parameters.shown_line = parameters.command_line()
        else:
            parameters.show(path, command, values, defaults)

    def action_execute(  # pylint: disable=too-many-arguments,too-many-positional-arguments
            self, line: str, from_parameters: bool = False, panel: _Panel | None = None, by_user: bool = False, is_back: bool = False
    ) -> None:
        panel = panel or self._active
        if not (from_parameters or is_back) and panel.line and line != panel.line:  # going back skips the values tried out in the parameters
            panel.history = [*panel.history, panel.line][-_MAX_HISTORY:]
        panel.path, command, _, _ = self._resolve(line)
        panel.line, panel.heading = line, _title(command) if isinstance(command, TyperCommand) else ''
        panel.parameters.is_empty = not isinstance(command, TyperCommand) or all(parameter.hidden for parameter in cast(list[TyperArgument | TyperOption], command.params))
        if by_user and panel.path:  # e.g. not a drill-down, what its tab opens with again
            self._last_lines[panel.path] = line
        self._save()
        self._layout()
        if panel is self._active:
            self._show_parameters(keep_fields=from_parameters)

        self._enqueue(panel)

    def _enqueue(self, item: _Panel | _Reload) -> None:
        self._queue = self._queue[:1] + [queued for queued in self._queue[1:] if queued is not item] + [item]  # a panel runs its latest line
        if isinstance(item, _Panel):
            item.border_subtitle = 'queued'
        if len(self._queue) == 1:
            self._run_next()

    def _run_next(self) -> None:
        panel = self._queue[0]
        if isinstance(panel, _Reload):
            self._reload()
            return

        panel.is_updating = panel.shown_line == panel.line and bool(panel.output.children)  # e.g. loaded again, not another command
        if panel.is_updating:
            panel.border_subtitle = 'updating…'
        else:
            panel.border_subtitle = ''
            panel.output.loading = True
            panel.output.remove_children()
        panel.shown_line, panel.updates = panel.line, []
        panel.messages.clear()
        if panel is self._active and not panel.is_updating:  # replaced in one go then, so that the panels keep their size
            self._show_messages()
        rich_utils.MAX_WIDTH = panel.output.scrollable_content_region.width or self.size.width  # fits the help into the panel, a split one has no size yet
        self.run_command(panel.line, panel)

    def _finish(self, panel: _Panel) -> None:
        panel.output.loading = False
        panel.border_subtitle = ''
        if panel.is_attached:  # not closed meanwhile
            command = self._resolve(panel.shown_line)[1]
            _update(panel.output, panel.updates, panel.is_updating, not isinstance(command, TyperCommand) or get_command_metadata(command).flashes_changes)
        panel.updates = []
        self._show_messages()
        self._queue.pop(0)
        if self._queue:
            self._run_next()
        elif self._validation_summary is None:
            self._validation_summary = 'running…'
            self._count_messages()
            self._validate()  # only now, as they would slow down the panels shown on start (the GIL lets threads not run in parallel)
            self._list_fields()

    def _poll(self) -> None:
        self._is_reload_due |= self._watch.has_changed()
        # not alongside the background workers either, as they capture the process-wide streams and the log as well
        if self._is_reload_due and not any(worker.group == _BACKGROUND and not worker.is_finished for worker in self.workers):
            self._is_reload_due = False
            self._enqueue(_RELOAD)

    @work(thread=True)
    def _reload(self) -> None:
        logged: list[tuple[bool, str, str]] = []
        handler = _MessageHandler(lambda record: logged.append((record.levelno >= logging.ERROR, '', record.getMessage())))
        logger = logging.getLogger('pp_terminal')
        logger.addHandler(handler)
        try:
            portfolio, error = self._ctx.obj.load(), None
        except Exception as e:  # pylint: disable=broad-exception-caught  # e.g. saved invalid, the results shown stay
            portfolio, error = None, e
        finally:
            logger.removeHandler(handler)
        self.call_from_thread(self._reloaded, portfolio, error, logged)

    def _reloaded(self, portfolio: Portfolio | None, error: Exception | None, logged: list[tuple[bool, str, str]]) -> None:
        if portfolio is None:
            self._load_failed_at = datetime.now()
            self.notify(f'{self._ctx.obj.file.name} could not be loaded again, the results are of before: {error}', severity='error')
        else:
            self._ctx.obj.portfolio, self._loaded_at, self._load_failed_at, self._load_messages = portfolio, datetime.now(), None, logged
            self._choices.update(portfolio)
            if not self._is_editing_parameters:  # its choices, e.g. a security added, the other panels show theirs once activated
                self._show_parameters()
            self._validation_summary = None  # once the panels ran
            self.query_one('#validation DataTable', DataTable).clear(columns=True)
            self._count_messages()
            for panel in self._panels:
                self._enqueue(panel)  # while the reload still runs at the front, so none of them is kept there
        self._queue.pop(0)
        self.query_one('#title', Static).update(self._title_text())
        if self._queue:
            self._run_next()

    @work(thread=True)
    def run_command(self, line: str, panel: _Panel) -> None:
        buffer = _TerminalBuffer()

        def show(text: str, *results: Widget) -> None:
            self.call_from_thread(self._show_output, panel, text, *results)

        def show_message(message: str) -> None:
            panel.messages.append(Text.from_markup(message.strip()))  # here, as invalid markup must not take the app down

        questions: list[str] = []

        def answer() -> str:
            question = buffer.take_prompt().rstrip(': ')
            if question in questions:  # asked again, so there is no default to take
                raise InputError(f'Missing: {question}, enter it in the parameters (F3)')
            questions.append(question)
            return '\n'

        obj = copy.copy(self._ctx.obj)
        obj.output = _TuiOutputStrategy(lambda df, options: show(buffer.take_new(), *(ResultChart(df, options, chart) for chart in options.charts), ResultTable(df, options)),
                                        show_message)

        root = logging.getLogger()
        stdin, sys.stdin = sys.stdin, _DefaultStdin(answer)
        handlers, root.handlers = root.handlers, [_MessageHandler(lambda record: show_message(
            RichOutputStrategy().render_messages([escape(record.getMessage())], record.levelno >= logging.ERROR)))]
        try:
            with redirect_stdout(buffer), redirect_stderr(buffer):
                try:
                    self._invoke(shlex.split(line), obj)
                except typer.Abort:
                    print('Aborted.')
                except Exception as e:  # pylint: disable=broad-exception-caught
                    print(e)  # whatever a command raises must not take the app down
        finally:
            sys.stdin = stdin
            root.handlers = handlers

        show(buffer.take_new())
        self.call_from_thread(self._finish, panel)

    def _show_output(self, panel: _Panel, text: str, *results: Widget) -> None:
        panel.updates += [*([Static(Text.from_ansi(text))] if text.strip() else []), *results]

    def _invoke(self, args: list[str], obj: Any) -> None:
        # would be parsed as an option of pp-terminal itself
        if args[0].startswith('-'):
            raise InputError(f'"{args[0]}" is not available inside the tui')

        name, command, remaining_args = self._commands.resolve_command(self._ctx, args)
        if isinstance(command, TyperCommand) and not get_command_metadata(command).is_in_tui:
            raise InputError(f'"{args[0]}" is not available inside the tui')
        if command is not None:
            command.main(args=remaining_args, prog_name=name, obj=obj, standalone_mode=False)
