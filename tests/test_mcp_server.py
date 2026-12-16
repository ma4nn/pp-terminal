"""
    Copyright (C) 2025-26 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de>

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
from unittest.mock import patch

import pytest
from _pytest.fixtures import TopRequest
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp_types import CallToolResult

from pp_terminal.mcp_server import _release_load_memory, create_mcp_server
from pp_terminal.utils.config import empty_config


@pytest.fixture(name='mcp')
def provide_mcp_server(request: TopRequest) -> MCPServer:
    xml_file = Path(request.path.parent / 'fixtures' / 'kommer.ids.xml')
    return create_mcp_server(xml_file, empty_config())


def _call(mcp: MCPServer, tool: str, arguments: dict[str, Any] | None = None) -> Any:
    """Invokes a tool the way a client does and returns its structured result."""
    result = cast(CallToolResult, asyncio.run(mcp.call_tool(tool, arguments or {})))
    data = result.structured_content
    return data['result'] if 'result' in data else data


def test_memory_cleanup_only_after_successful_loads(tmp_path: Path) -> None:
    xml = tmp_path / 'portfolio.xml'
    source = (Path(__file__).parent / 'fixtures' / 'empty.ids.xml').read_text(encoding='utf-8')
    xml.write_text(source, encoding='utf-8')
    with patch('pp_terminal.mcp_server._release_load_memory') as release:
        server = create_mcp_server(xml, empty_config())
        release.assert_called_once_with()
        _call(server, 'query_securities_transactions')
        _call(server, 'query_benchmarks')
        release.assert_called_once_with()

        xml.write_text('<client>', encoding='utf-8')
        request = server.read_resource('portfolio://accounts')
        with pytest.raises(ResourceError, match='unable to import'):
            asyncio.run(request)
        release.assert_called_once_with()

        xml.write_text(source + '\n', encoding='utf-8')
        _call(server, 'query_benchmarks')
        _call(server, 'query_benchmarks')
        assert release.call_count == 2


def test_memory_cleanup_trims_on_linux() -> None:
    with (patch('pp_terminal.mcp_server.sys') as system, patch('ctypes.CDLL') as library,
          patch('gc.collect') as collect):
        system.platform = 'linux'
        _release_load_memory()
        collect.assert_called_once_with()
        library.assert_called_once_with(None)
        trim = library.return_value.malloc_trim
        trim.assert_called_once()
        assert trim.call_args.args[0].value == 0


@pytest.mark.parametrize('error', [OSError, AttributeError])
def test_memory_cleanup_tolerates_unavailable_allocator(error: type[Exception]) -> None:
    with patch('pp_terminal.mcp_server.sys') as system, patch('ctypes.CDLL', side_effect=error):
        system.platform = 'linux'
        _release_load_memory()


def test_memory_cleanup_skips_native_call_on_other_platforms() -> None:
    with patch('pp_terminal.mcp_server.sys') as system, patch('ctypes.CDLL') as library:
        system.platform = 'darwin'
        _release_load_memory()
        library.assert_not_called()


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


def test_accounts_resource_has_date_attributes_as_plain_dates() -> None:
    mcp = create_mcp_server(Path(__file__).parent / 'fixtures' / 'account_attribute.ids.xml', empty_config())
    contents = cast(Iterable[ReadResourceContents], asyncio.run(mcp.read_resource('portfolio://accounts')))

    accounts = json.loads(next(iter(contents)).content)

    assert {account['name']: account.get('Gültig Bis') for account in accounts}['Girokonto'] == '2025-12-31'


_MINIMAL_TOOL_ARGUMENTS: dict[str, dict[str, Any]] = {
    'query_securities': {},
    'query_accounts': {},
    'query_holdings': {},
    'query_benchmarks': {},
    'query_security_prices': {'security': 'IE00B1YZSC51', 'limit': 1},
    'query_securities_prices': {'securities': ['IE00B1YZSC51'], 'limit': 1},
    'query_securities_transactions': {'securities': ['IE00B1YZSC51']},
    'query_account_transactions': {},
    'query_portfolio_ledger': {},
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
    if tool == 'query_portfolio_ledger':
        assert records['baseCurrency'] == 'EUR'
        assert all(isinstance(records[key], list) for key in ('transactions', 'accounts', 'securities'))
    elif isinstance(records, dict):
        assert all(isinstance(series, list) for series in records.values())
    else:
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


def test_query_security_prices_defaults_to_latest_250_entries_in_chronological_order(mcp: MCPServer) -> None:
    prices = _call(mcp, 'query_security_prices', {'security': 'IE00B1YZSC51'})

    assert len(prices) == 250
    assert prices[0]['date'] < prices[-1]['date']
    assert prices[-1] == {'date': '2025-01-20', 'price': 32.635, 'currency': 'EUR'}


def test_query_security_prices_returns_full_history_with_null_limit(mcp: MCPServer) -> None:
    prices = _call(mcp, 'query_security_prices', {'security': 'IE00B1YZSC51', 'limit': None})

    assert len(prices) == 1523
    assert prices[0] == {'date': '2018-12-28', 'price': 21.06, 'currency': 'EUR'}
    assert prices[-1] == {'date': '2025-01-20', 'price': 32.635, 'currency': 'EUR'}


def test_query_security_prices_filters_by_date_range_and_limit_with_currency(mcp: MCPServer) -> None:
    prices = _call(mcp, 'query_security_prices', {
        'security': 'DE0007100000',
        'from_date': '2025-01-15',
        'to_date': '2025-01-20',
        'limit': 2,
    })

    assert len(prices) == 2
    assert prices[-1] == {'date': '2025-01-20', 'price': 56.37, 'currency': 'EUR'}
    assert prices[0]['date'] < prices[1]['date']

    usd_prices = _call(mcp, 'query_security_prices', {'security': 'US0231351067', 'limit': 1})
    assert usd_prices == [{'date': '2025-01-21', 'price': 228.345, 'currency': 'USD'}]

    index_prices = _call(mcp, 'query_security_prices', {'security': 'f52d3250-9a9f-4fd5-b4e4-5bcf705e0a15', 'limit': 1})
    assert index_prices == [{'date': '2025-01-21', 'price': 21000.6895}]


def test_query_security_prices_handles_empty_prices_and_invalid_inputs(mcp: MCPServer) -> None:
    assert _call(mcp, 'query_security_prices', {'security': 'dfd4a396-34fe-484c-8130-4fecde91039d'}) == []

    with pytest.raises(ToolError, match="not found"):
        _call(mcp, 'query_security_prices', {'security': 'UNKNOWN'})
    with pytest.raises(ToolError, match="from_date must not be after to_date"):
        _call(mcp, 'query_security_prices', {'security': 'DE0007100000', 'from_date': '2025-02-01', 'to_date': '2025-01-01'})
    with pytest.raises(ToolError, match="limit must be at least 1"):
        _call(mcp, 'query_security_prices', {'security': 'DE0007100000', 'limit': 0})


def test_query_security_prices_is_offered_to_the_model(mcp: MCPServer) -> None:
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}

    assert 'query_security_prices' in tools
    assert set(tools['query_security_prices'].input_schema['properties']) == {'security', 'from_date', 'to_date', 'limit'}


def test_query_holdings_returns_per_account_holdings_and_watchlist(mcp: MCPServer) -> None:
    all_rows = _call(mcp, 'query_holdings', {'in_stock_only': False})
    in_stock = _call(mcp, 'query_holdings', {'in_stock_only': True})

    assert len(in_stock) > 0
    assert len(all_rows) > len(in_stock)
    assert all(row['shares'] > 0 and row.get('accountName') for row in in_stock)
    assert any(
        row.get('isin') == 'IE00B1YZSC51' and row.get('latestDate') == '2025-01-20'
        and row.get('costBasis', 0) > 0 and row.get('oldestPurchaseDate')
        for row in in_stock
    )


def test_query_holdings_is_offered_to_the_model(mcp: MCPServer) -> None:
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}

    assert 'query_holdings' in tools
    assert set(tools['query_holdings'].input_schema['properties']) == {'include_inactive', 'in_stock_only'}


def test_query_securities_prices_batches_multiple_securities(mcp: MCPServer) -> None:
    batch = _call(mcp, 'query_securities_prices', {
        'securities': ['IE00B1YZSC51', 'DE0007100000', 'dfd4a396-34fe-484c-8130-4fecde91039d'],
        'from_date': '2025-01-15',
        'to_date': '2025-01-20',
        'limit': 2,
    })

    assert set(batch) == {'IE00B1YZSC51', 'DE0007100000', 'dfd4a396-34fe-484c-8130-4fecde91039d'}
    assert batch['IE00B1YZSC51'] == [
        {'date': '2025-01-17', 'price': 32.595, 'currency': 'EUR'},
        {'date': '2025-01-20', 'price': 32.635, 'currency': 'EUR'},
    ]
    assert batch['DE0007100000'] == _call(mcp, 'query_security_prices', {
        'security': 'DE0007100000',
        'from_date': '2025-01-15',
        'to_date': '2025-01-20',
        'limit': 2,
    })
    assert batch['dfd4a396-34fe-484c-8130-4fecde91039d'] == []

    all_securities = _call(mcp, 'query_securities_prices', {'limit': 1})
    assert len(all_securities) >= 3
    assert all(len(prices) <= 1 for prices in all_securities.values())
    assert sum(1 for prices in all_securities.values() if len(prices) == 1) >= 2
    assert all_securities['dfd4a396-34fe-484c-8130-4fecde91039d'] == []
    assert _call(mcp, 'query_securities_prices', {'securities': []}) == {}


def test_query_securities_prices_is_offered_to_the_model(mcp: MCPServer) -> None:
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}

    assert 'query_securities_prices' in tools
    assert set(tools['query_securities_prices'].input_schema['properties']) == {'securities', 'from_date', 'to_date', 'limit'}


def test_query_securities_transactions_batches_buys_and_sells(mcp: MCPServer) -> None:
    tx_map = _call(mcp, 'query_securities_transactions', {'securities': ['IE00B1YZSC51']})

    assert 'IE00B1YZSC51' in tx_map
    assert len(tx_map['IE00B1YZSC51']) > 0
    first = tx_map['IE00B1YZSC51'][0]
    assert first['side'] in {'buy', 'sell'}
    assert first['date'] and first['shares'] > 0 and first['price'] > 0

    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    assert 'query_securities_transactions' in tools
    assert set(tools['query_securities_transactions'].input_schema['properties']) == {'securities'}


def test_query_benchmarks_returns_configured_securities_and_reusable_ids(mcp: MCPServer) -> None:
    records = _call(mcp, 'query_benchmarks')
    ids = [row['securityId'] for row in records]
    assert ids == ['66e58ab5-ad42-4588-b512-9d144b8aea4a', 'dfd4a396-34fe-484c-8130-4fecde91039d']
    assert all(row['resolved'] and row['name'] for row in records)
    assert 'currency' not in records[0]
    assert set(_call(mcp, 'query_securities_prices', {'securities': ids, 'limit': 1})) == set(ids)


def test_query_benchmarks_handles_edits_duplicates_and_stale_references(tmp_path: Path) -> None:
    xml = tmp_path / 'fixture.xml'
    source = (Path(__file__).parent / 'fixtures' / 'kommer.ids.xml').read_text(encoding='utf-8')
    marker = '[b]Security'
    xml.write_text(source.replace(marker, 'Security'), encoding='utf-8')
    server = create_mcp_server(xml, empty_config())
    assert _call(server, 'query_benchmarks') == []

    stale = '00000000-0000-0000-0000-000000000001'
    first = '66e58ab5-ad42-4588-b512-9d144b8aea4a'
    edited = source.replace(marker + 'dfd4a396-34fe-484c-8130-4fecde91039d', marker + first + ';#ffffff,' + marker + stale)
    xml.write_text(edited, encoding='utf-8')
    records = _call(server, 'query_benchmarks')
    assert [row['securityId'] for row in records] == [first, stale]
    assert records[1] == {'securityId': stale, 'resolved': False}


def test_query_account_transactions_reports_signed_bookings_without_portfolio_legs() -> None:
    server = create_mcp_server(Path(__file__).parent / 'fixtures' / 'transaction_types.ids.xml', empty_config())
    rows = _call(server, 'query_account_transactions')
    assert len(rows) == 9
    assert [row['date'] for row in rows] == sorted(row['date'] for row in rows)
    assert {row['type']: row['amount'] for row in rows} == {
        'DEPOSIT': 1234.56, 'REMOVAL': -1234.56, 'INTEREST': 1234.56, 'INTEREST_CHARGE': -1234.56,
        'FEES': -1234.56, 'FEES_REFUND': 1234.56, 'TAXES': -1234.56, 'TAX_REFUND': 1234.56, 'DIVIDENDS': 1234.56,
    }
    assert rows[-1] == {
        'transactionId': 'sign-txn-dividends-001', 'accountId': 'sign-account-uuid-001', 'date': '2024-01-09',
        'type': 'DIVIDENDS', 'amount': 1234.56, 'currency': 'EUR', 'securityId': 'sign-security-uuid-001',
    }


def test_query_account_transactions_uses_net_cash_and_inclusive_dates(mcp: MCPServer) -> None:
    rows = _call(mcp, 'query_account_transactions', {'from_date': '2019-01-07', 'to_date': '2019-01-07'})
    buy = next(row for row in rows if row['transactionId'] == '2e83b15a-c62d-4084-9a4a-664473db55ef')
    assert buy['amount'] == -2946.83
    assert buy['linkedTransactionId'] == '2c8cacef-faef-4192-a958-a075cb176c1f'
    assert all(row['date'].startswith('2019-01-07') for row in rows)
    assert _call(mcp, 'query_account_transactions', {'to_date': '2000-01-01'}) == []


def test_query_account_transactions_filters_accounts_and_reports_input_errors(mcp: MCPServer) -> None:
    rows = _call(mcp, 'query_account_transactions', {'account_id': 'Tagesgeld'})
    account_id = 'ea9414e0-1787-46c0-92b3-8e2370eb892e'
    assert rows and all(row['accountId'] == account_id for row in rows)
    assert rows == _call(mcp, 'query_account_transactions', {'account_id': account_id})
    with pytest.raises(ToolError, match='not found'):
        _call(mcp, 'query_account_transactions', {'account_id': 'Missing'})
    with pytest.raises(ToolError, match='from_date'):
        _call(mcp, 'query_account_transactions', {'from_date': '2026-01-02', 'to_date': '2026-01-01'})


def test_query_portfolio_ledger_links_the_booked_trade_to_cash(mcp: MCPServer) -> None:
    ledger = _call(mcp, 'query_portfolio_ledger')
    cash = {row['transactionId']: row for row in _call(mcp, 'query_account_transactions')}
    trades = ledger['transactions']
    assert ledger['baseCurrency'] == 'EUR'
    assert len({row['transactionId'] for row in trades}) == len(trades)
    assert [row['date'] for row in trades] == sorted(row['date'] for row in trades)
    buy = next(row for row in trades if row['transactionId'] == '2c8cacef-faef-4192-a958-a075cb176c1f')
    debit = cash[buy['linkedTransactionId']]
    assert debit['linkedTransactionId'] == buy['transactionId']
    assert buy['bookedAmount'] == -debit['amount'] == 2946.83
    assert buy['bookedCurrency'] == debit['currency'] == 'EUR'
    assert buy['fees'] == 9.95 and buy['shares'] == 24
    assert buy['securityId'] in {row['securityId'] for row in ledger['securities']}
    account = next(row for row in ledger['accounts'] if row['accountId'] == buy['accountId'])
    assert account['referenceAccount'] == debit['accountId']
    assert any(row['type'] == 'DELIVERY_INBOUND' and 'linkedTransactionId' not in row for row in trades)


def test_query_portfolio_ledger_empty_file() -> None:
    server = create_mcp_server(Path(__file__).parent / 'fixtures' / 'empty.ids.xml', empty_config())
    ledger = _call(server, 'query_portfolio_ledger')
    assert ledger['transactions'] == []
    assert ledger['accounts'] == []
    assert ledger['securities'] == []
