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

from abc import abstractmethod, ABC
from dataclasses import replace
from datetime import datetime, time
from enum import Enum
from typing import Any

import numpy as np
import pandas as pd
import rich
from rich.console import NewLine
from rich.markup import escape
from rich.text import Text
from rich.theme import Theme

from .table_decorator import TableDecorator, TableOptions, colorize, row_keys, sequence_columns, tree_labels


class OutputFormat(str, Enum):
    TABLE = 'table'
    CSV = 'csv'
    JSON = 'json'
    EXCEL = 'excel'


AMBER = 'dark_orange'
BOLD_AMBER = f'bold {AMBER}'
RED = 'red'
YELLOW = 'yellow'

THEME = Theme({
    'table.title': f'bold black on {AMBER}',
    'table.header': BOLD_AMBER,
    'table.footer': BOLD_AMBER,
    'negative': RED,
    'positive': 'green',
    'tag.hint': 'bold black on cornflower_blue',
    'tag.warning': f'bold black on {YELLOW}',
    'tag.error': f'bold black on {RED}',
    'tag.info': 'bold black on white',
    'tag.debug': 'bold black on grey50',
    'message.warning': YELLOW,
    'message.error': RED,
    'price.current': 'green',
    'price.recent': YELLOW,
    'price.outdated': RED,
    'command': AMBER,
})


class Console(rich.console.Console):
    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault('theme', THEME)
        kwargs.setdefault('highlight', False)
        super().__init__(**kwargs)

    def print(self, *objects: Any, **kwargs: Any) -> None:
        kwargs['end'] = ''  # no newline at the end by default
        kwargs.setdefault('soft_wrap', True)
        super().print(*objects, **kwargs)


def _tag(label: str, style: str) -> str:
    return colorize(f' {label} ', style)


class OutputStrategy(ABC):
    @abstractmethod
    def result_table(self, df: pd.DataFrame | None, options: TableOptions) -> Any:
        pass

    def hint(self, message: str) -> str:  # pylint: disable=unused-argument
        return ''

    def warning(self, message: str) -> str:  # pylint: disable=unused-argument
        return ''

    def render_messages(self, messages: list[str], is_error: bool) -> str:  # pylint: disable=unused-argument
        return '; '.join(messages)

    def render_violations(self, messages: list[str], is_error: bool, columns: dict[str, bool]) -> Any:  # pylint: disable=unused-argument
        return self.render_messages(messages, is_error)

    def empty_result(self) -> str:
        return ''

    def text(self, message: str) -> str:  # pylint: disable=unused-argument
        return ''

    def introduction(self, message: str) -> str:  # pylint: disable=unused-argument
        return ''


class RichOutputStrategy(OutputStrategy):
    def result_table(self, df: pd.DataFrame | None, options: TableOptions) -> Any:
        if df is None or df.empty:
            return [self.empty_result(), NewLine()]

        keys = row_keys(df, options)  # e.g. of a hidden column
        if options.tree is not None:
            df = df.assign(**{options.tree.column: tree_labels(df, options.tree)})
        df = df.drop(columns=list(options.table_hidden_columns), errors='ignore')
        options = replace(options, show_index=options.show_index and df.index.name not in options.table_hidden_columns)
        table = TableDecorator(options)
        table.add_df(df, keys)

        return [NewLine(), table, NewLine()]

    def hint(self, message: str) -> str:
        return _tag('HINT', 'tag.hint') + ' ' + self.text(message)

    def warning(self, message: str) -> str:
        return _tag('WARN', 'tag.warning') + ' ' + self.text(message)

    def render_messages(self, messages: list[str], is_error: bool) -> str:
        if not messages:
            return ''
        tag, color = (_tag('ERR', 'tag.error'), 'message.error') if is_error else (_tag('WARN', 'tag.warning'), 'message.warning')
        return f'{tag} {colorize("; ".join(messages), color)}'

    def render_violations(self, messages: list[str], is_error: bool, columns: dict[str, bool]) -> Any:
        return self.render_messages([escape(message) for message in messages], is_error)  # e.g. an attribute name with brackets

    def text(self, message: str) -> str:
        return message + "\n"

    def introduction(self, message: str) -> str:
        return "\n" + self.text(message)

    def empty_result(self) -> str:
        return 'No data. '


class CsvOutputStrategy(OutputStrategy):
    def result_table(self, df: pd.DataFrame | None, options: TableOptions) -> Any:
        if df is None:
            return self.empty_result()

        df = df.drop(columns=sequence_columns(df))
        # as precise as json; as text, not markup: brackets in the values stay
        return (Text(df.to_csv(index=options.show_index, float_format=lambda value: np.format_float_positional(round(value, 10), trim='0'))), )


class JsonOutputStrategy(OutputStrategy):
    def render_messages(self, messages: list[str], is_error: bool) -> Any:
        if not messages:
            return None
        return {'severity': 'error' if is_error else 'warning', 'text': '; '.join(messages)}

    def result_table(self, df: pd.DataFrame | None, options: TableOptions) -> Any:
        if df is None:
            return (self.empty_result(), )

        if options.show_index:
            df = df.reset_index()
        return (Text(df.apply(iso_dates).to_json(orient='records', date_format='iso')), )

    def empty_result(self) -> str:
        return '[]'


def iso_dates(column: pd.Series) -> pd.Series:
    """Dates as Portfolio Performance stores them: a plain date if no value of the column has a time, ISO 8601 otherwise."""
    is_datetime = column.map(lambda value: isinstance(value, datetime) and pd.notna(value))
    if not is_datetime.any():
        return column

    date_only = all(value.time() == time() for value in column[is_datetime])
    return column.astype(object).where(~is_datetime, column[is_datetime].map(lambda value: value.strftime('%Y-%m-%d') if date_only else value.isoformat()))
