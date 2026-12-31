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

import re
from collections.abc import Hashable
from dataclasses import dataclass, field, replace
from typing import Literal, Callable, Any

import pandas as pd
from rich import box
from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, RenderResult
from rich.markup import escape
from rich.table import Column, Table
from rich.text import Text

from pp_terminal.domain.filters import drop_empty_values
from pp_terminal.utils.helper import format_money, format_shares, format_percent
from pp_terminal.domain.schemas import Attribute, Money, PriceFreshness

TOTAL_LABEL = 'TOTAL'
_SPARKLINE_BARS = '▁▂▃▄▅▆▇█'
_BAR_EIGHTHS = ' ▏▎▍▌▋▊▉'
_BAR_WIDTH = 10
_UNLIMITED_WIDTH = 10_000
_MIN_TREE_LABEL_WIDTH = 8  # the labels of a tree are cut to it at most, beside their branches
_BAR_BLANK = '\u2800'  # unlike a space neither stripped nor wrapped at, keeps the values aligned


def camel_case_to_title(column_name: str) -> str:
    """
    Convert camelCase column names to Title Case with proper acronym handling.

    Examples:
        accountId -> Account ID
        securityId -> Security ID
        isRetired -> Is Retired
        wkn -> WKN
        isin -> ISIN
        expectedReturn1 -> Expected Return 1
    """
    acronyms = {'Id': 'ID', 'Wkn': 'WKN', 'Isin': 'ISIN', 'Eur': 'EUR', 'Usd': 'USD', 'Vap': 'VAP', 'Ter': 'TER'}

    # Insert space before uppercase letters that follow lowercase letters
    # accountId -> account Id
    text = re.sub('([a-z])([A-Z0-9])', r'\1 \2', column_name)

    # Insert space before uppercase letter followed by lowercase (handles sequences of caps)
    # XMLParser -> XML Parser
    text = re.sub(r'(?<=[A-Z])(?=[A-Z][a-z])', ' ', text)

    text = text.title()

    for acronym, replacement in acronyms.items():
        text = re.sub(rf'\b{acronym}\b', replacement, text)

    return text


def colorize(text: str, color: str) -> str:
    return f'[{color}]{text}[/{color}]'


def sparkline(values: tuple[float, ...]) -> str:
    low, high = min(values), max(values)
    if high == low:  # unchanged, at half height
        return _SPARKLINE_BARS[len(_SPARKLINE_BARS) // 2 - 1] * len(values)
    scale = (len(_SPARKLINE_BARS) - 1) / (high - low)
    bars = ''.join(_SPARKLINE_BARS[round((value - low) * scale)] for value in values)
    return colorize(bars, 'negative' if values[-1] < values[0] else 'positive')


def horizontal_bar(value: float, maximum: float, width: int = _BAR_WIDTH) -> str:
    """A horizontal bar of fixed width, filled in eighths of a cell in proportion to the maximum."""
    eighths = round(max(value, 0.0) / maximum * width * 8) if maximum > 0 else 0
    full, rest = divmod(min(eighths, width * 8), 8)
    return ('█' * full + (_BAR_EIGHTHS[rest] if rest else '')).ljust(width, _BAR_BLANK)


def sequence_columns(df: pd.DataFrame) -> list[str]:
    """Columns holding a series of values per row, e.g. for a sparkline, which flat formats like csv cannot take."""
    return [column for column in df.columns if df[column].map(lambda value: isinstance(value, tuple)).any()]


def format_value(value: Any, column_name: str, row: pd.Series, attribute_types: dict[str, str] | None = None) -> str:
    if isinstance(value, tuple):
        return sparkline(value) if value else ''

    converter = (attribute_types or {}).get(column_name, '')
    if (column_name.lower() == 'shares' or 'ShareConverter' in converter) and isinstance(value, float):
        return format_shares(value)

    if 'Percent' in converter and isinstance(value, float):
        return format_percent(value)
    if 'DateConverter' in converter and isinstance(value, pd.Timestamp):
        return str(value.strftime('%Y-%m-%d'))

    if isinstance(value, Money):
        formatted = format_money(float(value), row['currency'] if 'currency' in row else column_name)
        return colorize(formatted, 'negative') if round(value, 2) < 0 else formatted

    text = '' if value is pd.NaT else str(value)
    return text if column_name == 'messages' else escape(text)  # only the messages of the output strategy are markup, not e.g. a security name with brackets


def non_summable_attribute_columns(attributes: dict[str, Attribute]) -> tuple[str, ...]:
    """Percentages and quotes of different entities cannot be added up, so their columns must stay out of the total."""
    return tuple(attr.column for attr in attributes.values() if 'Percent' in attr.converter or 'QuoteConverter' in attr.converter)


def attribute_value_formatter(attributes: dict[str, Attribute]) -> Callable[[Any, str, pd.Series], str]:
    """Formatter that knows the converter type behind each attribute column (percent, …)."""
    converters = {attr.column: attr.converter for attr in attributes.values()}

    def formatter(value: Any, column_name: str, row: pd.Series) -> str:
        return format_value(value, column_name, row, converters)

    return formatter


def price_freshness_formatter(formatter: Callable[[Any, str, pd.Series], str], freshness: dict[str, pd.Series]) -> Callable[[Any, str, pd.Series], str]:
    """Marks the prices of the columns given, by the freshness per row label."""
    def format_with_freshness(value: Any, column_name: str, row: pd.Series) -> str:
        formatted = formatter(value, column_name, row)
        state = freshness[column_name].get(row.name) if column_name in freshness and pd.notna(value) else None
        return f'{formatted} {colorize("●", f"price.{state.value}")}' if isinstance(state, PriceFreshness) else formatted

    return format_with_freshness


@dataclass(frozen=True)
class Chart:
    title: str
    x: str
    y: tuple[str, ...]  # columns of the same unit, plotted as lines over x


@dataclass(frozen=True)
class Tree:
    column: str  # labeled with the branches of the tree
    depth: str  # column of the depth below the root, the rows in tree order


def tree_labels(df: pd.DataFrame, tree: Tree) -> pd.Series:
    """The labels of the tree column prefixed with the branches leading to them."""
    depths = df[tree.depth].tolist()

    def has_next_sibling(position: int, depth: int) -> bool:
        following = next((other for other in depths[position + 1:] if other <= depth), None)
        return following == depth

    prefixes = []
    for position, depth in enumerate(depths):
        lines = ''.join('│  ' if has_next_sibling(position, level) else '   ' for level in range(1, depth))
        branch = '├─ ' if has_next_sibling(position, depth) else '└─ '
        prefixes.append(lines + branch if depth > 0 else '')

    return pd.Series(prefixes, index=df.index) + df[tree.column].astype(str)


def sort_tree(df: pd.DataFrame, tree: Tree, column: str, ascending: bool, key: Callable[[pd.Series], pd.Series] | None = None) -> pd.DataFrame:
    """Sorts the subcategories of each row among themselves, keeping the tree."""
    values = (key(df[column]) if key else df[column]).tolist()
    children: dict[int, list[int]] = {-1: []}
    parents = [(-1, -1)]
    for position, depth in enumerate(df[tree.depth]):
        while parents[-1][1] >= depth:
            parents.pop()
        children[parents[-1][0]].append(position)
        children[position] = []
        parents.append((position, depth))

    def ordered(parent: int) -> list[int]:
        missing = [child for child in children[parent] if pd.isna(values[child])]
        present = sorted((child for child in children[parent] if not pd.isna(values[child])), key=lambda child: values[child], reverse=not ascending)
        return [position for child in present + missing for position in [child, *ordered(child)]]

    return df.iloc[ordered(-1)]


@dataclass
class TableOptions:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    title: str = ''
    caption: str = ''
    keep_columns: tuple[str, ...] = ()  # columns the user asked for explicitly, kept even when empty
    show_index: bool = True
    table_hidden_columns: tuple[str, ...] = ()  # a listed index name hides the index as well
    show_total: bool = True
    non_summable_columns: tuple[str, ...] = ()  # numeric columns whose sum is meaningless, e.g. percentages
    ratio_columns: dict[str, tuple[str, str]] = field(default_factory=dict)  # totalled as sum(numerator) / sum(denominator)
    footer_lines: int = 0
    value_formatter: Callable[[Any, str, pd.Series], str] = format_value
    dimmed_rows: set[Any] = field(default_factory=set)
    charts: tuple[Chart, ...] = ()  # drawn by front ends that can, e.g. the tui
    bars: tuple[str, ...] = ()  # numeric columns drawn with a bar after their value, scaled to the largest one
    tree: Tree | None = None
    row_key: tuple[str, ...] = ()  # columns that identify a row if not its index, e.g. to flash the changes when the tui shows the result again


def total_row(df: pd.DataFrame, options: TableOptions) -> pd.Series:
    summed_rows = df.iloc[:-options.footer_lines] if options.footer_lines > 0 else df
    numeric = summed_rows.select_dtypes(include='number')
    prices = [col for col in numeric.columns if str(col).lower().endswith('price')]  # summing prices is meaningless
    sums = numeric.sum()
    row = sums.drop([*options.non_summable_columns, *prices, *options.ratio_columns], errors='ignore').astype(object)
    for column, (numerator, denominator) in options.ratio_columns.items():
        if column in df.columns and sums.get(denominator):
            row[column] = float(sums[numerator] / sums[denominator])
    if 'currency' in df.columns and not (currency_mode := df['currency'].mode()).empty:
        row['currency'] = currency_mode[0]
    if not options.show_index:
        first_col = next((col for col in df.columns if col != 'currency' and col not in numeric.columns), None)
        if first_col:
            row[first_col] = TOTAL_LABEL

    return row


def row_keys(df: pd.DataFrame, options: TableOptions) -> list[Hashable]:  # kept by a row when the result is made again
    key = list(options.row_key)
    if key and set(key) <= set(df.columns) and not df.duplicated(key).any():
        return list(df[key].itertuples(index=False, name=None))
    return list(df.index) if df.index.is_unique else list(range(len(df)))


def _shorten_tree(column: Column, excess: int) -> None:
    """Cuts the labels of a tree instead of wrapping them apart from their branches, unless too little of them would be left."""
    labels = [Text.from_markup(str(cell)).plain for cell in [column.header, *column.cells]]
    width = max(map(cell_len, labels)) - excess
    branches = max(cell_len(label) - cell_len(label.lstrip('│├└─ ')) for label in labels)
    if width >= branches + _MIN_TREE_LABEL_WIDTH:
        column.max_width = width
    else:
        column.no_wrap = False


class TableDecorator(Table):
    _options: TableOptions
    _df: pd.DataFrame

    def __init__(self, options: TableOptions) -> None:
        self._options = options
        self._source_parts: list[tuple[list[Hashable], pd.DataFrame]] = []  # the keys and the values of the rows added, the footer last
        self._tree_column: Column | None = None

        super().__init__(show_footer=self.show_default_footer, box=box.HORIZONTALS, show_edge=False, padding=(0, 1, 0, 0), min_width=cell_len(options.title) + 2)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        if not self.columns:
            return

        tree = self._tree_column
        if tree is not None:
            tree.no_wrap, tree.max_width = True, None
        unlimited = console.measure(self, options=options.update_width(_UNLIMITED_WIDTH))
        excess = unlimited.maximum - options.max_width
        if self._options.bars and (excess > 0 if tree is not None else unlimited.minimum > options.max_width):  # too narrow, the bars are left out
            yield from TableDecorator(replace(self._options, bars=())).add_df(self._df).__rich_console__(console, options)
            return
        if tree is not None and excess > 0:
            _shorten_tree(tree, excess)

        title, caption = self._options.title, self._options.caption
        width = console.measure(self, options=options).maximum
        caption_fits = cell_len(title) + cell_len(caption) + 3 <= width

        if title:
            title_bar = Table.grid(expand=True)
            title_bar.add_column(ratio=1)
            title_bar.add_column(justify='right')
            title_bar.add_row(f' {title}', f'{caption} ' if caption_fits else ' ', style='table.title')
            yield from console.render(title_bar, options.update_width(width))

        yield from super().__rich_console__(console, options)

        if caption and not (title and caption_fits):
            yield Text(caption, style='table.caption')

    @property
    def sources(self) -> list[tuple[Hashable, pd.Series]]:  # made only once asked for, e.g. by the tui
        return [(key, row) for keys, df in self._source_parts for key, (_, row) in zip(keys, df.iterrows())]

    @property
    def show_default_footer(self) -> bool:
        return self._options.show_total and self._options.footer_lines == 0  # multiple footer lines are not supported in rich by default

    def add_df(self, df: pd.DataFrame, keys: list[Hashable] | None = None) -> 'TableDecorator':
        self._df = df
        keys = keys if keys is not None else row_keys(df, self._options)
        shown = df.pipe(drop_empty_values, self._options.keep_columns)
        keys = [key for key, is_shown in zip(keys, df.index.isin(shown.index)) if is_shown]
        df = shown
        if df.empty:
            return self

        summable_row = total_row(df, self._options)
        right_justified = df.select_dtypes(include='number').columns if (df.dtypes == float).any() else ()  # all-integer tables stay left-justified

        # in case we have multiple footer lines, insert the total value into the right position in the dataframe
        footer_rows = None
        if self._options.show_total and not self.show_default_footer:
            footer_rows = df.iloc[-self._options.footer_lines:, :]
            df = df.iloc[:-self._options.footer_lines, :]
            footer_rows = pd.concat([df, summable_row.to_frame().T, footer_rows], ignore_index=True)

        # add index column if show_index is enabled
        if self._options.show_index:
            footer_value = TOTAL_LABEL if self._options.show_total else ''
            self.add_column('ID', footer=footer_value if self.show_default_footer else '', justify='left')

        # add DataFrame columns to the table
        for column in df.columns:
            if str(column) == 'currency':
                continue

            footer_value = self._options.value_formatter(summable_row[column], str(column), summable_row) if self._options.show_total and column in summable_row.index else ''
            justify = 'right' if column in right_justified else 'left'  # type: Literal["right", "left"]

            column_title = camel_case_to_title(str(column)).upper()

            self.add_column(column_title, footer=footer_value if self.show_default_footer else '', justify=justify)
            if self._options.tree is not None and column == self._options.tree.column:
                self._tree_column = self.columns[-1]

        for label, row_data in zip(df.index, self._prepare_rows(df)):
            self.add_row(*row_data, style='dim' if label in self._options.dimmed_rows else None)
        self._source_parts = [(keys, df)]
        if self.show_default_footer:
            self._source_parts.append(([('footer',)], summable_row.to_frame().T))

        if footer_rows is None:
            return self

        self._print_footer(footer_rows)
        self._source_parts += [([('total',)], summable_row.to_frame().T), (keys[len(df):], footer_rows.iloc[-self._options.footer_lines:])]

        return self

    def _print_footer(self, df: pd.DataFrame) -> None:
        self.add_section()

        for i, row_data in enumerate(self._prepare_rows(df.iloc[-(self._options.footer_lines + 1):])):
            self.add_row(*row_data, style='table.footer' if i == 0 else None)

    def _prepare_rows(self, df: pd.DataFrame) -> list[list[str]]:
        maxima = {column: df[column].max() for column in self._options.bars if column in df.columns}
        rows = []
        for index, row in df.iterrows():
            row_data = [str(index)] if self._options.show_index else []
            row_data.extend([self._format_cell(value, str(column), row, maxima) for column, value in row.drop('currency', errors='ignore').items()])
            rows.append(row_data)

        return rows

    def _format_cell(self, value: Any, column: str, row: pd.Series, maxima: dict[str, Any]) -> str:
        formatted = self._options.value_formatter(value, column, row)
        if column not in maxima or not isinstance(value, (int, float)) or pd.isna(value):
            return formatted
        return f'{formatted}{_BAR_BLANK}{horizontal_bar(float(value), float(maxima[column]))}'  # not wrapped apart
