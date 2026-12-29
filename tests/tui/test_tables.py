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

import asyncio
from unittest.mock import patch

import pytest

from rich.text import Text
from textual.widgets import Input, Select

from pp_terminal.tui import PortfolioTerminalApp
from pp_terminal.tui.widgets import ResultChart
from pp_terminal.utils.helper import format_money, get_last_year

from tests.data.test_news_feed import RSS
from tests.tui.helpers import _tui, _output, _output_text, _table, _line, _panel, _settle, _enter, _choose_row, _press, _run


def test_prices_are_marked_with_their_freshness(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, 'SEC --in-stock --fields Name,LatestPrice')

    assert f'Amazon.com Inc. {format_money(228.40, "USD")} ●' in output
    assert 'LATEST PRICE DATE' not in output


def test_header_click_sorts_a_table_and_a_second_click_reverses(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[list[str]]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            accounts = _table(tui)
            orders = []
            for _ in range(2):
                await pilot.click(accounts, offset=(3, 1))
                orders.append([str(accounts.get_row_at(i)[0]).strip() for i in range(accounts.row_count - 1)])  # without the total row
            return orders

    ascending, descending = asyncio.run(drive())

    assert ascending == sorted(ascending)
    assert descending == ascending[::-1]


def test_enter_on_a_deposit_account_shows_its_cash_flows(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'Tagesgeld')
            return _output_text(tui)

    assert 'CASH FLOWS' in asyncio.run(drive())


def test_enter_on_a_security_simulates_its_sale_with_the_security_preset(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, object, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC')
            await _choose_row(tui, pilot, 'Mercedes')
            return _output_text(tui), tui.query('_Panel.-active Parameters Select').first(Select).value, _line(tui)

    output, security_id, line = asyncio.run(drive())

    assert 'Sells every share you hold of Mercedes Benz Group AG' in output
    assert line == f'simulate share-sell {security_id}'


@pytest.mark.parametrize(('line', 'year'), [('VAP --year 2024', '2024'), ('VAP', get_last_year())])
def test_enter_on_a_vorabpauschale_simulates_the_sale_at_the_end_of_its_year(tui: PortfolioTerminalApp, line: str, year: str) -> None:
    async def drive() -> tuple[object, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, line)
            await _choose_row(tui, pilot, 'iShares Core MSCI Europe')
            return tui.query('_Panel.-active Parameters Select').first(Select).value, _line(tui)

    security_id, shown_line = asyncio.run(drive())

    assert shown_line == f'simulate share-sell {security_id} --date {year}-12-31'


def test_sale_opens_as_plan_and_enter_on_a_security_shows_its_lots(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str, list[object], str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SELL')
            plan = _output_text(tui)
            await _choose_row(tui, pilot, 'Mercedes')
            return plan, _output_text(tui), [select.value for select in tui.query('_Panel.-active Parameters Select').results(Select)], _line(tui)

    plan, lots, (security_id, account_id, *_), line = asyncio.run(drive())

    assert 'SHARE SALE PLAN' in plan
    assert 'SHARE SALE SIMULATION' in lots
    assert line == f'simulate share-sell {security_id} --account-id {account_id} --lots'


def test_enter_on_a_sale_plan_asked_for_explicitly_keeps_its_other_options(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[list[object], str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SELL --summary --tax-rate 25')
            await _choose_row(tui, pilot, 'Mercedes')
            return [select.value for select in tui.query('_Panel.-active Parameters Select').results(Select)], _line(tui)

    (security_id, account_id, *_), line = asyncio.run(drive())

    assert line == f'simulate share-sell {security_id} --tax-rate 25 --account-id {account_id} --lots'


def test_enter_on_a_sale_plan_of_a_number_of_shares_shows_their_lots_in_all_accounts(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[object, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC')
            await _choose_row(tui, pilot, 'Mercedes')
            security_id = tui.query('_Panel.-active Parameters Select').first(Select).value
            tui.query_one('#command', Input).focus()
            await pilot.pause()
            await _enter(tui, pilot, f'SELL {security_id} --shares 1')
            await _choose_row(tui, pilot, 'Mercedes')
            return security_id, _line(tui)

    security_id, line = asyncio.run(drive())

    assert line == f'simulate share-sell {security_id} --shares 1 --lots'


def test_enter_on_a_targeted_sale_plan_shows_the_lots_of_the_whole_plan(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SELL --target-gross 1000')
            await _choose_row(tui, pilot, 'Mercedes')
            return _output_text(tui), _line(tui)

    lots, line = asyncio.run(drive())

    assert 'SHARE SALE SIMULATION' in lots
    assert line == 'simulate share-sell --target-gross 1000 --lots'


def test_enter_on_a_security_simulates_its_sale_when_its_id_is_left_out_of_the_fields(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC --fields Name,Shares')
            await _choose_row(tui, pilot, 'Mercedes')
            return _output_text(tui)

    assert 'Sells every share you hold of Mercedes Benz Group AG' in asyncio.run(drive())


def test_enter_on_a_total_row_does_nothing(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'VAP')
            await _choose_row(tui, pilot, 'TOTAL')
            return _output_text(tui)

    assert 'ESTIMATED TAXES ON VORABPAUSCHALE' in asyncio.run(drive())


def test_enter_on_a_withdrawal_plan_shows_the_outlook_of_its_return(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'PMT --return=3 --return=5 --allowance=200 --end-date 2060-01-01 --tax-rate 25')
            await _choose_row(tui, pilot, '5.00')
            return _line(tui), _output_text(tui)

    line, output = asyncio.run(drive())

    assert line == 'simulate pmt-outlook --end-date 2060-01-01 --tax-rate 25 --return 5'  # neither the other returns nor the allowance
    assert 'Missing: Expected Annual Real Return of the Market (%)' in output  # nothing configured for the market


def test_enter_on_an_outlook_row_shows_the_course_of_its_return(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'OUTL --return 3 --return 5 --expected-return 5 --volatility 15 --end-date 2060-01-01 --tax-rate 25 --paths 10')
            await _choose_row(tui, pilot, '5.00')
            return _line(tui), _output_text(tui)

    line, output = asyncio.run(drive())

    assert line == 'simulate pmt-outlook --expected-return 5 --volatility 15 --end-date 2060-01-01 --tax-rate 25 --paths 10 --return 5 --per-year'
    assert 'PER YEAR AT 5.00% ASSUMED RETURN' in output


def test_outlook_course_is_charted_above_its_table_with_the_amounts_formatted(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[list[str], str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'OUTL --return 5 --per-year --expected-return 5 --volatility 15 --end-date 2060-01-01 --tax-rate 25 --paths 10')
            charts = _output(tui).query(ResultChart)
            return [str(widget.border_title) for widget in _output(tui).query('ResultChart, ResultTable')], Text.from_ansi(str(charts.first().render())).plain

    titles, chart = asyncio.run(drive())

    assert titles == ['NET WITHDRAWAL', 'CAPITAL', 'AMORTIZATION WITHDRAWAL OUTLOOK PER YEAR AT 5.00% ASSUMED RETURN']
    assert '€' in chart and 'Net Median' in chart


def test_outlook_comparison_has_no_chart(tui: PortfolioTerminalApp) -> None:
    async def drive() -> int:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'OUTL --return 3 --return 5 --expected-return 5 --volatility 15 --end-date 2060-01-01 --tax-rate 25 --paths 10')
            return len(_output(tui).query(ResultChart))

    assert asyncio.run(drive()) == 0


def test_enter_on_a_row_below_a_left_out_one_takes_its_own_account() -> None:
    tui = _tui(xml_file='transaction_types.ids.xml')

    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'ACCT --inactive --fields AccountId,Balance')  # leaves out the depot without a balance
            await _choose_row(tui, pilot, 'sign-account-uuid-001')
            return _line(tui)

    assert asyncio.run(drive()) == 'view cash-flows --account sign-account-uuid-001'


def test_enter_on_a_row_drills_down_from_the_command_shown_not_the_one_queued(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            setattr(_panel(tui), 'line', 'view securities "unbalanced')  # queued while another panel runs, the accounts are still shown
            await _choose_row(tui, pilot, 'Tagesgeld')
            return _output_text(tui)

    assert 'CASH FLOWS' in asyncio.run(drive())


def test_choosing_a_news_article_opens_it_in_the_browser(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            with patch('pp_terminal.data.news_feed.fetch_feed', return_value=RSS):
                await _enter(tui, pilot, 'news --feed https://example.com/rss.xml')
            with patch.object(tui, 'open_url') as open_url:
                await _choose_row(tui, pilot, 'Older article')
                await _choose_row(tui, pilot, 'Undated article')  # without a link
            return [call.args[0] for call in open_url.call_args_list]

    assert asyncio.run(drive()) == ['https://example.com/older']


def test_back_returns_from_a_drill_down_to_the_command_left(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'PMT --return=3 --return=5 --end-date 2060-01-01 --tax-rate 25')
            plan = _line(tui)
            await _choose_row(tui, pilot, '5.00')
            await _press(tui, pilot, 'backspace')
            return plan, _line(tui), _output_text(tui)

    plan, line, output = asyncio.run(drive())

    assert line == plan
    assert 'AMORTIZATION WITHDRAWAL ON' in output


def test_back_skips_the_values_tried_out_in_the_parameters(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            first = _line(tui)
            await _enter(tui, pilot, 'VAP --tax-rate 25')
            tui.action_execute('simulate vap --tax-rate 30', from_parameters=True, by_user=True)
            await _settle(tui, pilot)
            _table(tui).focus()
            await _press(tui, pilot, 'backspace')
            return first, _line(tui)

    first, line = asyncio.run(drive())

    assert line == first


def test_backspace_while_typing_does_not_go_back(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'VAP --tax-rate 25')
            await _press(tui, pilot, 'x', 'backspace')  # the command line keeps the focus
            return _line(tui)

    assert asyncio.run(drive()) == 'simulate vap --tax-rate 25'


def test_a_price_trend_column_sorts_by_its_change(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC --by 2025-01-20 --fields Name,PriceTrend')
            table = _table(tui)
            header = next(index for index, column in enumerate(table.ordered_columns) if column.label.plain == 'PRICE TREND')
            await pilot.click(table, offset=(sum(column.get_render_width(table) for column in table.ordered_columns[:header]) + 2, 1))  # within its border
            return [str(table.get_row_at(i)[0]).strip() for i in range(table.row_count - 1)]

    names = asyncio.run(drive())

    assert names[0] == 'NVIDIA Corp.'  # its unadjusted split cuts the price the most, though its first price is not the lowest


def test_taxonomies_are_sorted_as_tree(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[str]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'TXO --by 2025-01-20')
            table = _table(tui)
            header = next(index for index, column in enumerate(table.ordered_columns) if column.label.plain == 'MARKET VALUE')
            await pilot.click(table, offset=(sum(column.get_render_width(table) for column in table.ordered_columns[:header]) + 2, 1))
            return [str(table.get_row_at(i)[0]).rstrip() for i in range(table.row_count)]

    rows = asyncio.run(drive())
    allocation = rows.index('Asset Allocation')

    assert rows[allocation + 1:allocation + 5] == [
        '├─ Risikofreier Portfolioteil',
        '└─ Risikobehafteter Portfolioteil (Weltportfolio)',
        '   ├─ Japan / Australien',  # the smallest of its subcategories
        '   ├─ Commodities/Rohstoffe',
    ]


def test_long_texts_are_shortened_on_small_screens(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[int, int, list[str]]:
        async with tui.run_test(size=(125, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'TXO --by 2025-01-20')
            table = _table(tui)
            width = sum(column.get_render_width(table) for column in table.ordered_columns)
            return width, table.scrollable_content_region.width, [str(table.get_row_at(i)[0]).rstrip() for i in range(table.row_count)]

    width, available, rows = asyncio.run(drive())

    assert width <= available  # the other columns are visible beside the categories
    assert any(row.endswith('Risikobehafteter Portfolioteil (Weltportfolio)') for row in rows)  # shortened only when drawn
