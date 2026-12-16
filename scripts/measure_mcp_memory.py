# SPDX-FileCopyrightText: 2026 pp-terminal contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measure one MCP server's resident memory on Linux using only a temporary example file."""
import argparse
import asyncio
import platform
import tempfile
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter
from typing import Any, cast
from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult

from pp_terminal.mcp_server import create_mcp_server
from pp_terminal.utils.config import empty_config


def _write_example(path: Path, extra: int) -> None:
    source = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'kommer.ids.xml'
    before, end, after = source.read_text(encoding='utf-8').partition('</securities>')
    with path.open('w', encoding='utf-8') as stream:
        stream.write(before)
        prices = ''.join(f'<price t="{date(2008, 1, 1) + timedelta(days=i)}" v="{100000000 + i}"/>'
                         for i in range(4096))
        for index in range(extra):
            stream.write(f'<security id="{100000 + index}"><uuid>{UUID(int=index+1)}</uuid>'
                         f'<name>Sample {index}</name><currencyCode>EUR</currencyCode>'
                         f'<prices>{prices}</prices><isRetired>false</isRetired><updatedAt>2025-01-21T00:00:00Z</updatedAt></security>')
        stream.write(end + after)


def _sample(phase: str, started: float) -> None:
    status = Path('/proc/self/status').read_text(encoding='ascii').splitlines()
    fields = {line.split(':')[0]: int(line.split()[1]) / 1024 for line in status
              if line.startswith(('VmRSS:', 'VmHWM:', 'VmSwap:'))}
    print(f"{phase:18} {fields['VmRSS']:8.1f} {fields['VmHWM']:8.1f} {fields.get('VmSwap', 0):8.1f} "
          f"{perf_counter() - started:8.2f}", flush=True)


async def _call(server: MCPServer, name: str, **kwargs: Any) -> Any:
    response = cast(CallToolResult, await server.call_tool(name, kwargs))
    if response.is_error or response.structured_content is None:
        raise RuntimeError(f'{name} failed')
    data = response.structured_content
    return data.get('result', data)


async def _query(server: MCPServer) -> tuple[int, int]:
    trades = await _call(server, 'query_securities_transactions')
    ids = list(trades)
    count = 0
    for start in range(0, len(ids), 8):
        batch = await _call(server, 'query_securities_prices', securities=ids[start:start + 8], limit=None)
        count += sum(map(len, batch.values()))
        del batch
    return count, sum(map(len, trades.values()))


def _measure(path: Path, runner: asyncio.Runner) -> None:
    print('Phase               RSS MiB Peak MiB Swap MiB  Seconds')
    started = perf_counter()
    _sample('before load', started)
    server = create_mcp_server(path, empty_config())
    _sample('after load', started)
    started = perf_counter()
    counts = runner.run(_query(server))
    _sample('after queries', started)
    # Force a different checksum without changing the contents of the portfolio.
    with path.open('a', encoding='utf-8') as stream:
        stream.write('\n')
    started = perf_counter()
    runner.run(_call(server, 'query_benchmarks'))
    _sample('after reload', started)
    started = perf_counter()
    if runner.run(_query(server)) != counts:
        raise RuntimeError('Row counts changed after reload')
    _sample('after re-query', started)
    print(f'Per pass: {counts[0]} prices, {counts[1]} securities transactions')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extra-securities', type=int, default=24, help='Add 4096 synthetic prices per security')
    args = parser.parse_args()
    if args.extra_securities < 0:
        parser.error('--extra-securities must be non-negative')
    if not Path('/proc/self/status').is_file():
        parser.error('This benchmark requires Linux procfs')
    print(platform.python_version(), platform.libc_ver())
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'example.xml'
        _write_example(path, args.extra_securities)
        with asyncio.Runner() as runner:
            _measure(path, runner)


if __name__ == '__main__':
    main()
