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
import logging
import shlex
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime
from enum import Enum
from functools import cache
from typing import Any, Callable, ClassVar, Iterator, cast

import pandas as pd
import typer
from rich.markup import escape
from rich.text import Text
from rich.theme import Theme as RichTheme
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.suggester import Suggester
from textual.theme import Theme
from textual.widget import Widget
from textual.widgets import Button, Checkbox, Collapsible, DataTable, Footer, Input, Label, LoadingIndicator, Select, SelectionList, Static, Tab, TabbedContent, TabPane, Tabs
from typer import rich_utils
from typer.core import TyperArgument, TyperCommand, TyperGroup, TyperOption
from typer.exceptions import TyperException

from pp_terminal.commands import view_accounts, view_securities
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import AMBER, RED, THEME, RichOutputStrategy
from pp_terminal.data.filters import drop_empty_values
from pp_terminal.output.table_decorator import TableOptions, camel_case_to_title
from pp_terminal.utils.config import Config
from pp_terminal.utils.helper import footer
from pp_terminal.validation.engine import validate_accounts, validate_securities

_NOT_AVAILABLE = 'mcp'  # takes over the terminal itself
_HELP = '--help'
_NOT_IN_MENU = ('export', 'init', 'validate')  # validate: its results have a panel of their own
_MENU = {'view accounts': ('ACCT', 'Accounts'), 'view securities': ('SEC', 'Securities'), 'view cash-flows': ('CASH', 'Cash flows'),
         'view taxonomies': ('TAX', 'Taxonomies'), 'simulate vap': ('VAP', 'Vorabpauschale'), 'simulate interest': ('INT', 'Interest tax'),
         'simulate share-sell': ('SELL', 'Share sale'), 'simulate pmt': ('PMT', 'Withdrawal plan'),
         'simulate pmt-outlook': ('OUTL', 'Withdrawal outlook')}


class _TerminalBuffer(io.StringIO):
    """Lets the Rich consoles of the commands keep their colors while their output is captured."""

    _taken_until = 0

    def isatty(self) -> bool:
        return True

    def take_new(self) -> str:
        value = self.getvalue()
        new, self._taken_until = value[self._taken_until:], len(value)
        return new

    def take_prompt(self) -> str:
        """Removes the question a prompt has just written, which is the unfinished last line."""
        value = self.getvalue()
        start = max(value.rfind('\n') + 1, self._taken_until)
        self.seek(start)
        self.truncate()
        return value[start:].strip()


def _commands(group: TyperGroup, prefix: str = '') -> Iterator[tuple[str, TyperCommand]]:
    for name, command in group.commands.items():
        if isinstance(command, TyperGroup):
            yield from _commands(command, f'{prefix}{name} ')
        elif name != _NOT_AVAILABLE:
            yield prefix + name, cast(TyperCommand, command)


def _mnemonic(path: str) -> str:
    return _MENU[path][0] if path in _MENU else path.rpartition(' ')[2].upper()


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

    def render_messages(self, messages: list[str], is_error: bool) -> Any:
        # kept apart: the table marks the row and shows them once it is highlighted
        return {'isError': is_error, 'text': '; '.join(messages)} if messages else None  # a tuple would be taken as a MultiIndex by pandas

    def result_table(self, df: pd.DataFrame | None, options: TableOptions) -> Any:
        if df is None or df.empty:
            return super().result_table(df, options)

        self._show_table(df, replace(options, table_hidden_columns=(*options.table_hidden_columns, 'messages')))
        return ()


class _MessageHandler(logging.Handler):
    def __init__(self, show_message: Callable[[str], None]) -> None:
        super().__init__(logging.WARNING)
        self._show_message = show_message

    def emit(self, record: logging.LogRecord) -> None:
        self._show_message(RichOutputStrategy().render_messages([escape(record.getMessage())], record.levelno >= logging.ERROR))


class _ResultTable(DataTable[Text]):
    def __init__(self, df: pd.DataFrame, options: TableOptions) -> None:
        super().__init__(cursor_type='row', zebra_stripes=True)
        self._df = df
        self._options = options
        self._sorted_by = ''
        self.messages: list[Any] = []  # of the rows shown
        self.border_title = Content(options.title.upper())  # plain content, a str would be parsed as markup
        self.border_subtitle = Content(options.caption)

    def on_mount(self) -> None:
        self._fill()

    def _fill(self) -> None:
        if self._df.empty:
            return

        # the table of the command line output is the single source of formatting, totals and hidden columns
        _, table, _ = RichOutputStrategy().result_table(self._df, self._options)

        # of the rows shown only, the table drops the empty ones
        shown = self._df.drop(columns=list(self._options.table_hidden_columns), errors='ignore').pipe(drop_empty_values, self._options.keep_columns)
        has_messages = 'messages' in self._df.columns and self._df['messages'].notna().any()
        self.messages = self._df.loc[self._df.index.isin(shown.index), 'messages'].tolist() if has_messages else []
        markers = [Text('●', style='message.error' if message['isError'] else 'message.warning') if isinstance(message, dict) else Text() for message in self.messages]

        self.clear(columns=True)
        for column in ([Text()] if markers else []) + [Text(str(column.header), justify=column.justify) for column in table.columns]:
            self.add_column(column)
        for index, (row, cells) in enumerate(zip(table.rows, zip(*(column.cells for column in table.columns)))):
            self.add_row(*([markers[index]] if markers else []),
                         *(Text.from_markup(str(cell), style=row.style or '', justify=column.justify) for cell, column in zip(cells, table.columns)))
        if table.show_footer:
            self.add_row(*([Text()] if markers else []),
                         *(Text.from_markup(str(column.footer), style='table.footer', justify=column.justify) for column in table.columns))

    def source_row(self, row: int) -> pd.Series:
        """The row with all its columns, also the ones the table hides; empty for the total and footer rows."""
        is_body_row = row < len(self._df) - self._options.footer_lines
        return self._df.reset_index().iloc[row] if is_body_row else pd.Series()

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


class _Parameters(Vertical):
    def __init__(self, choices: dict[str, pd.Series], field_names: dict[str, Callable[[], list[str]]], attribute_columns: dict[str, str]) -> None:
        super().__init__(id='parameters')
        self._choices = choices
        self._field_names = field_names
        self._attribute_columns = attribute_columns
        self._command_path = ''
        self._fields: list[tuple[TyperArgument | TyperOption, Widget]] = []
        self.display = False

    def show(self, command_path: str, command: TyperCommand, values: dict[str, Any], defaults: dict[str, Any], ready: Callable[[], None]) -> None:
        self._command_path = command_path
        self._fields = [(parameter, self._field(parameter, values.get(str(parameter.name)), defaults[str(parameter.name)]))
                        for parameter in cast(list[TyperArgument | TyperOption], command.params) if not parameter.hidden]
        self.display = bool(self._fields)

        self.remove_children()
        self.mount(Grid(*(field if isinstance(field, Checkbox) else Horizontal(Label(self._label(parameter)), field) for parameter, field in self._fields)))
        presets = [(field, values[str(parameter.name)]) for parameter, field in self._fields if isinstance(field, Select) and str(parameter.name) in values]
        self.call_after_refresh(self._preset, presets, ready)

    @staticmethod
    def _preset(presets: list[tuple[Select[str], str]], ready: Callable[[], None]) -> None:
        # a Select takes its value only once mounted, which must not count as a change of the user
        for field, value in presets:
            with field.prevent(Select.Changed):
                field.value = value
        ready()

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
        choices = self._choices.get(str(parameter.name))
        if isinstance(annotation, type) and issubclass(annotation, Enum):
            choices = pd.Series({str(member.value): str(member.value) for member in annotation})

        field: Widget
        names = self._names(parameter)
        selected = [self._attribute_columns.get(name, name).lower() for name in map(str.strip, str(value or default or '').split(',')) if name]
        if names and set(selected) <= {name.lower() for name in names}:
            # the selected ones first, so that their order, which is the one of the columns, is kept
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

        return field

    def _names(self, parameter: TyperArgument | TyperOption) -> list[str]:
        return self._field_names[self._command_path]() if parameter.name == 'fields' and self._command_path in self._field_names else []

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
        entries = sorted(((path, command) for path, command in _commands(commands) if path not in _NOT_IN_MENU),
                         key=lambda entry: list(_MENU).index(entry[0]) if entry[0] in _MENU else len(_MENU))
        self.paths = {f'menu-{index}': path for index, (path, _) in enumerate(entries)}
        tabs = [Tab(_mnemonic(path), id=tab_id) for tab_id, path in self.paths.items()]
        for tab, (path, command) in zip(tabs, entries):
            tab.tooltip = _MENU[path][1] if path in _MENU else command.get_short_help_str()
        super().__init__(*tabs, id='menu')

    def select(self, path: str) -> None:
        with self.prevent(Tabs.TabActivated):  # the command of the tab runs already
            self.active = next((tab_id for tab_id, tab_path in self.paths.items() if tab_path == path), '')


class _DefaultStdin(io.StringIO):
    """The keyboard belongs to the app, so every question of a command is answered with its default."""

    def __init__(self, answer: Callable[[], str]) -> None:
        super().__init__()
        self._answer = answer

    def readline(self, *_: Any) -> str:  # type: ignore[override]
        return self._answer()


class PortfolioTerminalApp(App[None]):
    CSS = """
    #title { height: 1; background: $primary; color: auto; text-style: bold; padding: 0 1; }
    _ResultTable, #parameters { border: solid $border-blurred; border-title-color: $primary; border-title-style: bold; }
    _ResultTable:focus, #parameters:focus-within { border: solid $border; }
    #navigation { height: 2; }
    #menu { width: 1fr; }
    #command { width: 50; color: $accent; }
    #parameters { height: auto; }
    #parameters Grid { grid-size: 3; grid-rows: 1; grid-gutter: 0 2; height: auto; }
    #parameters Horizontal { height: 1; }
    #parameters _Fields { width: 1fr; background: $panel; text-align: left; content-align: left middle; text-style: none; text-wrap: nowrap; text-overflow: ellipsis; }
    #parameters Label { width: 22; color: $text-muted; }
    #parameters Input, #parameters Select { width: 1fr; }
    #parameters Input, #parameters SelectCurrent { background: $panel; }
    #running { height: 1; }
    #output { height: 1fr; scrollbar-gutter: stable; padding: 0 1; }
    #output _ResultTable { height: auto; }
    #detail { height: auto; padding: 0 1; }
    #notes { max-height: 14; }
    #notes TabPane { padding: 0; height: auto; max-height: 9; }
    #disclaimer { height: 1; color: $text-muted; padding: 0 1; }
    DataTable > .datatable--header { background: $surface; color: $primary; text-style: bold; }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding('f1', f"execute('{_HELP}')", 'Help'),
        Binding('f2', "execute('view accounts')", 'Accounts'),
        Binding('f3', "execute('view securities')", 'Securities'),
        Binding('f4', "execute('view taxonomies')", 'Taxonomies'),
        Binding('f5', "execute('view cash-flows')", 'Cash Flows'),
        Binding('f10', 'quit', 'Quit'),
    ]

    def __init__(self, ctx: typer.Context) -> None:
        super().__init__()
        self._ctx = ctx
        self._parameters_line = ''
        self._validation_summary = ''
        self._message_count = 0
        self._path = ''
        self._last_lines: dict[str, str] = {}

        cursor, gray, light_gray = '#0050c8', '#555555', '#777777'
        self.register_theme(Theme(name='amber', primary=AMBER, accent='#00d7ff', error=RED, success='green', foreground='#ffffff',
                                  background='#000000', surface='#000000', panel='#1c1c1c', dark=True, variables={
                                      'border-blurred': gray, 'block-cursor-background': cursor, 'block-cursor-foreground': 'white',
                                      'block-cursor-blurred-background': cursor, 'block-cursor-blurred-foreground': 'white',
                                      'scrollbar': gray, 'scrollbar-hover': light_gray, 'scrollbar-active': light_gray,
                                      'scrollbar-background': 'black'}))
        if ctx.obj.config.tui.theme not in self.available_themes:
            raise InputError(f'tui theme "{ctx.obj.config.tui.theme}" not found, available are: {", ".join(self.available_themes)}')

    @property
    def _commands(self) -> TyperGroup:
        return cast(TyperGroup, self._ctx.command)

    def compose(self) -> ComposeResult:
        obj, today = self._ctx.obj, datetime.now()
        yield Static(f'PP-TERMINAL │ {obj.source_file.name} │ {obj.portfolio.base_currency} │ {today:%Y-%m-%d}', id='title')
        with Horizontal(id='navigation'):
            yield _Menu(self._commands)
            yield Input(placeholder='GO: ACCT, VAP, … or a command line', suggester=_CommandSuggester(self._commands), id='command', compact=True)
        yield _Parameters({'security_id': obj.portfolio.securities['name'], 'account_id': obj.portfolio.securities_accounts['name'],
                           'account': obj.portfolio.deposit_accounts['name']},
                          {'view accounts': cache(lambda: view_accounts.available_fields(obj.portfolio, obj.config, obj.output)),
                           'view securities': cache(lambda: view_securities.available_fields(obj.portfolio, obj.config, obj.output))},
                          {uuid: attribute.column for uuid, attribute in (obj.portfolio.security_attributes | obj.portfolio.account_attributes).items()})
        yield LoadingIndicator(id='running')
        yield VerticalScroll(id='output')
        yield Static(id='detail')
        with Collapsible(id='notes', collapsed=False):
            with TabbedContent():
                with TabPane('MESSAGES', id='messages'):
                    yield VerticalScroll()
                with TabPane('VALIDATION', id='validation'):
                    yield DataTable(cursor_type='none', zebra_stripes=True, show_header=False)
        yield Static(footer(), id='disclaimer')
        yield Footer()

    def on_mount(self) -> None:
        self.theme_changed_signal.subscribe(self, lambda _: self._style_cells())
        self.theme = self._ctx.obj.config.tui.theme
        self._style_cells()

        self.query_one('#command').focus()
        self.query_one('#running').visible = False
        self._show_violations()

    def _show_violations(self) -> None:
        portfolio, config = cast(Portfolio, self._ctx.obj.portfolio), cast(Config, self._ctx.obj.config)
        snapshot = PortfolioSnapshot(portfolio, datetime.now())
        names = pd.concat([portfolio.deposit_accounts['name'], portfolio.securities_accounts['name'], portfolio.securities['name']])
        violations = [(rule.is_error(), str(names.get(entity_id, entity_id)), message)
                      for results in (validate_accounts(portfolio, snapshot, config), validate_securities(portfolio, snapshot, config))
                      for entity_id, result in results.items() for rule, message in result.violations]

        table = self.query_one('#validation DataTable', DataTable)
        table.add_columns('', '', '')
        table.add_rows((Text(' ERR ' if is_error else ' WARN ', style='tag.error' if is_error else 'tag.warning'), entity, message)
                       for is_error, entity, message in violations)
        errors = sum(is_error for is_error, _, _ in violations)
        self._validation_summary = f'{errors} errors, {len(violations) - errors} warnings'
        self._count_messages()

    def _count_messages(self) -> None:
        self.query_one(Collapsible).title = f'NOTES │ MESSAGES {self._message_count} │ VALIDATION {self._validation_summary}'

    def _show_message(self, message: str) -> None:
        self.query_one('#messages VerticalScroll').mount(Static(Text.from_markup(message.strip())))
        self._message_count += 1
        self._count_messages()

    def _style_cells(self) -> None:
        """The commands format their cells with the styles of the command line output, which shall follow the theme."""
        primary, negative, positive = (self.get_css_variables()[name].removeprefix('ansi_') for name in ('primary', 'error', 'success'))
        header = f'bold {primary}'
        self.console.push_theme(RichTheme({**THEME.styles, 'table.header': header, 'table.footer': header,
                                           'negative': negative, 'positive': positive}))

    @on(Input.Submitted, '#command')
    def execute_command_line(self, event: Input.Submitted) -> None:
        word, _, rest = event.value.strip().partition(' ')
        path = next((path for path, _ in _commands(self._commands) if _mnemonic(path) == word.upper()), word)
        if word:
            self.action_execute(f'{path} {rest}'.strip())
        event.input.clear()

    def on_tabs_tab_activated(self, event: Tabs.TabActivated) -> None:
        path = self.query_one(_Menu).paths[str(event.tab.id)]
        self.action_execute(self._last_lines.get(path, path))

    @on(Input.Submitted, '#parameters Input')
    @on(Checkbox.Changed, '#parameters Checkbox')
    @on(Select.Changed, '#parameters Select')
    def execute_parameters(self) -> None:
        line = self.query_one(_Parameters).command_line()
        if line != self._parameters_line:
            self.action_execute(line, from_parameters=True)

    @on(Button.Pressed, '#parameters _Fields')
    def choose_fields(self, event: Button.Pressed) -> None:
        fields = cast(_Fields, event.button)

        def apply(selected: list[str] | None) -> None:
            fields.choose(selected or [])
            self.execute_parameters()

        self.push_screen(_FieldsDialog(fields), apply)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        messages = event.data_table.messages if isinstance(event.data_table, _ResultTable) else []
        message = messages[event.cursor_row] if event.cursor_row < len(messages) else None
        self.query_one('#detail', Static).update(Text.from_markup(RichOutputStrategy().render_messages([message['text']], message['isError'])) if message else '')

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        row = cast(_ResultTable, event.data_table).source_row(event.cursor_row)
        if self._path == 'simulate pmt' and pd.notna(assumed_return := row.get('assumedReturn')):
            args = shlex.split(self._parameters_line)[2:]
            other_args = [arg for index, arg in enumerate(args) if '--return' not in (arg, args[index - 1] if index else '')]
            self.action_execute(shlex.join(['simulate', 'pmt-outlook', *other_args, '--return', f'{assumed_return:g}']))
        elif pd.notna(security_id := row.get('securityId')):
            self.action_execute(f'simulate share-sell {security_id}')
        elif pd.notna(account_id := row.get('accountId')):
            is_securities_account = account_id in self._ctx.obj.portfolio.securities_accounts.index
            self.action_execute(f'simulate share-sell --account-id {account_id}' if is_securities_account else f'view cash-flows --account {account_id}')

    def _show_parameters(self, line: str, keep_fields: bool = False) -> None:
        parameters = self.query_one(_Parameters)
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
                # processed like a run, so the defaults the option callbacks take from the config are included
                defaults = command.make_context(names[-1], args, parent=ctx.parent, resilient_parsing=True).params
        except (ValueError, TyperException):
            command = self._commands

        path = self._path = ' '.join(names)
        self.query_one(_Menu).select(path)
        if not isinstance(command, TyperCommand):
            parameters.display = False
            return

        if keep_fields:  # the line comes from the fields, which keep their focus
            parameters.show_defaults(defaults)
        else:
            parameters.show(path, command, values, defaults, ready=lambda: setattr(self, '_parameters_line', parameters.command_line()))
        self._parameters_line = parameters.command_line()

    def action_execute(self, line: str, from_parameters: bool = False) -> None:
        # commands redirect the process-wide streams, so they must not overlap
        if all(worker.is_finished for worker in self.workers):
            self._show_parameters(line, keep_fields=from_parameters)
            if self._path:
                self._last_lines[self._path] = line
            self.query_one(_Parameters).border_title = Content(f'PARAMETERS │ {line}')
            self.query_one('#detail', Static).update('')
            output = self.query_one('#output')
            output.remove_children()
            self.query_one('#messages VerticalScroll').remove_children()
            self._message_count = 0
            self._count_messages()
            self.query_one('#running').visible = True
            rich_utils.MAX_WIDTH = output.scrollable_content_region.width  # the boxes of the help shall fit into the panel
            self.run_command(line)
        else:
            self.query_one(_Menu).select(self._path)  # a tab chosen meanwhile is not run
            self.bell()

    @work(thread=True)
    def run_command(self, line: str) -> None:
        buffer = _TerminalBuffer()

        def show(text: str, *tables: _ResultTable) -> None:
            self.call_from_thread(self._show_output, text, *tables)

        def show_message(message: str) -> None:
            self.call_from_thread(self._show_message, message)

        questions: list[str] = []

        def answer() -> str:
            question = buffer.take_prompt().rstrip(': ')
            if question in questions:  # asked again, so there is no default to take
                raise InputError(f'Missing: {question}, enter it in the parameters')
            questions.append(question)
            return '\n'

        obj = copy.copy(self._ctx.obj)
        obj.output = _TuiOutputStrategy(lambda df, options: show(buffer.take_new(), _ResultTable(df, options)), show_message)

        root = logging.getLogger()
        stdin, sys.stdin = sys.stdin, _DefaultStdin(answer)
        handlers, root.handlers = root.handlers, [_MessageHandler(show_message)]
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
        self.call_from_thread(setattr, self.query_one('#running'), 'visible', False)

    def _show_output(self, text: str, *tables: _ResultTable) -> None:
        self.query_one('#output').mount(*([Static(Text.from_ansi(text))] if text.strip() else []), *tables)

    def _invoke(self, args: list[str], obj: Any) -> None:
        if args[0] == _HELP:
            self._commands.get_help(self._ctx)
            return

        # a leading option would be parsed as one of pp-terminal itself and run its callbacks
        if args[0].startswith('-') or args[0] == _NOT_AVAILABLE:
            raise InputError(f'"{args[0]}" is not available inside the tui')

        name, command, remaining_args = self._commands.resolve_command(self._ctx, args)
        if command is not None:
            command.main(args=remaining_args, prog_name=name, obj=obj, standalone_mode=False)
