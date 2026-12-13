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

from typing import Any, ClassVar

import pandas as pd
from rich.style import StyleType
from rich.table import Column
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.color import Color
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, SelectionList
from textual_plotext import PlotextPlot

from pp_terminal.data.filters import drop_empty_values
from pp_terminal.output.strategy import RichOutputStrategy
from pp_terminal.output.table_decorator import Chart, TableOptions, camel_case_to_title, sort_tree

_CHART_COLORS = ('primary', 'accent', 'success', 'warning', 'error', 'secondary')
_CHART_TICKS = 5


def _sort_key(column: pd.Series) -> pd.Series:
    """A series of values per row, e.g. of a sparkline, sorts by its change."""
    def change(values: Any) -> Any:
        if not isinstance(values, tuple):
            return values
        return values[-1] / values[0] - 1 if values and values[0] else float('nan')

    return column.map(change)


class ResultTable(DataTable[Text]):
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
        if self._options.tree is not None:
            body = body if column is None else sort_tree(body, self._options.tree, column, ascending, _sort_key)
        else:
            body = body.sort_index(ascending=ascending) if column is None else body.sort_values(column, ascending=ascending, key=_sort_key)
        self._df = pd.concat([body, self._df.iloc[body_length:]])
        self._fill()


class ResultChart(PlotextPlot):
    def __init__(self, df: pd.DataFrame, options: TableOptions, chart: Chart) -> None:
        super().__init__()
        self._df = df.dropna(subset=[chart.x])
        self._options = options
        self._chart = chart
        self.border_title = Content(chart.title.upper())

    def on_mount(self) -> None:
        super().on_mount()
        self._draw()
        self.app.theme_changed_signal.subscribe(self, lambda _: self._draw())

    def _draw(self) -> None:
        plt = self.plt
        plt.clear_data()
        colors = self.app.get_css_variables()
        x = self._df[self._chart.x].tolist()
        for column, color in zip(self._chart.y, _CHART_COLORS * len(self._chart.y)):
            plt.plot(x, self._df[column].tolist(), marker='braille', color=Color.parse(colors[color]).rgb, label=camel_case_to_title(column))

        values = self._df[list(self._chart.y)].stack()
        if not values.empty:
            ticks = [values.min() + (values.max() - values.min()) * index / (_CHART_TICKS - 1) for index in range(_CHART_TICKS)]
            # labeled like the cells of the table
            plt.yticks(ticks, [Text.from_markup(self._options.value_formatter(float(tick), self._chart.y[0], self._df.iloc[0])).plain for tick in ticks])
        self.refresh()


class Fields(Button):
    def __init__(self, names: list[str], selected: list[str]) -> None:
        super().__init__(compact=True)
        self.names = names
        self.choose(selected)

    def choose(self, selected: list[str]) -> None:
        self.selected = selected
        self.label = ', '.join(selected) or 'default'


class FieldsDialog(ModalScreen[list[str]]):
    DEFAULT_CSS = """
    FieldsDialog { align: center middle; }
    FieldsDialog SelectionList { width: 60; height: auto; max-height: 90%; border: solid $border; border-title-color: $primary; border-subtitle-color: $text-muted; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding('escape', 'apply', 'Apply'),
        Binding('shift+up', 'move(-1)', 'Move up'),
        Binding('shift+down', 'move(1)', 'Move down'),
    ]

    def __init__(self, fields: Fields) -> None:
        super().__init__()
        self._names = [*fields.selected, *(name for name in fields.names if name not in fields.selected)]  # in their column order
        self._selected = fields.selected

    def compose(self) -> ComposeResult:
        fields = SelectionList[str](*self._options(self._selected))
        fields.border_title = 'FIELDS'
        fields.border_subtitle = 'space: tick, shift+↑↓: move, esc: apply'
        yield fields

    def _options(self, selected: list[str]) -> list[tuple[str, str, bool]]:
        return [(name, name, name in selected) for name in self._names]

    def action_move(self, offset: int) -> None:
        fields = self.query_one(SelectionList)
        index = fields.highlighted
        if index is None or not 0 <= index + offset < len(self._names):
            return

        selected = fields.selected
        self._names.insert(index + offset, self._names.pop(index))
        fields.clear_options()
        fields.add_options(self._options(selected))
        fields.highlighted = index + offset

    def action_apply(self) -> None:
        selected = self.query_one(SelectionList).selected
        self.dismiss([name for name in self._names if name in selected])
