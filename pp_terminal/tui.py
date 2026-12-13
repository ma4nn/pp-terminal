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

import copy
import io
import json
import logging
import os
import shlex
import sys
import threading
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field as dataclass_field, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable, ClassVar, Iterator, cast

import pandas as pd
import typer
from rich.markup import escape
from rich.style import StyleType
from rich.table import Column
from rich.text import Text
from rich.theme import Theme as RichTheme
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.color import Color
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.events import Mount, Resize
from textual.message import Message
from textual.screen import ModalScreen
from textual.suggester import Suggester
from textual.theme import Theme
from textual.widget import Widget
from textual.widgets import Button, HelpPanel, Checkbox, Collapsible, DataTable, Footer, Input, Label, Select, SelectionList, Static, Tab, TabbedContent, TabPane, Tabs
from typer import rich_utils
from typer.core import TyperArgument, TyperCommand, TyperGroup, TyperOption
from typer.exceptions import TyperException

from pp_terminal import __version__
from pp_terminal.commands.metadata import CommandMetadata, DrillDown, Link, get_command_metadata
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import AMBER, RED, THEME, RichOutputStrategy
from pp_terminal.data.filters import drop_empty_values
from pp_terminal.output.table_decorator import TableOptions, camel_case_to_title
from pp_terminal.utils.config import Config
from pp_terminal.utils.helper import footer
from pp_terminal.validation.engine import validate_accounts, validate_securities

_MAX_PANELS = 4
_PANEL_MIN_WIDTH = 80
_INPUT_WIDTH = 14
_CHOICE_WIDTH = 24
_PARAMETER_GUTTER = 2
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


def _state_file() -> Path:
    xdg = os.environ.get('XDG_STATE_HOME')
    return (Path(xdg) if xdg else Path.home() / '.local' / 'state') / 'pp-terminal' / 'tui.json'


def _saved_state() -> dict[str, dict[str, Any]]:
    try:
        return cast(dict[str, dict[str, Any]], json.loads(_state_file().read_text(encoding='utf-8')))
    except (OSError, ValueError):  # e.g. cut off by another instance writing it at the same time
        return {}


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


class _ResultTable(DataTable[Text]):
    def __init__(self, df: pd.DataFrame, options: TableOptions) -> None:
        super().__init__(cursor_type='row', zebra_stripes=True)
        self._df = df
        self._options = options
        self._sorted_by = ''
        self._is_shown = df.index.isin(df.index)  # the table leaves out the empty rows
        self.messages: list[Any] = []  # of the rows shown
        self.border_title = Content(options.title.upper())  # plain content, a str would be parsed as markup
        self.border_subtitle = Content(options.caption)

    def on_mount(self) -> None:
        self._fill()
        self.app.theme_changed_signal.subscribe(self, lambda _: self._fill())  # its marked cells take the colors of the theme

    def _fill(self) -> None:
        if self._df.empty:
            return

        # formatted like the command line output
        _, table, _ = RichOutputStrategy().result_table(self._df, self._options)

        # the table drops the empty rows
        shown = self._df.drop(columns=list(self._options.table_hidden_columns), errors='ignore').pipe(drop_empty_values, self._options.keep_columns)
        self._is_shown = self._df.index.isin(shown.index)
        has_messages = 'messages' in self._df.columns and self._df['messages'].notna().any()
        body_length = self._is_shown.sum() - self._options.footer_lines  # the total and footer rows have none
        self.messages = self._df.loc[self._is_shown, 'messages'].tolist()[:body_length] if has_messages else []
        markers = [Text('▌', style='message.error' if message['isError'] else 'message.warning') if isinstance(message, dict) else Text() for message in self.messages]
        colors = self.app.get_css_variables()

        def cell(markup: str, row_style: StyleType | None, column: Column, index: int) -> Text:
            message = self.messages[index] if index < len(self.messages) else None
            is_error = message['columns'].get(str(column.header)) if isinstance(message, dict) else None
            text = Text.from_markup(markup, style=row_style or '', justify=column.justify)
            if is_error is None:
                return text
            # e.g. the color of a negative value could match the background
            background = Color.parse(colors['error' if is_error else 'warning'])
            return Text(text.plain, style=f"{row_style or ''} {background.get_contrast_text().rich_color.name} on {background.rich_color.name}", justify=column.justify)

        self.clear(columns=True)
        for column in ([Text()] if markers else []) + [Text(str(column.header), justify=column.justify) for column in table.columns]:
            self.add_column(column)
        for index, (row, values) in enumerate(zip(table.rows, zip(*(column.cells for column in table.columns)))):
            self.add_row(*([markers[index] if index < len(markers) else Text()] if markers else []),
                         *(cell(str(value), row.style, column, index) for value, column in zip(values, table.columns)))
        if table.show_footer:
            self.add_row(*([Text()] if markers else []),
                         *(Text.from_markup(str(column.footer), style='table.footer', justify=column.justify) for column in table.columns))

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        message = self.messages[event.cursor_row] if event.cursor_row < len(self.messages) else None
        self.border_subtitle = Content.from_rich_text(Text.from_markup(RichOutputStrategy().render_messages([message['text']], message['isError'])), self.app.console) \
            if message else Content(self._options.caption)  # below its rows, instead of the caption

    def source_row(self, row: int) -> pd.Series:
        is_body_row = row < self._is_shown.sum() - self._options.footer_lines
        return self._df.reset_index()[self._is_shown].iloc[row] if is_body_row else pd.Series()

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        header = event.label.plain
        ascending = self._sorted_by != header  # a second click on the same header reverses
        self._sorted_by = header if ascending else ''

        body_length = len(self._df) - self._options.footer_lines
        body = self._df.iloc[:body_length]
        column = next((column for column in body.columns if camel_case_to_title(str(column)).upper() == header), None)
        body = body.sort_index(ascending=ascending) if column is None else body.sort_values(column, ascending=ascending)
        self._df = pd.concat([body, self._df.iloc[body_length:]])
        self._fill()


def _default_text(value: Any, parameter: TyperArgument | TyperOption) -> str:
    if isinstance(value, datetime):
        return value.strftime((getattr(parameter.type_descriptor.parameter_info, 'formats', None) or ['%Y-%m-%d'])[0])
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, float):
        return str(round(value, 6))  # e.g. 26.375 instead of 26.375000000000004
    if isinstance(value, (list, tuple)):
        return ','.join(_default_text(item, parameter) for item in value)

    return '' if value is None else str(value)


def _long_option(parameter: TyperArgument | TyperOption) -> str:
    return max(parameter.opts, key=len)


class _Fields(Button):
    def __init__(self, names: list[str], selected: list[str]) -> None:
        super().__init__(compact=True)
        self.names = names
        self.choose(selected)

    def choose(self, selected: list[str]) -> None:
        self.selected = selected
        self.label = ', '.join(selected) or 'default'


class _FieldsDialog(ModalScreen[list[str]]):
    DEFAULT_CSS = """
    _FieldsDialog { align: center middle; }
    _FieldsDialog SelectionList { width: 60; height: auto; max-height: 90%; border: solid $border; border-title-color: $primary; border-subtitle-color: $text-muted; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding('escape', 'apply', 'Apply')]

    def __init__(self, fields: _Fields) -> None:
        super().__init__()
        self._names = fields.names
        self._selected = fields.selected

    def compose(self) -> ComposeResult:
        fields = SelectionList[str](*((name, name, name in self._selected) for name in self._names))
        fields.border_title = 'FIELDS'
        fields.border_subtitle = 'space: tick, esc: apply'
        yield fields

    def action_apply(self) -> None:
        selected = self.query_one(SelectionList).selected
        self.dismiss([name for name in self._names if name in selected])


@dataclass(frozen=True)
class _Choices:
    values: dict[str, pd.Series]
    attribute_columns: dict[str, str]
    field_names: dict[str, list[str]] = dataclass_field(default_factory=dict)  # listed in the background, until then the fields are typed


class _Parameters(Vertical):
    def __init__(self, choices: _Choices, collapsed: bool) -> None:
        super().__init__(classes='-collapsed -empty' if collapsed else '-empty')
        self._choices = choices
        self._command_path = ''
        self._fields: list[tuple[TyperArgument | TyperOption, Widget]] = []
        self.shown_line = ''  # of the values shown, an untouched field must not rerun the command

    @property
    def collapsed(self) -> bool:
        return self.has_class('-collapsed')

    @collapsed.setter
    def collapsed(self, collapsed: bool) -> None:
        self.set_class(collapsed, '-collapsed')

    @property
    def is_empty(self) -> bool:
        return self.has_class('-empty')

    @is_empty.setter
    def is_empty(self, is_empty: bool) -> None:
        self.set_class(is_empty, '-empty')

    def show(self, command_path: str, command: TyperCommand, values: dict[str, Any], defaults: dict[str, Any]) -> None:
        self._command_path = command_path
        self._fields = [(parameter, self._field(parameter, values.get(str(parameter.name)), defaults[str(parameter.name)]))
                        for parameter in cast(list[TyperArgument | TyperOption], command.params) if not parameter.hidden]
        self.is_empty = not self._fields

        self.remove_children()
        grid = Grid(*(field if isinstance(field, Checkbox) else Horizontal(Label(self._label(parameter)), field) for parameter, field in self._fields))
        grid.styles.grid_gutter_vertical = _PARAMETER_GUTTER  # between the columns
        grid.styles.grid_size_columns = self._columns()  # one line, unless the panel is too narrow
        self.mount(grid)
        presets = [(field, values[str(parameter.name)]) for parameter, field in self._fields if isinstance(field, Select) and values.get(str(parameter.name)) is not None]
        self.shown_line = self.command_line()
        self.call_after_refresh(self._preset, presets)

    def _columns(self) -> int:
        widths = [len(self._label(parameter)) + (4 if isinstance(field, Checkbox) else 1 + int(field.styles.width.value if field.styles.width else 0))
                  for parameter, field in self._fields]
        available = self.content_size.width
        if not available:
            return max(1, len(widths))
        return next((count for count in range(len(widths), 1, -1)
                     if sum(max(widths[column::count]) for column in range(count)) + _PARAMETER_GUTTER * (count - 1) <= available), 1)

    def on_resize(self) -> None:
        for grid in self.query(Grid):
            grid.styles.grid_size_columns = self._columns()

    @property
    def fields_button(self) -> _Fields | None:
        return next((field for _, field in self._fields if isinstance(field, _Fields)), None) if not self.is_empty else None

    def focus_first(self) -> None:
        if self._fields:
            self.call_after_refresh(self._fields[0][1].focus)

    def _preset(self, presets: list[tuple[Select[str], str]]) -> None:
        # a Select takes its value once mounted, no change by the user
        for field, value in presets:
            with field.prevent(Select.Changed):
                field.value = value
        self.shown_line = self.command_line()

    def show_defaults(self, defaults: dict[str, Any]) -> None:
        for parameter, field in self._fields:
            default = _default_text(defaults[str(parameter.name)], parameter)
            if isinstance(field, Input):
                field.placeholder = default
            elif isinstance(field, Select):
                field.prompt = default or 'all'

    @staticmethod
    def _label(parameter: TyperArgument | TyperOption) -> str:
        return _long_option(parameter).lstrip('-').replace('-', ' ').replace('_', ' ').capitalize()

    def _field(self, parameter: TyperArgument | TyperOption, value: Any, default: Any) -> Widget:
        annotation = parameter.type_descriptor.annotation
        choices = self._choices.values.get(str(parameter.name))
        if isinstance(annotation, type) and issubclass(annotation, Enum):
            choices = pd.Series({str(member.value): str(member.value) for member in annotation})

        field: Widget
        names = self._names(parameter)
        selected = [self._choices.attribute_columns.get(name, name).lower() for name in map(str.strip, str(value or default or '').split(',')) if name]
        if names and set(selected) <= {name.lower() for name in names}:
            # the selected ones first, in their column order
            names = sorted(names, key=lambda name: selected.index(name.lower()) if name.lower() in selected else len(selected))
            field = _Fields(names, [name for name in names if name.lower() in selected])
        elif annotation is bool:
            field = Checkbox(self._label(parameter), value=default if value is None else value, compact=True)
        elif choices is not None and (value is None or value in choices.index):
            field = Select(((name, key) for key, name in choices.items()), prompt=_default_text(default, parameter) or 'all', compact=True)
        else:
            field = Input(','.join(value) if isinstance(value, list) else value, placeholder=_default_text(default, parameter),
                          type='number' if annotation in (float, int) else 'text', compact=True)
        field.tooltip = parameter.help
        if not isinstance(field, Checkbox):
            field.styles.width = _INPUT_WIDTH if isinstance(field, Input) else _CHOICE_WIDTH

        return field

    def _names(self, parameter: TyperArgument | TyperOption) -> list[str]:
        return self._choices.field_names.get(self._command_path, []) if parameter.name == 'fields' else []

    def command_line(self) -> str:
        arguments, options = [], []
        for parameter, field in self._fields:
            if isinstance(field, Checkbox):
                if field.value != bool(parameter.default):
                    options += (parameter.opts if field.value else parameter.secondary_opts)[:1]
                continue
            if isinstance(field, _Fields):
                options += [f'{_long_option(parameter)} {shlex.quote(",".join(field.selected))}'] if field.selected else []
                continue

            value = cast(Input | Select[str], field).value
            text = '' if value is Select.NULL else str(value)
            parts = [part.strip() for part in (text.split(',') if parameter.multiple else [text])]
            quoted = [shlex.quote(part) for part in parts if part]
            if isinstance(parameter, TyperArgument):
                arguments += quoted
            else:
                options += [f'{_long_option(parameter)} {part}' for part in quoted]

        return ' '.join([self._command_path, *arguments, *options])


class _Menu(Tabs):
    def __init__(self, commands: TyperGroup) -> None:
        entries = _menu(commands)
        self.paths = {f'menu-{index}': path for index, (path, _, _) in enumerate(entries)}
        tabs = [Tab(_mnemonic(path, metadata), id=tab_id) for tab_id, (path, _, metadata) in zip(self.paths, entries)]
        for tab, (_, command, _) in zip(tabs, entries):
            tab.tooltip = _title(command)
        super().__init__(*tabs, id='menu')

    def _on_mount(self, event: Mount) -> None:
        with self.prevent(Tabs.TabActivated):  # the app runs the commands of its panels itself
            super()._on_mount(event)
        event.prevent_default()

    def select(self, path: str) -> None:
        with self.prevent(Tabs.TabActivated):  # the command of the tab runs already
            self.active = next((tab_id for tab_id, tab_path in self.paths.items() if tab_path == path), '')


class _Output(VerticalScroll):
    pass


class _Panel(Vertical):
    class Chosen(Message):
        def __init__(self, panel: '_Panel') -> None:
            super().__init__()
            self.panel = panel

    def __init__(self, line: str, parameters: _Parameters) -> None:
        super().__init__()
        self.parameters = parameters
        self.output = _Output()
        self.line = line
        self.path = ''
        self.shown_line = ''  # of the output shown, the line may be queued meanwhile
        self.heading = ''  # the title of its command
        self.messages: list[str] = []

    def compose(self) -> ComposeResult:
        yield self.parameters
        yield self.output

    def on_click(self) -> None:
        self.post_message(self.Chosen(self))


class _DefaultStdin(io.StringIO):
    def __init__(self, answer: Callable[[], str]) -> None:
        super().__init__()
        self._answer = answer

    def readline(self, *_: Any) -> str:  # type: ignore[override]
        return self._answer()  # the keyboard belongs to the app


class PortfolioTerminalApp(App[None]):  # pylint: disable=too-many-public-methods  # textual finds the actions and handlers by their public names
    CSS = """
    #title { height: 1; background: $primary; color: auto; text-style: bold; padding: 0 1; }
    _ResultTable { border: solid $border-blurred; border-title-color: $primary; border-title-style: bold; }
    _ResultTable:focus { border: solid $border; }
    _Parameters { height: auto; padding: 0 1; border-bottom: solid $border-blurred; display: none; }  /* only the active panel is edited */
    _Parameters:focus-within { border-bottom: solid $border; }
    _Panel.-active _Parameters { display: block; }
    _Panel.-active _Parameters.-collapsed, _Panel.-active _Parameters.-empty { display: none; }
    #navigation { height: 2; }
    #menu { width: 1fr; }
    #command { width: 50; color: $accent; }
    _Parameters Grid { grid-rows: 1; grid-columns: auto; height: auto; }
    _Parameters Horizontal { height: 1; width: auto; }
    _Parameters _Fields { background: $panel; text-align: left; content-align: left middle; text-style: none; text-wrap: nowrap; text-overflow: ellipsis; }
    _Parameters Label { width: auto; margin-right: 1; color: $text-muted; }
    _Parameters Input, _Parameters SelectCurrent { background: $panel; }
    #results { height: 1fr; grid-gutter: 0; }
    _Output { scrollbar-gutter: stable; padding: 0 1; }
    #results.-split _Panel { border: solid $border-blurred; border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    #results.-split _Panel.-active { border: solid $border; border-title-color: $primary; border-title-style: bold; }
    #results.-zoomed _Panel { display: none; }
    #results.-zoomed _Panel.-active { display: block; }
    #results _ResultTable { height: auto; }
    #notes { max-height: 14; }
    #notes TabPane { padding: 0; height: auto; max-height: 9; }
    #disclaimer { height: 1; color: $text-muted; padding: 0 1; }
    DataTable > .datatable--header { background: $surface; color: $primary; text-style: bold; }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding('f1', 'keys', 'Keys'),
        Binding('f2', 'go', 'Go'),
        Binding('f3', 'parameters', 'Parameters'),
        Binding('f4', 'fields', 'Fields'),
        Binding('f5', 'rerun', 'Rerun'),
        Binding('f6', 'split', 'Split'),
        Binding('f7', 'zoom', 'Zoom'),
        Binding('f8', 'close', 'Close'),
        Binding('f9', 'next', 'Next'),
        Binding('f10', 'quit', 'Quit'),
        *(Binding(f'alt+{number}', f'activate({number})', f'Panel {number}', show=False) for number in range(1, _MAX_PANELS + 1)),
    ]

    def __init__(self, ctx: typer.Context) -> None:
        super().__init__()
        self._ctx = ctx
        self._validation_summary: str | None = None  # not started yet
        self._queue: list[_Panel] = []  # the first one runs, commands must not overlap
        self._is_saving = True
        self._last_lines: dict[str, str] = _saved_state().get(self._portfolio_key, {}).get('lines', {})
        portfolio = ctx.obj.portfolio
        self._choices = _Choices({'security_id': portfolio.securities['name'], 'account_id': portfolio.securities_accounts['name'],
                                  'account': portfolio.deposit_accounts['name']},
                                 {uuid: attribute.column for uuid, attribute in (portfolio.security_attributes | portfolio.account_attributes).items()})

        cursor, gray, light_gray = '#0050c8', '#555555', '#777777'
        self.register_theme(Theme(name='amber', primary=AMBER, accent='#00d7ff', error=RED, warning='#ffd700', success='green', foreground='#ffffff',
                                  background='#000000', surface='#000000', panel='#1c1c1c', dark=True, variables={
                                      'border-blurred': gray, 'block-cursor-background': cursor, 'block-cursor-foreground': 'white',
                                      'block-cursor-blurred-background': cursor, 'block-cursor-blurred-foreground': 'white',
                                      'scrollbar': gray, 'scrollbar-hover': light_gray, 'scrollbar-active': light_gray,
                                      'scrollbar-background': 'black'}))
        if ctx.obj.config.tui.theme not in self.available_themes:
            raise InputError(f'tui theme "{ctx.obj.config.tui.theme}" not found, available are: {", ".join(self.available_themes)}')

    @property
    def _portfolio_key(self) -> str:
        return str(self._ctx.obj.source_file.resolve())

    @property
    def _commands(self) -> TyperGroup:
        return cast(TyperGroup, self._ctx.command)

    def compose(self) -> ComposeResult:
        obj, today = self._ctx.obj, datetime.now()
        yield Static(f'PP-TERMINAL {__version__} │ {obj.source_file.name} │ {obj.portfolio.base_currency} │ {today:%Y-%m-%d}', id='title')
        with Horizontal(id='navigation'):
            yield _Menu(self._commands)
            yield Input(placeholder='GO: ACCT, VAP, … or a command line', suggester=_CommandSuggester(self._commands), id='command', compact=True)
        with Grid(id='results'):
            saved = _saved_state().get(self._portfolio_key, {})
            lines, is_collapsed = saved.get('panels', [])[:_MAX_PANELS], bool(saved.get('parametersCollapsed', False))
            start = _menu(self._commands)[0][0]
            for line in lines or [self._last_lines.get(start, start)]:
                yield self._new_panel(line, is_collapsed)
        with Collapsible(id='notes', collapsed=False):
            with TabbedContent():
                with TabPane('MESSAGES', id='messages'):
                    yield VerticalScroll()
                with TabPane('VALIDATION', id='validation'):
                    yield DataTable(cursor_type='none', zebra_stripes=True, show_header=False)
        yield Static(footer(), id='disclaimer')
        yield Footer()

    def _new_panel(self, line: str, is_collapsed: bool) -> _Panel:
        return _Panel(line, _Parameters(self._choices, is_collapsed))  # the panels share the choices

    @property
    def _panels(self) -> list[_Panel]:
        return list(self.query(_Panel).results(_Panel))

    @property
    def _active(self) -> _Panel:
        return self.query_one('_Panel.-active', _Panel)

    def on_mount(self) -> None:
        self._panels[0].add_class('-active')
        self.theme = self._ctx.obj.config.tui.theme
        self.console.push_theme(self._cell_theme())
        self.theme_changed_signal.subscribe(self, self._restyle_cells)

        self.query_one('#command').focus()
        self._count_messages()
        self.call_after_refresh(self._run_panels)  # once their width is known

    def _run_panels(self) -> None:
        for panel in self._panels:
            self.action_execute(panel.line, panel=panel)

    def on_resize(self, _: Resize) -> None:
        self._layout()

    def _layout(self) -> None:
        results, panels = self.query_one('#results'), self._panels
        is_zoomed = results.has_class('-zoomed')
        count = 1 if is_zoomed else len(panels)
        columns = max(1, min(count, self.size.width // _PANEL_MIN_WIDTH))
        rows = -(-count // columns)
        results.styles.grid_size_columns, results.styles.grid_size_rows = columns, rows
        results.set_class(len(panels) > 1, '-split')
        for number, panel in enumerate(panels, 1):
            panel.border_title = Content(f'{number} │ {(panel.heading or panel.line).upper()}')
            panel.styles.column_span = 1
        if not is_zoomed:
            panels[-1].styles.column_span = columns * rows - count + 1  # fills the row

    def _activate(self, panel: _Panel) -> None:
        if panel is self._active:
            return

        self._active.remove_class('-active')
        panel.add_class('-active')
        self._show_parameters()
        messages = self.query_one('#messages VerticalScroll')
        messages.remove_children()
        messages.mount_all(Static(Text.from_markup(message)) for message in panel.messages)
        self._count_messages()

    @on(_Panel.Chosen)
    def choose_panel(self, event: _Panel.Chosen) -> None:
        self._activate(event.panel)

    def action_activate(self, number: int) -> None:
        panels = self._panels
        if number > len(panels):
            self.bell()
            return

        self._activate(panels[number - 1])
        tables = self._active.query(_ResultTable)
        (tables.first() if tables else self._active.output).focus()

    def action_next(self) -> None:
        panels = self._panels
        self.action_activate((panels.index(self._active) + 1) % len(panels) + 1)

    async def action_split(self) -> None:
        if len(self._panels) >= _MAX_PANELS:
            self.bell()
            return

        panel = self._new_panel(self._active.line, self._active.parameters.collapsed)
        await self.query_one('#results').mount(panel, after=self._active)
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
        await panel.remove()
        self._layout()
        self._save()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == 'parameters':
            return not self._active.parameters.is_empty or None  # None dims the key
        if action == 'fields':
            return self._active.parameters.fields_button is not None or None
        return True

    def action_go(self) -> None:
        self.query_one('#command', Input).focus()

    def action_parameters(self) -> None:
        parameters = self._active.parameters
        is_collapsed = not parameters.collapsed
        if is_collapsed and parameters.has_focus_within:
            tables = self._active.query(_ResultTable)
            (tables.first() if tables else self._active.output).focus()
        for panel in self._panels:  # a preference, not one of the panel
            panel.parameters.collapsed = is_collapsed
        if not is_collapsed:
            parameters.focus_first()
        self._save()

    def action_fields(self) -> None:
        if (fields := self._active.parameters.fields_button) is not None:
            self._choose_fields(fields)

    def action_rerun(self) -> None:
        self.action_execute(self._active.line)

    def action_keys(self) -> None:
        if self.screen.query(HelpPanel):
            self.action_hide_help_panel()
        else:
            self.action_show_help_panel()

    def action_zoom(self) -> None:
        self.query_one('#results').toggle_class('-zoomed')
        self._layout()

    def _save(self) -> None:
        if not self._is_saving:
            return

        state_file = _state_file()
        state = {'lines': self._last_lines, 'panels': [panel.line for panel in self._panels], 'parametersCollapsed': self._active.parameters.collapsed}
        try:
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(json.dumps(_saved_state() | {self._portfolio_key: state}), encoding='utf-8')
        except OSError as e:
            self._is_saving = False  # told once
            self.notify(f'The values entered and the panels are not remembered: {e}', severity='warning')

    @work(thread=True, group=_BACKGROUND)
    def _list_fields(self) -> None:
        obj = self._ctx.obj
        try:
            field_names = {path: metadata.available_fields(obj.portfolio, obj.config, obj.output)
                           for path, command in _commands(self._commands) if (metadata := get_command_metadata(command)).available_fields}
        except Exception as e:  # pylint: disable=broad-exception-caught
            self.call_from_thread(self.notify, f'The fields could not be listed: {e}', severity='error')  # must not take the app down
            return
        self.call_from_thread(self._show_field_names, field_names)

    def _show_field_names(self, field_names: dict[str, list[str]]) -> None:
        self._choices.field_names.update(field_names)
        if self._active.path in field_names and not self._active.parameters.has_focus_within:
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
        self.call_from_thread(self._show_violations, logged + violations)

    def _show_violations(self, violations: list[tuple[bool, str, str]]) -> None:
        table = self.query_one('#validation DataTable', DataTable)
        table.add_columns('', '', '')
        table.add_rows((Text(' ERR ' if is_error else ' WARN ', style='tag.error' if is_error else 'tag.warning'), entity, message)
                       for is_error, entity, message in violations)
        errors = sum(is_error for is_error, _, _ in violations)
        self._validation_summary = f'{errors} errors, {len(violations) - errors} warnings'
        self._count_messages()

    def _count_messages(self) -> None:
        self.query_one('#notes', Collapsible).title = f'NOTES │ MESSAGES {len(self._active.messages)} │ VALIDATION {self._validation_summary or 'waiting…'}'

    def _show_message(self, panel: _Panel, message: str) -> None:
        panel.messages.append(message.strip())
        if panel is self._active:
            self.query_one('#messages VerticalScroll').mount(Static(Text.from_markup(message.strip())))
            self._count_messages()

    def _cell_theme(self) -> RichTheme:
        # the styles of the command line output, in the colors of the theme
        primary, negative, positive = (self.get_css_variables()[name].removeprefix('ansi_') for name in ('primary', 'error', 'success'))
        header = f'bold {primary}'
        return RichTheme({**THEME.styles, 'table.header': header, 'table.footer': header, 'negative': negative, 'positive': positive})

    def _restyle_cells(self, _: Theme) -> None:
        self.console.pop_theme()
        self.console.push_theme(self._cell_theme())

    @on(Input.Submitted, '#command')
    def execute_command_line(self, event: Input.Submitted) -> None:
        word, _, rest = event.value.strip().partition(' ')
        path = next((path for path, command in _commands(self._commands) if _mnemonic(path, get_command_metadata(command)) == word.upper()), word)
        if rest:
            self.action_execute(f'{path} {rest}')
        elif word:
            self.action_open(path)
        event.input.clear()

    def on_tabs_tab_activated(self, event: Tabs.TabActivated) -> None:
        self.action_open(self.query_one(_Menu).paths[str(event.tab.id)])

    def action_open(self, path: str) -> None:
        self.action_execute(self._last_lines.get(path, path))

    @on(Input.Submitted, '_Parameters Input')
    @on(Checkbox.Changed, '_Parameters Checkbox')
    @on(Select.Changed, '_Parameters Select')
    def execute_parameters(self) -> None:
        parameters = self._active.parameters
        if (line := parameters.command_line()) != parameters.shown_line:
            self.action_execute(line, from_parameters=True)

    @on(Button.Pressed, '_Parameters _Fields')
    def choose_fields(self, event: Button.Pressed) -> None:
        self._choose_fields(cast(_Fields, event.button))

    def _choose_fields(self, fields: _Fields) -> None:
        def apply(selected: list[str] | None) -> None:
            fields.choose(selected or [])
            self.execute_parameters()

        self.push_screen(_FieldsDialog(fields), apply)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        table, source = event.data_table, next((ancestor for ancestor in event.data_table.ancestors if isinstance(ancestor, _Panel)), None)
        if not isinstance(table, _ResultTable) or source is None:
            return

        panels = self._panels
        is_zoomed = self.query_one('#results').has_class('-zoomed')
        target = source if is_zoomed else panels[min(panels.index(source) + 1, len(panels) - 1)]  # keeps the chosen row in view
        path = self._resolve(source.shown_line)[0]
        drill_down = DrillDown(path, shlex.split(source.shown_line)[len(path.split()):], table.source_row(event.cursor_row), self._ctx.obj.portfolio)
        destinations = ((path, destination) for path, _, metadata in _menu(self._commands, include_hidden=True)
                        if metadata.drill_down and (destination := metadata.drill_down(drill_down)) is not None)
        path, args = next(destinations, ('', None))  # the first in menu order, if several commands open for the row
        if isinstance(args, Link):
            if args.is_web:
                self.open_url(args.url)
        elif args is not None:
            self.action_execute(shlex.join([*path.split(), *args]), panel=target)

    def _resolve(self, line: str) -> tuple[str, TyperCommand | TyperGroup, dict[str, Any], dict[str, Any]]:
        ctx, command, names, values, defaults = self._ctx, self._commands, list[str](), dict[str, Any](), dict[str, Any]()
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

    def action_execute(self, line: str, from_parameters: bool = False, panel: _Panel | None = None) -> None:
        panel = panel or self._active
        panel.path, command, _, _ = self._resolve(line)
        panel.line, panel.heading = line, _title(command) if isinstance(command, TyperCommand) else ''
        panel.parameters.is_empty = not isinstance(command, TyperCommand) or all(parameter.hidden for parameter in cast(list[TyperArgument | TyperOption], command.params))
        if panel.path:
            self._last_lines[panel.path] = line
        self._save()
        self._layout()
        if panel is self._active:
            self._show_parameters(keep_fields=from_parameters)

        self._queue = self._queue[:1] + [queued for queued in self._queue[1:] if queued is not panel] + [panel]  # it runs its latest line
        panel.border_subtitle = 'queued'
        if len(self._queue) == 1:
            self._run_next()

    def _run_next(self) -> None:
        panel = self._queue[0]
        panel.border_subtitle = ''
        panel.output.loading = True
        panel.shown_line = panel.line
        panel.output.remove_children()
        panel.messages.clear()
        if panel is self._active:
            self.query_one('#messages VerticalScroll').remove_children()
            self._count_messages()
        rich_utils.MAX_WIDTH = panel.output.scrollable_content_region.width or self.size.width  # fits the help into the panel, a split one has no size yet
        self.run_command(panel.line, panel)

    def _finish(self, panel: _Panel) -> None:
        panel.output.loading = False
        self._queue.pop(0)
        if self._queue:
            self._run_next()
        elif self._validation_summary is None:
            self._validation_summary = 'running…'
            self._count_messages()
            self._validate()  # only now, as they would slow down the panels shown on start (the GIL lets threads not run in parallel)
            self._list_fields()

    @work(thread=True)
    def run_command(self, line: str, panel: _Panel) -> None:
        buffer = _TerminalBuffer()

        def show(text: str, *tables: _ResultTable) -> None:
            self.call_from_thread(self._show_output, panel, text, *tables)

        def show_message(message: str) -> None:
            self.call_from_thread(self._show_message, panel, message)

        questions: list[str] = []

        def answer() -> str:
            question = buffer.take_prompt().rstrip(': ')
            if question in questions:  # asked again, so there is no default to take
                raise InputError(f'Missing: {question}, enter it in the parameters (F3)')
            questions.append(question)
            return '\n'

        obj = copy.copy(self._ctx.obj)
        obj.output = _TuiOutputStrategy(lambda df, options: show(buffer.take_new(), _ResultTable(df, options)), show_message)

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

    def _show_output(self, panel: _Panel, text: str, *tables: _ResultTable) -> None:
        if panel.is_attached:  # not closed meanwhile
            panel.output.mount(*([Static(Text.from_ansi(text))] if text.strip() else []), *tables)

    def _invoke(self, args: list[str], obj: Any) -> None:
        # would be parsed as an option of pp-terminal itself
        if args[0].startswith('-'):
            raise InputError(f'"{args[0]}" is not available inside the tui')

        name, command, remaining_args = self._commands.resolve_command(self._ctx, args)
        if isinstance(command, TyperCommand) and not get_command_metadata(command).is_in_tui:
            raise InputError(f'"{args[0]}" is not available inside the tui')
        if command is not None:
            command.main(args=remaining_args, prog_name=name, obj=obj, standalone_mode=False)
