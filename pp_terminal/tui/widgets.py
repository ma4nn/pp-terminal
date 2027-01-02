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

from collections.abc import Hashable
from numbers import Number
from typing import Any, ClassVar

import pandas as pd
from rich.cells import cell_len
from rich.style import StyleType
from rich.table import Column
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.color import Color
from textual.content import Content
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Button, DataTable, SelectionList
from textual_plotext import PlotextPlot

from pp_terminal.domain.filters import drop_empty_values
from pp_terminal.output.strategy import RichOutputStrategy
from pp_terminal.output.table_decorator import Chart, TableDecorator, TableOptions, camel_case_to_title, sort_tree

_CHART_COLORS = ('primary', 'accent', 'success', 'warning', 'error', 'secondary')
_CHART_TICKS = 5
_FLASH_SECONDS = 5.0
_MIN_TEXT_WIDTH = 16  # the text columns are shortened to it at most, e.g. on small screens

type _Cell = tuple[Hashable, str]  # the key of the row and the header of the column
type _Cells = dict[_Cell, tuple[str, Any]]  # the text shown and the value


def _sort_key(column: pd.Series) -> pd.Series:
    """A series of values per row, e.g. of a sparkline, sorts by its change."""
    def change(values: Any) -> Any:
        if not isinstance(values, tuple):
            return values
        return values[-1] / values[0] - 1 if values and values[0] else float('nan')

    return column.map(change)


def _flash_color(before: Any, after: Any) -> str:
    def is_number(value: Any) -> bool:
        return isinstance(value, Number) and not isinstance(value, bool) and not pd.isna(value)

    if is_number(before) and is_number(after) and before != after:
        return 'success' if after > before else 'error'
    return 'accent'


def _marker(message: Any) -> Text:
    if not isinstance(message, dict):
        return Text()

    return Text('▌', style='message.error' if message['isError'] else 'message.warning')


def _changes(before: _Cells, after: _Cells) -> dict[_Cell, str]:  # the flash color per cell, also of a new row
    return {cell: _flash_color(before[cell][1], value) if cell in before else 'accent'
            for cell, (text, value) in after.items() if cell not in before or before[cell][0] != text}


class ResultTable(DataTable[Text]):  # pylint: disable=too-many-instance-attributes
    def __init__(self, df: pd.DataFrame, options: TableOptions) -> None:
        super().__init__(cursor_type='row', zebra_stripes=True)
        self._df = df
        self._options = options
        self._sorting: tuple[str, bool] | None = None  # the header and if ascending
        self._rows: list[Hashable] = []  # the keys in the order shown
        self._cells: _Cells = {}
        self._before: _Cells | None = None  # of the result before, the cells changed since flash
        self._flash_timer: Timer | None = None
        self._is_shown = df.index.isin(df.index)  # the table leaves out the empty rows
        self._text_headers: set[str] = set()  # of the columns that may be shortened, e.g. not of numbers
        self._widths: dict[str, int] = {}  # of the shortened columns, so that the others fit beside them
        self.messages: list[Any] = []  # of the rows shown
        self._show_titles()

    def on_mount(self) -> None:
        self._fill()
        self.app.theme_changed_signal.subscribe(self, lambda _: self._fill())  # its marked cells take the colors of the theme

    def on_resize(self) -> None:
        if self._fit_widths(self._cells) != self._widths:
            self._fill()

    @property
    def result(self) -> tuple[pd.DataFrame, TableOptions]:
        return self._df, self._options

    def update(self, other: 'ResultTable', flash: bool = True) -> None:  # keeps the cursor, the scroll position and the sorting
        self._df, self._options = other.result
        self._show_titles()
        self._sort()
        self._before = self._cells if flash else None
        self._fill()
        self._show_message(self.cursor_row)  # e.g. the cursor stays on the first row, which highlights no row again
        if self._flash_timer is not None:
            self._flash_timer.stop()
            self._flash_timer = None
        if flash:
            self._flash_timer = self.set_timer(_FLASH_SECONDS, self._end_flash)

    def _show_titles(self) -> None:  # as plain content, a str is parsed as markup, also the one a border title is read as
        self.border_title = Content(self._options.title.upper())
        self.border_subtitle = Content(self._options.caption)

    def _end_flash(self) -> None:
        self._before = None
        self._fill()

    def _fill(self) -> None:
        if self._df.empty:
            self.clear(columns=True)
            self._rows, self._cells = [], {}
            return

        # formatted like the command line output
        _, table, _ = RichOutputStrategy().result_table(self._df, self._options)

        self._find_shown()
        markers = [_marker(message) for message in self.messages]
        rows, cells = self._shown_cells(table)
        self._text_headers = {str(column.header).upper() for column in table.columns if column.justify == 'left'}
        self._widths = self._fit_widths(cells)
        changes = _changes(self._before, cells) if self._before is not None else {}
        colors = self.app.get_css_variables()

        def cell(markup: str, row_style: StyleType | None, column: Column, index: int) -> Text:  # the index after the body for the footer
            message = self.messages[index] if index < len(self.messages) else None
            is_error = message['columns'].get(str(column.header)) if isinstance(message, dict) else None
            flash = changes.get((rows[index], str(column.header).upper()))
            if flash is not None:
                # e.g. the color of a negative value could match the background
                background = Color.parse(colors[flash])
                plain = Text.from_markup(markup).plain
                return Text(plain, style=f"{row_style or ''} {background.get_contrast_text().rich_color.name} on {background.rich_color.name}", justify=column.justify)
            # tinted only, to tell it from a flashing cell
            tint = ''
            if is_error is not None:
                tint = f" on {Color.parse(colors['error-muted' if is_error else 'warning-muted']).rich_color.name}"
            return Text.from_markup(markup, style=f"{row_style or ''}{tint}", justify=column.justify, overflow='ellipsis')

        cursor, scroll = self.cursor_coordinate, self.scroll_offset
        cursor_row = self._rows[cursor.row] if cursor.row < len(self._rows) else None
        self.clear(columns=True)
        if markers:
            self.add_column(Text())
        for column in table.columns:
            self.add_column(Text(str(column.header), justify=column.justify), width=self._widths.get(str(column.header).upper()))
        for index, (row, values) in enumerate(zip(table.rows, zip(*(column.cells for column in table.columns)))):
            self.add_row(*([markers[index] if index < len(markers) else Text()] if markers else []),
                         *(cell(str(value), row.style, column, index) for value, column in zip(values, table.columns)))
        if table.show_footer:
            self.add_row(*([Text()] if markers else []),
                         *(cell(str(column.footer), 'table.footer', column, len(table.rows)) for column in table.columns))
        self._rows, self._cells = rows, cells
        self.scroll_to(scroll.x, scroll.y, animate=False, immediate=True)
        self.cursor_coordinate = cursor._replace(row=rows.index(cursor_row)) if cursor_row in rows else cursor  # on its row, e.g. moved by a sorting

    def _fit_widths(self, cells: _Cells) -> dict[str, int]:  # the widest text columns are shortened first
        if not cells or not self.size.width:
            return {}

        widths: dict[str, int] = {}
        for (_, column), (text, _) in cells.items():
            widths[column] = max(widths.get(column, cell_len(column)), cell_len(text))
        markers = 1 if self.messages else 0
        available = self.scrollable_content_region.width - (len(widths) + markers) * 2 * self.cell_padding - markers
        texts = {column: width for column, width in widths.items() if column in self._text_headers and width > _MIN_TEXT_WIDTH}
        others = sum(width for column, width in widths.items() if column not in texts)
        limit = max(texts.values(), default=0)
        while limit > _MIN_TEXT_WIDTH and others + sum(min(width, limit) for width in texts.values()) > available:
            limit -= 1
        return {column: limit for column, width in texts.items() if width > limit}

    def _find_shown(self) -> None:
        # the table drops the empty rows
        shown = self._df.drop(columns=list(self._options.table_hidden_columns), errors='ignore').pipe(drop_empty_values, self._options.keep_columns)
        self._is_shown = self._df.index.isin(shown.index)
        has_messages = 'messages' in self._df.columns and self._df['messages'].notna().any()
        body_length = self._is_shown.sum() - self._options.footer_lines  # the total and footer rows have none
        self.messages = self._df.loc[self._is_shown, 'messages'].tolist()[:body_length] if has_messages else []

    def _shown_cells(self, table: TableDecorator) -> tuple[list[Hashable], _Cells]:  # the key of each row in the order shown, the footer last
        names = {camel_case_to_title(str(name)).upper(): name for name in self._df.columns}
        cells: _Cells = {}
        for column in table.columns:
            header, name = str(column.header).upper(), names.get(str(column.header).upper())
            for (key, row), markup in zip(table.sources, [*column.cells, column.footer]):
                cells[key, header] = (Text.from_markup(str(markup)).plain, row.get(name) if name is not None else None)
        return [key for key, _ in table.sources], cells

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._show_message(event.cursor_row)

    def _show_message(self, row: int) -> None:
        message = self.messages[row] if row < len(self.messages) else None
        self.border_subtitle = Content.from_rich_text(Text.from_markup(RichOutputStrategy().render_violations([message['text']], message['isError'], {})), self.app.console) \
            if message else Content(self._options.caption)  # below its rows, instead of the caption

    def source_row(self, row: int) -> pd.Series:
        is_body_row = row < self._is_shown.sum() - self._options.footer_lines
        return self._df.reset_index()[self._is_shown].iloc[row] if is_body_row else pd.Series()

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        header = event.label.plain
        self._sorting = (header, self._sorting != (header, True))  # a second click on the same header reverses
        self._sort()
        self._fill()

    def _sort(self) -> None:
        if self._sorting is None:
            return

        header, ascending = self._sorting
        body_length = len(self._df) - self._options.footer_lines
        body = self._df.iloc[:body_length]
        column = next((column for column in body.columns if camel_case_to_title(str(column)).upper() == header), None)
        if self._options.tree is not None:
            body = body if column is None else sort_tree(body, self._options.tree, column, ascending, _sort_key)
        else:
            body = body.sort_index(ascending=ascending) if column is None else body.sort_values(column, ascending=ascending, key=_sort_key)
        self._df = pd.concat([body, self._df.iloc[body_length:]])


class ResultChart(PlotextPlot):

    def __init__(self, df: pd.DataFrame, options: TableOptions, chart: Chart) -> None:
        super().__init__()
        self._df = df.dropna(subset=[chart.x])
        self._options = options
        self._chart = chart
        self.border_title = Content(chart.title.upper())

    @property
    def result(self) -> tuple[pd.DataFrame, TableOptions, Chart]:
        return self._df, self._options, self._chart

    def update(self, other: 'ResultChart') -> None:
        self._df, self._options, self._chart = other.result
        self.border_title = other.border_title
        self._draw()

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
            plt.yticks(ticks, [Text.from_markup(self._options.value_formatter(float(tick), self._chart.y[0], self._df.iloc[0], self._options.units.get(self._chart.y[0]))).plain for tick in ticks])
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
