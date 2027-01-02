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

import re

import pandas as pd
import pytest
from rich.console import Console

from pp_terminal.output.strategy import THEME, RichOutputStrategy
from pp_terminal.domain.schemas import Attribute, PriceFreshness
from pp_terminal.output.table_decorator import TableDecorator, TableOptions, Tree, Unit, total_row, attribute_units, price_freshness_formatter, sort_tree, tree_labels

DIM = '\x1b[2m'
ESCAPE = '\x1b['


def _render(table: TableDecorator) -> str:
    console = Console(force_terminal=True, width=200, theme=THEME)
    with console.capture() as capture:
        console.print(table)
    return capture.get()


def _line_with(out: str, needle: str) -> str:
    return next(line for line in out.splitlines() if needle in line)


def test_dimmed_rows_are_grayed_out() -> None:
    df = pd.DataFrame({'name': ['Active One', 'Retired One']}, index=['a', 'r'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False, dimmed_rows={'r'}))
    table.add_df(df)

    out = _render(table)
    active_line = next(line for line in out.splitlines() if 'Active One' in line)
    retired_line = next(line for line in out.splitlines() if 'Retired One' in line)

    assert DIM in retired_line
    assert DIM not in active_line


def test_no_row_is_dimmed_by_default() -> None:
    df = pd.DataFrame({'name': ['One', 'Two']}, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    assert DIM not in _render(table)


def test_footer_shows_correct_total_for_money_column() -> None:
    df = pd.DataFrame({
        'name': ['Alpha', 'Beta'],
        'balance': [111.0, 222.0],
        'currency': ['EUR', 'EUR'],
    }, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, show_total=True))
    table.add_df(df)

    out = _render(table)

    assert '111.00' in out
    assert '222.00' in out
    total_line = _line_with(out, 'TOTAL')
    assert '333.00' in total_line


def test_footer_skips_price_column_total() -> None:
    df = pd.DataFrame({
        'name': ['Alpha', 'Beta'],
        'balance': [111.0, 222.0],
        'purchasePrice': [400.0, 500.0],
        'currency': ['EUR', 'EUR'],
    }, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, units={'purchasePrice': Unit.PRICE}, show_total=True))
    table.add_df(df)

    total_line = _line_with(_render(table), 'TOTAL')

    assert '333.00' in total_line
    assert '900' not in total_line


def test_footer_skips_price_column_total_without_a_text_column() -> None:
    df = pd.DataFrame({'purchasePrice': [400.0, 500.0], 'balance': [111.0, 222.0], 'currency': ['EUR', 'EUR']}, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, units={'purchasePrice': Unit.PRICE}, show_total=True))
    table.add_df(df)

    total_line = _render(table).splitlines()[-1]

    assert '333.00' in total_line
    assert '900' not in total_line


def test_footer_skips_non_summable_columns() -> None:
    df = pd.DataFrame({
        'name': ['Alpha', 'Beta'],
        'balance': [111.0, 222.0],
        'ter': [0.1, 0.2],
        'currency': ['EUR', 'EUR'],
    }, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, show_total=True, units={'ter': Unit.PERCENT}))
    table.add_df(df)

    out = _render(table)
    total_line = _line_with(out, 'TOTAL')

    assert '333.00' in total_line
    assert '0.3' not in total_line
    assert '0.1' in out  # the column itself is still rendered, only its total is dropped


def test_ratio_column_totals_as_ratio_of_sums() -> None:
    df = pd.DataFrame({'tax': [10.0, 30.0], 'proceeds': [100.0, 100.0], 'ratio': [0.1, 0.3]})

    row = total_row(df, TableOptions(ratio_columns={'ratio': ('tax', 'proceeds')}))

    assert row['ratio'] == pytest.approx(0.2)


def test_ratio_column_total_stays_empty_without_denominator() -> None:
    df = pd.DataFrame({'tax': [0.0], 'proceeds': [0.0], 'ratio': [float('nan')]})

    row = total_row(df, TableOptions(ratio_columns={'ratio': ('tax', 'proceeds')}))

    assert 'ratio' not in row.index


def test_non_summable_columns_stay_right_justified() -> None:
    """Dropping a column from the total must not turn it into a left-justified text column."""
    df = pd.DataFrame({'name': ['Alpha'], 'ter': [0.1]}, index=['a'])
    table = TableDecorator(TableOptions(show_index=False, show_total=True, units={'ter': Unit.PERCENT}))
    table.add_df(df)

    value_line = _line_with(re.sub(r'\x1b\[[0-9;]*m', '', _render(table)), '0.10%')

    assert value_line.endswith('0.10% ')


def test_total_excludes_footer_lines_and_precedes_them() -> None:
    df = pd.DataFrame({
        'name': ['Alpha', 'Beta', 'Later'],
        'balance': [111.0, 222.0, 999.0],
        'currency': ['EUR', 'EUR', 'EUR'],
    }, index=['a', 'b', 'c'])
    table = TableDecorator(TableOptions(show_index=False, show_total=True, footer_lines=1))
    table.add_df(df)

    out = _render(table)

    total_line = _line_with(out, 'TOTAL')
    assert '333.00' in total_line
    assert '332' not in out  # 111 + 222 + 999 = 1332 would include the footer line
    assert out.find('TOTAL') < out.find('Later')


def test_show_index_renders_id_column() -> None:
    df = pd.DataFrame({'name': ['Alpha']}, index=['row1'])
    table = TableDecorator(TableOptions(show_index=True, show_total=False))
    table.add_df(df)

    out = _render(table)

    assert 'ID' in out
    assert 'row1' in out


def test_hidden_index_is_not_rendered() -> None:
    df = pd.DataFrame({'name': ['Alpha']}, index=['row1'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    out = _render(table)

    assert 'ID' not in out
    assert 'row1' not in out
    assert 'Alpha' in out


def test_camel_case_headers_are_upper_cased_words() -> None:
    df = pd.DataFrame({'meanBalance': ['x'], 'accountId': ['y'], 'wkn': ['z'], 'expectedReturn1': ['a'], 'capitalP10': ['b']})
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    out = _render(table)

    assert 'MEAN BALANCE' in out
    assert 'ACCOUNT ID' in out
    assert 'WKN' in out
    assert 'EXPECTED RETURN 1' in out
    assert 'CAPITAL P10' in out
    assert 'meanBalance' not in out
    assert 'accountId' not in out


def test_money_value_renders_with_currency_formatting() -> None:
    df = pd.DataFrame({'name': ['Alpha'], 'balance': [210.5], 'currency': ['EUR']}, index=['a'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    assert '210.50' in _render(table)


def test_text_with_brackets_renders_as_it_is() -> None:
    df = pd.DataFrame({'name': ['Fund [dist]', 'Fund [/]']}, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    out = _render(table)

    assert 'Fund [dist]' in out
    assert 'Fund [/]' in out


def test_messages_keep_their_markup_but_not_the_one_of_their_text() -> None:
    messages = RichOutputStrategy().render_violations(['[dist] has passed [/]'], True, {})
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(pd.DataFrame({'name': ['Alpha'], 'messages': [messages]}, index=['a']))

    out = _render(table)

    assert ' ERR ' in out
    assert '[dist] has passed [/]' in out
    assert 'tag.error' not in out


def test_nan_money_value_renders_blank() -> None:
    df = pd.DataFrame({'name': ['Full', 'Void'], 'balance': [210.5, float('nan')], 'currency': ['EUR', 'EUR']}, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    out = _render(table)

    assert re.search(r'\d', _line_with(out, 'Full'))
    assert not re.search(r'\d', _line_with(out, 'Void'))


def test_missing_date_renders_blank() -> None:
    df = pd.DataFrame({'name': ['Dated', 'Undated'], 'date': pd.to_datetime(['2024-01-01', None])}, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    assert 'NaT' not in _line_with(_render(table), 'Undated')


def test_shares_column_renders_with_share_precision() -> None:
    df = pd.DataFrame({'name': ['Alpha'], 'shares': [70.0]}, index=['a'])
    table = TableDecorator(TableOptions(show_index=False, units={'shares': Unit.SHARES}, show_total=False))
    table.add_df(df)

    assert '70.0000' in _render(table)


def test_every_column_is_shown_in_its_unit() -> None:
    df = pd.DataFrame({'name': ['Alpha', 'Beta'], 'price': [0.25, -0.5], 'share': [0.25, -0.5], 'rate': [0.25, -0.5], 'count': [3.0, None], 'currency': ['EUR', 'EUR']})
    table = TableDecorator(TableOptions(show_index=False, show_total=False, units={'share': Unit.FRACTION, 'rate': Unit.PERCENT, 'count': Unit.COUNT}))
    table.add_df(df)

    out = _render(table)

    assert re.sub(r'\x1b\[[0-9;]*m', '', _line_with(out, 'Alpha')).split() == ['Alpha', '€', '0.25', '25.00%', '0.25%', '3']
    assert '\x1b[31m-50.00%' in out and '\x1b[31m-0.50%' in out  # red


def test_all_zero_column_is_dropped() -> None:
    df = pd.DataFrame({'name': ['Alpha', 'Beta'], 'zeroBalance': [0.0, 0.0]}, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    out = _render(table)

    assert 'Alpha' in out
    assert 'NAME' in out
    assert 'ZERO BALANCE' not in out


def test_dataframe_with_only_empty_values_renders_nothing() -> None:
    df = pd.DataFrame({'zeroBalance': [0.0]}, index=['a'])
    table = TableDecorator(TableOptions())
    table.add_df(df)

    assert _render(table).strip() == ''


def test_all_empty_kept_currency_column_still_renders_total() -> None:
    df = pd.DataFrame({'name': ['Index A', 'Index B'], 'currency': [None, None], 'shares': [1.0, 2.0]}, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, units={'shares': Unit.SHARES}, keep_columns=tuple(df.columns)))
    table.add_df(df)

    assert 'TOTAL' in _line_with(_render(table), '3.0000')


def test_negative_money_value_is_highlighted() -> None:
    df = pd.DataFrame({'name': ['Debit', 'Credit', 'Residue'], 'balance': [-5.0, 5.0, -1e-12], 'currency': ['EUR'] * 3}, index=['a', 'b', 'c'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    out = _render(table)

    assert ESCAPE in _line_with(out, 'Debit')
    assert ESCAPE not in _line_with(out, 'Credit')
    assert ESCAPE not in _line_with(out, 'Residue')  # float residue of a zero balance


def test_caption_moves_into_the_title_bar_when_it_fits() -> None:
    df = pd.DataFrame({'name': ['A sufficiently long security name']}, index=['a'])
    table = TableDecorator(TableOptions(title='Sum', caption='1 entry', show_index=False, show_total=False))
    table.add_df(df)

    title_line = _line_with(_render(table), 'Sum')

    assert '1 entry' in title_line


def test_caption_stays_below_a_table_too_narrow_for_it() -> None:
    df = pd.DataFrame({'name': ['Alpha']}, index=['a'])
    table = TableDecorator(TableOptions(title='Sum', caption='a caption wider than the table', show_index=False, show_total=False))
    table.add_df(df)

    out = re.sub(r'\x1b\[[0-9;]*m', '', _render(table))

    assert out.find('Alpha') < out.find('a caption wider than the table')
    assert len(_line_with(out, 'Sum')) == len(_line_with(out, 'Alpha'))  # the bar still spans the table


def test_title_wider_than_the_columns_stays_on_one_line() -> None:
    df = pd.DataFrame({'name': ['Alpha']}, index=['a'])
    table = TableDecorator(TableOptions(title='Simulated Interest on Accounts', show_index=False, show_total=False))
    table.add_df(df)

    assert 'Simulated Interest on Accounts' in _render(table)


def test_total_label_skips_a_leading_numeric_column() -> None:
    df = pd.DataFrame({'latestPrice': [5.0], 'balance': [1.0], 'name': ['Alpha'], 'currency': ['EUR']}, index=['a'])
    table = TableDecorator(TableOptions(show_index=False, units={'latestPrice': Unit.PRICE}, show_total=True))
    table.add_df(df)

    total_line = _line_with(_render(table), 'TOTAL')

    assert total_line.index('1.00') < total_line.index('TOTAL')
    assert total_line.count('TOTAL') == 1  # the blank price total gets no label of its own


def test_total_is_separated_by_a_rule() -> None:
    df = pd.DataFrame({'name': ['Alpha'], 'balance': [1.0], 'currency': ['EUR']}, index=['a'])
    table = TableDecorator(TableOptions(show_index=False, show_total=True))
    table.add_df(df)

    lines = _render(table).splitlines()

    assert '─' in lines[next(i for i, line in enumerate(lines) if 'TOTAL' in line) - 1]


def test_prices_are_marked_with_their_freshness() -> None:
    df = pd.DataFrame({'name': ['Fresh', 'Stale', 'Unpriced'], 'latestPrice': [10.0, 20.0, None], 'shares': [1.0, 2.0, 3.0]}, index=['a', 'b', 'c'])
    freshness = pd.Series([PriceFreshness.CURRENT, PriceFreshness.OUTDATED, PriceFreshness.OUTDATED], index=['a', 'b', 'c'])
    formatter = price_freshness_formatter({'latestPrice': freshness})
    table = TableDecorator(TableOptions(show_index=False, show_total=False, value_formatter=formatter))
    table.add_df(df)

    out = _render(table)

    assert '\x1b[32m●' in _line_with(out, 'Fresh')  # green
    assert '\x1b[31m●' in _line_with(out, 'Stale')  # red
    assert '●' not in _line_with(out, 'Unpriced')
    assert out.count('●') == 2  # not the shares
    assert re.search(r'10\.00\S* \S*●', _line_with(out, 'Fresh'))  # after the price, so the prices stay aligned


def test_a_series_of_values_renders_as_sparkline_colored_by_its_direction() -> None:
    df = pd.DataFrame({'name': ['Rising', 'Falling', 'Flat'], 'priceTrend': [(1.0, 2.0, 3.0), (3.0, 1.0, 2.0), (5.0, 5.0)]}, index=['a', 'b', 'c'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    out = _render(table)

    assert '\x1b[32m▁▅█' in _line_with(out, 'Rising')  # green
    assert '\x1b[31m█▁▅' in _line_with(out, 'Falling')  # red
    assert '▄▄' in _line_with(out, 'Flat')  # at half height


def test_bar_columns_draw_a_bar_scaled_to_the_largest_value_after_it() -> None:
    df = pd.DataFrame({'name': ['Large', 'Half', 'Small'], 'share': [0.5, 0.25, 0.0125]}, index=['a', 'b', 'c'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False, bars=('share',)))
    table.add_df(df)

    out = _render(table)

    assert '█' * 10 in _line_with(out, 'Large')
    assert '█' * 5 + '⠀' * 5 in _line_with(out, 'Half')
    assert '▎' in _line_with(out, 'Small')  # an eighth of a cell at least
    plain = re.sub(r'\x1b\[[0-9;]*m', '', out)
    assert len({len(_line_with(plain, name).rstrip()) for name in ('Large', 'Half', 'Small')}) == 1  # padded, so the values stay aligned


def test_columns_without_bars_stay_plain() -> None:
    df = pd.DataFrame({'name': ['One'], 'share': [0.5]}, index=['a'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False))
    table.add_df(df)

    assert '█' not in _render(table)


def test_bars_are_left_out_of_a_table_too_narrow_for_them() -> None:
    df = pd.DataFrame({'name': ['Large'], 'share': [0.5]}, index=['a'])
    table = TableDecorator(TableOptions(show_index=False, show_total=False, bars=('share',)))
    table.add_df(df)

    console = Console(force_terminal=True, width=14, theme=THEME)
    with console.capture() as capture:
        console.print(table)

    assert '0.50' in capture.get()
    assert '█' not in capture.get()


_TREE_DF = pd.DataFrame({
    'name': ['World', 'America', 'USA', 'Canada', 'Europe', 'Germany'],
    'depth': [0, 1, 2, 2, 1, 2],
    'value': [100.0, 70.0, 60.0, 10.0, 30.0, 30.0],
})


def test_tree_labels_draw_the_branches_to_each_row() -> None:
    assert list(tree_labels(_TREE_DF, Tree('name', 'depth'))) == [
        'World',
        '├─ America',
        '│  ├─ USA',
        '│  └─ Canada',
        '└─ Europe',
        '   └─ Germany',
    ]


def test_tree_labels_are_cut_instead_of_wrapped_apart_from_their_branches() -> None:
    df = pd.DataFrame({'name': ['World', 'North America and the Caribbean'], 'depth': [0, 1], 'value': [100.0, 70.0]})
    tree = Tree('name', 'depth')
    console = Console(force_terminal=True, width=30, theme=THEME)

    with console.capture() as capture:
        console.print(TableDecorator(TableOptions(show_index=False, show_total=False, tree=tree)).add_df(df.assign(name=tree_labels(df, tree)).drop(columns='depth')))

    lines = capture.get().splitlines()
    assert len(lines) == 4  # header, rule and one line per row
    assert '└─ North America' in lines[-1] and '…' in lines[-1] and '70.00' in lines[-1]


_DEEP_TREE_DF = pd.DataFrame({'name': ['Industries', 'Financials', 'Banks', 'Diversified Banks', 'Regional Banks', 'Thrifts and Mortgages'],
                              'depth': [0, 1, 2, 3, 4, 4], 'value': [100.0, 90.0, 80.0, 70.0, 40.0, 30.0]})


def _render_tree(df: pd.DataFrame, width: int, bars: tuple[str, ...] = ()) -> str:
    tree = Tree('name', 'depth')
    console = Console(force_terminal=True, width=width, theme=THEME)
    with console.capture() as capture:
        console.print(TableDecorator(TableOptions(show_index=False, show_total=False, tree=tree, bars=bars)).add_df(df.assign(name=tree_labels(df, tree)).drop(columns='depth')))
    return capture.get()


def test_deeply_nested_tree_labels_keep_a_part_of_their_name() -> None:
    output = _render_tree(_DEEP_TREE_DF, 30)

    assert '├─ Regiona' in output
    assert '└─ Thrifts' in output and '…' in output
    assert len(output.splitlines()) == 8


def test_tree_labels_are_wrapped_if_too_little_of_them_would_be_left() -> None:
    output = _render_tree(_DEEP_TREE_DF, 24)

    assert 'Mortgages' in output  # on a line of its own
    assert all(f'{value:.2f}' in output for value in _DEEP_TREE_DF['value'])  # instead of cutting the values


def test_bars_are_left_out_before_tree_labels_are_cut() -> None:
    assert '█' in _render_tree(_DEEP_TREE_DF, 60, bars=('value',))

    output = _render_tree(_DEEP_TREE_DF, 44, bars=('value',))

    assert '█' not in output
    assert 'Thrifts and Mortgages' in output


def test_sorting_a_tree_sorts_the_subcategories_among_themselves() -> None:
    ascending = sort_tree(_TREE_DF, Tree('name', 'depth'), 'value', ascending=True)

    assert list(ascending['name']) == ['World', 'Europe', 'Germany', 'America', 'Canada', 'USA']


def test_rows_without_a_value_are_sorted_last_in_both_directions() -> None:
    df = _TREE_DF.assign(value=[100.0, None, 60.0, 10.0, 30.0, 30.0])

    for ascending in (True, False):
        assert list(sort_tree(df, Tree('name', 'depth'), 'value', ascending)['name'])[1:3] == ['Europe', 'Germany']


def test_share_attributes_are_shown_as_shares_and_quote_attributes_stay_out_of_the_total() -> None:
    converter = 'name.abuchen.portfolio.model.AttributeType$'
    attributes = {'s': Attribute(uuid='s', name='Target Shares', converter=converter + 'ShareConverter'),
                  'q': Attribute(uuid='q', name='Price Limit', converter=converter + 'QuoteConverter')}
    df = pd.DataFrame({'name': ['ETF A', 'ETF B'], 'Target Shares': [1.5, 2.25], 'Price Limit': [12.5, 20.0]}, index=['a', 'b'])
    table = TableDecorator(TableOptions(show_index=False, show_total=True, units=attribute_units(attributes)))
    table.add_df(df)

    out = _render(table)

    assert '1.5000' in _line_with(out, 'ETF A')
    assert '3.7500' in _line_with(out, 'TOTAL')
    assert '32.50' not in out


def test_date_attributes_are_shown_without_time() -> None:
    df = pd.DataFrame({'name': ['Tagesgeld', 'Depot'], 'Gültig Bis': [pd.Timestamp('2025-12-31'), pd.NaT]}, index=['a', 'b'])
    units = attribute_units({'u': Attribute(uuid='u', name='Gültig Bis', converter='name.abuchen.portfolio.model.AttributeType$DateConverter')})
    table = TableDecorator(TableOptions(show_index=False, show_total=False, units=units))
    table.add_df(df)

    out = _render(table)

    assert '2025-12-31' in _line_with(out, 'Tagesgeld')
    assert '00:00' not in out


def test_title_with_brackets_is_shown_as_it_is() -> None:
    table = TableDecorator(TableOptions(title='Prices: ETF [acc]', show_index=False, show_total=False))
    table.add_df(pd.DataFrame({'name': ['Alpha']}))

    assert 'ETF [acc]' in _render(table)
