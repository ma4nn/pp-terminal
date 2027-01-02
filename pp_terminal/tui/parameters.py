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

import shlex
from dataclasses import dataclass, field as dataclass_field
from datetime import datetime
from enum import Enum
from typing import Any, cast

import pandas as pd
from textual.containers import Grid, Horizontal, Vertical
from textual.widget import Widget
from textual.widgets import Checkbox, Input, Label, Select
from typer.core import TyperArgument, TyperCommand, TyperOption

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.tui.widgets import Fields

_INPUT_WIDTH = 14
_CHOICE_WIDTH = 24
_PARAMETER_GUTTER = 2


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


@dataclass(frozen=True)
class Choices:
    values: dict[str, pd.Series]
    attribute_columns: dict[str, str]
    field_names: dict[str, list[str]] = dataclass_field(default_factory=dict)  # listed in the background, until then the fields are typed

    @classmethod
    def of(cls, portfolio: Portfolio) -> 'Choices':
        choices = cls({}, {})
        choices.update(portfolio)
        return choices

    def update(self, portfolio: Portfolio) -> None:  # in place, the panels share them, the field names are listed again
        self.values.clear()
        self.values.update({'security_id': portfolio.securities['name'], 'account_id': portfolio.securities_accounts['name'], 'account': portfolio.deposit_accounts['name']})
        self.attribute_columns.clear()
        self.attribute_columns.update({uuid: attribute.column for uuid, attribute in (portfolio.security_attributes | portfolio.account_attributes).items()})


class Parameters(Vertical):
    def __init__(self, choices: Choices, collapsed: bool) -> None:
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
    def fields_button(self) -> Fields | None:
        return next((field for _, field in self._fields if isinstance(field, Fields)), None) if not self.is_empty else None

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
            field = Fields(names, [name for name in names if name.lower() in selected])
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
            if isinstance(field, Fields):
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
