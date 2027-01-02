"""
    Copyright (C) 2025 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de> and contributors

    This file is part of pp-terminal.

    pp-terminal is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.
"""

import asyncio
import shutil
import json
from pathlib import Path
from collections.abc import Iterable
from typing import Any, cast

import pytest
from _pytest.fixtures import TopRequest
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp_types import CallToolResult

from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.mcp_server import create_mcp_server
from pp_terminal.utils.config import empty_config, load_config
from tests.conftest import KOMMER_FUND_TAX


@pytest.fixture(name='mcp', scope='module')
def provide_mcp_server() -> MCPServer:
    return create_mcp_server(Path(__file__).parent / 'fixtures' / 'kommer.ids.xml', load_config({'tax': KOMMER_FUND_TAX}))


def _call(mcp: MCPServer, tool: str, arguments: dict[str, Any] | None = None) -> Any:
    """Invokes a tool the way a client does and returns its structured result."""
    result = cast(CallToolResult, asyncio.run(mcp.call_tool(tool, arguments or {})))
    return result.structured_content['result']


def test_query_cash_flows_reports_every_currency(mcp: MCPServer) -> None:
    assert _call(mcp, 'query_cash_flows') == [
        {'currency': 'EUR', 'totalDeposits': 11500.0, 'totalWithdrawals': 0.0, 'netContributions': 11500.0, 'transactionCount': 3},
        {'currency': 'GBP', 'totalDeposits': 2000.0, 'totalWithdrawals': 0.0, 'netContributions': 2000.0, 'transactionCount': 1},
        {'currency': 'USD', 'totalDeposits': 3000.0, 'totalWithdrawals': 0.0, 'netContributions': 3000.0, 'transactionCount': 1},
    ]


def test_query_cash_flows_honours_the_date_argument(mcp: MCPServer) -> None:
    """The two 2019 deposits count, the later ones do not."""
    assert _call(mcp, 'query_cash_flows', {'date': '2020-01-01'}) == [
        {'currency': 'EUR', 'totalDeposits': 10500.0, 'totalWithdrawals': 0.0, 'netContributions': 10500.0, 'transactionCount': 2},
    ]


def test_query_cash_flows_restricts_to_an_account_given_by_name(mcp: MCPServer) -> None:
    assert _call(mcp, 'query_cash_flows', {'account_id': 'Tagesgeld'}) == [
        {'currency': 'EUR', 'totalDeposits': 500.0, 'totalWithdrawals': 0.0, 'netContributions': 500.0, 'transactionCount': 1},
    ]


def test_query_cash_flows_restricts_to_an_account_given_by_id(mcp: MCPServer) -> None:
    assert _call(mcp, 'query_cash_flows', {'account_id': 'ea9414e0-1787-46c0-92b3-8e2370eb892e'}) == [
        {'currency': 'EUR', 'totalDeposits': 500.0, 'totalWithdrawals': 0.0, 'netContributions': 500.0, 'transactionCount': 1},
    ]


def test_query_cash_flows_reports_an_unknown_account_instead_of_an_empty_result(mcp: MCPServer) -> None:
    with pytest.raises(ToolError, match="Deposit account 'Girokonto' not found"):
        _call(mcp, 'query_cash_flows', {'account_id': 'Girokonto'})


def test_query_cash_flows_is_offered_to_the_model(mcp: MCPServer) -> None:
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}

    assert 'query_cash_flows' in tools
    assert set(tools['query_cash_flows'].input_schema['properties']) == {'date', 'account_id', 'include_transfers'}


def test_query_cash_flows_reports_an_invalid_date(mcp: MCPServer) -> None:
    with pytest.raises(ToolError, match="Invalid isoformat string: 'yesterday'"):
        _call(mcp, 'query_cash_flows', {'date': 'yesterday'})


@pytest.mark.parametrize('tool', ['query_cash_flows', 'query_securities', 'query_accounts', 'query_fifo_lots'])
def test_date_with_a_time_zone_is_taken_as_written(mcp: MCPServer, tool: str) -> None:
    """The purchases of 2019-01-07 must not move to another day, wherever the server runs."""
    assert _call(mcp, tool, {'date': '2019-01-07T00:00:00+14:00'}) == _call(mcp, tool, {'date': '2019-01-07'})


def test_query_accounts_rejects_an_unknown_account_type(mcp: MCPServer) -> None:
    with pytest.raises(ToolError, match="account_type"):
        _call(mcp, 'query_accounts', {'account_type': 'deposit'})


def test_resource_reports_an_xml_file_that_became_unreadable(request: TopRequest, tmp_path: Path) -> None:
    xml_file = tmp_path / 'portfolio.xml'
    shutil.copy(request.path.parent / 'fixtures' / 'kommer.ids.xml', xml_file)
    mcp = create_mcp_server(xml_file, empty_config())
    xml_file.write_text('<client>', encoding='utf-8')

    with pytest.raises(ResourceError, match='unable to import'):
        asyncio.run(mcp.read_resource('portfolio://accounts'))


def test_changed_xml_file_is_loaded_again_the_way_it_was_loaded_first(request: TopRequest, tmp_path: Path) -> None:
    xml_file = tmp_path / 'portfolio.xml'
    fixture = request.path.parent / 'fixtures' / 'kommer.ids.xml'
    shutil.copy(fixture, xml_file)
    loads: list[Portfolio] = []

    def load() -> Portfolio:  # e.g. anonymizes into a copy that does not change on its own
        loads.append(PpPortfolioBuilder().construct(fixture))
        return loads[-1]

    mcp = create_mcp_server(xml_file, empty_config(), load)
    xml_file.write_text(xml_file.read_text(encoding='utf-8') + '\n', encoding='utf-8')
    asyncio.run(mcp.read_resource('portfolio://accounts'))

    assert len(loads) == 2


def test_query_fifo_lots_rejects_a_price_for_all_securities(mcp: MCPServer) -> None:
    with pytest.raises(ToolError, match="a price requires a security"):
        _call(mcp, 'query_fifo_lots', {'price': 100})


def test_accounts_resource_has_date_attributes_as_plain_dates() -> None:
    mcp = create_mcp_server(Path(__file__).parent / 'fixtures' / 'account_attribute.ids.xml', empty_config())
    contents = cast(Iterable[ReadResourceContents], asyncio.run(mcp.read_resource('portfolio://accounts')))

    accounts = json.loads(next(iter(contents)).content)

    assert {account['name']: account.get('Gültig Bis') for account in accounts}['Girokonto'] == '2025-12-31'


_MINIMAL_TOOL_ARGUMENTS: dict[str, dict[str, Any]] = {
    'query_securities': {},
    'query_accounts': {},
    'query_security_prices': {'security': 'IE00B1YZSC51'},
    'query_cash_flows': {},
    'query_fifo_lots': {'security': 'DE0007100000'},
    'simulate_vap': {'year': 2024},
    'simulate_sell_all': {},
    'simulate_sell_shares': {'security': 'DE0007100000', 'shares': 1},
    'simulate_sell_target_net': {'target_net': 1000},
    'simulate_sell_target_gross': {'target_gross': 1000},
}


def test_every_offered_tool_is_smoke_tested(mcp: MCPServer) -> None:
    assert {tool.name for tool in asyncio.run(mcp.list_tools())} == set(_MINIMAL_TOOL_ARGUMENTS)


@pytest.mark.parametrize('tool', _MINIMAL_TOOL_ARGUMENTS)
def test_tool_returns_records_to_the_client(mcp: MCPServer, tool: str) -> None:
    records = _call(mcp, tool, _MINIMAL_TOOL_ARGUMENTS[tool])

    assert records
    assert all(isinstance(record, dict) for record in records)


@pytest.mark.parametrize('uri', ['portfolio://accounts', 'portfolio://securities', 'portfolio://taxonomies'])
def test_resource_returns_json_records(mcp: MCPServer, uri: str) -> None:
    contents = list(cast(Iterable[ReadResourceContents], asyncio.run(mcp.read_resource(uri))))

    assert contents[0].mime_type == 'application/json'
    assert json.loads(contents[0].content)


@pytest.mark.parametrize('security', ['15b10f6f-15a9-4129-83cb-a99dc43d9fa7', 'DE0007100000', '710000'])
def test_security_is_found_by_id_isin_or_wkn(mcp: MCPServer, security: str) -> None:
    lots = _call(mcp, 'query_fifo_lots', {'security': security})

    assert {lot['securityId'] for lot in lots} == {'15b10f6f-15a9-4129-83cb-a99dc43d9fa7'}


def test_query_security_prices_returns_the_latest_ones_unless_a_start_is_given(mcp: MCPServer) -> None:
    prices = _call(mcp, 'query_security_prices', {'security': 'IE00B1YZSC51'})
    all_prices = _call(mcp, 'query_security_prices', {'security': 'IE00B1YZSC51', 'from_date': '0001-01-01', 'to_date': '9999-12-31'})

    assert len(prices) == 250
    assert prices[-1] == {'date': '2025-01-20', 'price': 32.635, 'currency': 'EUR'}
    assert all_prices[0] == {'date': '2018-12-28', 'price': 21.06, 'currency': 'EUR'}
    assert all_prices[-250:] == prices


def test_query_security_prices_includes_both_ends_of_the_date_range(mcp: MCPServer) -> None:
    prices = _call(mcp, 'query_security_prices', {'security': 'DE0007100000', 'from_date': '2025-01-14', 'to_date': '2025-01-16'})

    assert [price['date'] for price in prices] == ['2025-01-14', '2025-01-15', '2025-01-16']


def test_query_security_prices_leaves_out_a_missing_currency(mcp: MCPServer) -> None:
    dax = 'f52d3250-9a9f-4fd5-b4e4-5bcf705e0a15'
    assert _call(mcp, 'query_security_prices', {'security': dax, 'limit': 1}) == [{'date': '2025-01-21', 'price': 20999.61}]


@pytest.mark.parametrize('arguments, message', [
    ({'from_date': '2025-02-01', 'to_date': '2025-01-01'}, 'start date must not be after'),
    ({'limit': 0}, 'at least 1'),
])
def test_query_security_prices_rejects_invalid_arguments(mcp: MCPServer, arguments: dict[str, Any], message: str) -> None:
    with pytest.raises(ToolError, match=message):
        _call(mcp, 'query_security_prices', {'security': 'DE0007100000', **arguments})
