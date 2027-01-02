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

from datetime import datetime
import json
import re
import logging
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from openpyxl import load_workbook
from typer.testing import CliRunner
from _pytest.fixtures import TopRequest

from pp_terminal.exceptions import InputError
from pp_terminal.main import app


def test_vap_2024_csv_output(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    xml_file = fixtures_dir / 'kommer.ids.xml'
    golden_file = fixtures_dir / 'expected_vap_2024_kommer.csv'

    result = runner.invoke(app, [
        '--file', str(xml_file),
        '--config', str(fixtures_dir / 'kommer.toml'),
        '--output', 'csv',
        'simulate', 'vap',
        '--year', '2024',
        '--base-rate', '2.29',
        '--tax-rate', '26.375'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    expected_output = Path(golden_file).read_text(encoding='utf-8')
    assert result.stdout == expected_output


@pytest.mark.parametrize('security', ['99b9419f-8c70-422e-8e8e-05eadb4507ec', 'IE00B4WXJJ64', 'A0RL83'])
def test_share_sell_csv_output(request: TopRequest, security: str) -> None:
    """A security is given as its ID, ISIN or WKN."""
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    golden_file = fixtures_dir / 'expected_share_sell_kommer.csv'

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(fixtures_dir / 'kommer.toml'),
        '--output', 'csv',
        'simulate', 'share-sell',
        '--lots',
        security,
        '--account-id', 'dc6fac85-6c6e-47f1-a968-2b5b84d90997',
        '--tax-rate', '26.375'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    expected_output = Path(golden_file).read_text(encoding='utf-8')
    assert result.stdout == expected_output


def test_share_sell_with_an_empty_security_covers_all_securities(request: TopRequest) -> None:
    """Several securities of the sample have an empty ISIN, which an empty argument must not match."""
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = CliRunner().invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'), '--config', str(fixtures_dir / 'kommer.toml'), '--output', 'csv',
        'simulate', 'share-sell', '', '--tax-rate', '26.375'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert len(result.stdout.splitlines()) > 2


@pytest.mark.parametrize('extra, markers', [((), 1), (('--price', '100'), 0)])
def test_share_sell_marks_only_the_freshness_of_the_latest_price(request: TopRequest, extra: tuple[str, ...], markers: int) -> None:
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = CliRunner().invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(fixtures_dir / 'kommer.toml'),
        '--output', 'table',
        'simulate', 'share-sell',
        '99b9419f-8c70-422e-8e8e-05eadb4507ec',
        '--account-id', 'dc6fac85-6c6e-47f1-a968-2b5b84d90997',
        *extra,
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert result.output.count('●') == markers


def test_share_sell_summary_aggregates_per_security(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    def _run(*extra: str) -> list[dict[str, Any]]:
        result = runner.invoke(app, [
            '--file', str(fixtures_dir / 'kommer.ids.xml'),
            '--config', str(fixtures_dir / 'kommer.toml'),
            '--output', 'json',
            'simulate', 'share-sell',
            '--tax-rate', '26.375',
            *extra,
        ])
        assert result.exit_code == 0, f"Command failed with: {result.output}"
        rows: list[dict[str, Any]] = json.loads(result.stdout)
        return rows

    lots = _run('--lots')
    plan = _run()

    assert 'account' in lots[0] and 'account' in plan[0]  # depot surfaced in both views
    assert len(plan) == len({(row['isin'], row['account']) for row in lots})  # one plan row per (security, account)
    assert len(plan) <= len(lots)
    assert {'shares', 'salePrice', 'grossProceeds', 'capitalGain', 'totalTax', 'netProceeds'} <= plan[0].keys()
    # cost-basis / tax-mechanics columns are left to the per-lot detail view only
    assert not ({'date', 'purchasePrice', 'costBasis', 'fees', 'deemedIncome', 'taxableGain'} & plan[0].keys())
    assert sum(row['netProceeds'] for row in plan) == pytest.approx(sum(row['netProceeds'] for row in lots))
    assert sum(row['totalTax'] for row in plan) == pytest.approx(sum(row['totalTax'] for row in lots))


def test_share_sell_preserve_allocation(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(fixtures_dir / 'kommer.toml'),
        '--output', 'json',
        'simulate', 'share-sell',
        '--lots',
        '--target-net', '1000',
        '--preserve-allocation', 'Anlagekategorien',
        '--tax-rate', '26.375'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert rows, "expected at least one lot to be sold"
    assert sum(row['netProceeds'] for row in rows) == pytest.approx(1000.0, abs=1.0)
    assert all('isin' in row for row in rows)
    assert all(row.get('assetClass') for row in rows)  # taxonomy category surfaced on every row


def test_share_sell_preserve_allocation_reports_class_share(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(fixtures_dir / 'kommer.toml'),
        '--output', 'json',
        'simulate', 'share-sell',
        '--lots',
        '--target-net', '1000',
        '--preserve-allocation', 'Anlagekategorien',
        '--tax-rate', '26.375'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert rows and all('classShare' in row for row in rows)

    total_gross = sum(row['grossProceeds'] for row in rows)
    class_gross: dict[str, float] = {}
    for row in rows:
        class_gross[row['assetClass']] = class_gross.get(row['assetClass'], 0.0) + row['grossProceeds']

    for row in rows:  # every row carries its own class's share of total gross proceeds
        assert row['classShare'] == pytest.approx(class_gross[row['assetClass']] / total_gross)

    distinct_shares = {row['assetClass']: row['classShare'] for row in rows}
    assert sum(distinct_shares.values()) == pytest.approx(1.0)  # classes partition the whole sale


def test_share_sell_uses_configured_taxonomy_for_preserve_allocation(request: TopRequest, tmp_path: Path) -> None:
    """A target-net run picks up the configured taxonomy, so --preserve-allocation need not be repeated."""
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    config_file = tmp_path / 'config.toml'
    config_file.write_text('taxonomy = "Anlagekategorien"\n', encoding='utf-8')

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(config_file),
        '--output', 'json',
        'simulate', 'share-sell',
        '--lots',
        '--target-net', '1000',
        '--tax-rate', '26.375',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert rows and all(row.get('assetClass') for row in rows)  # allocation preserved via the configured taxonomy
    assert all('classShare' in row for row in rows)


def test_share_sell_configured_taxonomy_ignored_without_target_net(request: TopRequest, tmp_path: Path) -> None:
    """Without a target net the configured taxonomy must not force allocation preservation (plain listing still works)."""
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    config_file = tmp_path / 'config.toml'
    config_file.write_text('taxonomy = "Anlagekategorien"\n', encoding='utf-8')

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(config_file),
        '--output', 'json',
        'simulate', 'share-sell',
        '--lots',
        '--tax-rate', '26.375',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert rows and not any('assetClass' in row for row in rows)  # no preservation, no asset-class enrichment


def test_share_sell_reads_min_amount_from_config(request: TopRequest, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The per-order floor can be configured, matching the behavior of an explicit --min-amount."""
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    config_file = tmp_path / 'config.toml'
    config_file.write_text(
        'taxonomy = "Anlagekategorien"\n'
        '[commands.simulate.share-sell]\n'
        'min-amount = 500\n',
        encoding='utf-8'
    )

    with caplog.at_level(logging.WARNING, logger='pp_terminal.commands.simulate_share_sell'):
        result = runner.invoke(app, [
            '--file', str(fixtures_dir / 'kommer.ids.xml'),
            '--config', str(config_file),
            '--output', 'json',
            'simulate', 'share-sell',
            '--lots',
            '--target-net', '1000',
            '--tax-rate', '26.375',
        ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert sum(row['netProceeds'] for row in rows) == pytest.approx(1000.0, abs=1.0)  # target still met
    assert 'were left unsold' in caplog.text  # configured floor applied, small classes reported


def test_share_sell_configured_min_amount_ignored_without_preserve_allocation(request: TopRequest, tmp_path: Path) -> None:
    """A configured floor without any taxonomy in effect must not force preserve-allocation (no spurious error)."""
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    config_file = tmp_path / 'config.toml'
    config_file.write_text('[commands.simulate.share-sell]\nmin-amount = 500\n', encoding='utf-8')

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(config_file),
        '--output', 'json',
        'simulate', 'share-sell',
        '--lots',
        '--tax-rate', '26.375',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert json.loads(result.stdout)  # plain listing still works


def test_share_sell_preserve_allocation_summary_keeps_asset_class(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(fixtures_dir / 'kommer.toml'),
        '--output', 'json',
        'simulate', 'share-sell',
        '--target-net', '1000',
        '--preserve-allocation', 'Anlagekategorien',
        '--tax-rate', '26.375',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert rows and all(row.get('assetClass') for row in rows)  # asset class carried into the summary plan
    assert sum(row['netProceeds'] for row in rows) == pytest.approx(1000.0, abs=1.0)  # total still preserved


def test_share_sell_preserve_allocation_min_amount(request: TopRequest, caplog: pytest.LogCaptureFixture) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    with caplog.at_level(logging.WARNING, logger='pp_terminal.commands.simulate_share_sell'):
        result = runner.invoke(app, [
            '--file', str(fixtures_dir / 'kommer.ids.xml'),
            '--config', str(fixtures_dir / 'kommer.toml'),
            '--output', 'json',
            'simulate', 'share-sell',
            '--lots',
            '--target-net', '1000',
            '--preserve-allocation', 'Anlagekategorien',
            '--min-amount', '500',
            '--tax-rate', '26.375'
        ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert sum(row['netProceeds'] for row in rows) == pytest.approx(1000.0, abs=1.0)  # target still met
    assert 'were left unsold' in caplog.text  # classes too small for a valid order skipped and reported


def test_share_sell_target_net_is_hit(request: TopRequest) -> None:
    """The min-tax selection sells just enough to land on --target-net (the Sparerpauschbetrag is not applied here)."""
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    def _net(target: str) -> float:
        result = runner.invoke(app, [
            '--file', str(fixtures_dir / 'kommer.ids.xml'),
            '--config', str(fixtures_dir / 'kommer.toml'),
            '--output', 'json',
            'simulate', 'share-sell',
            '--lots',
            '--target-net', target,
            '--tax-rate', '27.375',
        ])
        assert result.exit_code == 0, f"Command failed with: {result.output}"
        return float(sum(r['netProceeds'] for r in json.loads(result.stdout)))

    assert _net('300') == pytest.approx(300.0, abs=1.0)
    assert _net('10000') == pytest.approx(10000.0, abs=1.0)


def test_share_sell_preserve_allocation_requires_target_net(request: TopRequest, caplog: pytest.LogCaptureFixture) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    with caplog.at_level(logging.CRITICAL):
        result = runner.invoke(app, [
            '--file', str(fixtures_dir / 'kommer.ids.xml'),
            '--config', str(fixtures_dir / 'kommer.toml'),
            'simulate', 'share-sell',
            '--lots',
            '--preserve-allocation', 'Anlagekategorien',
            '--tax-rate', '26.375'
        ])

    assert result.exit_code != 0
    assert isinstance(result.exception, SystemExit)  # aborted with a message, the traceback needs --verbose
    assert 'preserve-allocation requires a target net' in caplog.text


def test_pmt_json_output(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--output', 'json',
        'simulate', 'pmt',
        '--return', '5',
        '--end-date', '2056-01-01',
        '--tax-rate', '26.375',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert len(rows) == 1
    row = rows[0]
    assert {'assumedReturn', 'grossPerYear', 'grossRate', 'netPerYear', 'netPerMonth', 'netRate'} <= row.keys()
    assert 0 < row['netPerYear'] <= row['grossPerYear']
    assert row['netPerMonth'] == pytest.approx(row['netPerYear'] / 12)
    assert 0 < row['netRate'] <= row['grossRate']


@pytest.mark.parametrize('command', [
    ('pmt', '--end-date', '2060-01-01', '--return', '4'),
    ('pmt-outlook', '--end-date', '2060-01-01', '--return', '4', '--expected-return', '4', '--volatility', '17'),
    ('share-sell',),
])
def test_json_without_a_result_is_an_empty_list(request: TopRequest, command: tuple[str, ...]) -> None:
    result = CliRunner().invoke(app, [
        '--file', str(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'), '--output', 'json',
        'simulate', *command, '--date', '1990-01-01', '--tax-rate', '26.375'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert json.loads(result.stdout) == []


def test_pmt_outlook_json_output(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    arguments = [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--output', 'json',
        'simulate', 'pmt-outlook',
        '--return', '2',
        '--return', '5',
        '--expected-return', '4',
        '--volatility', '17',
        '--minimum-net', '500',
        '--end-date', '2056-01-01',
        '--tax-rate', '26.375',
        '--paths', '500',
    ]

    result = runner.invoke(app, arguments)

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert [row['assumedReturn'] for row in rows] == [2.0, 5.0]
    assert {'netFirstYear', 'netP10', 'netMedian', 'netP90', 'netFinalYearP10', 'shortfallRate'} <= rows[0].keys()
    assert rows[0]['netFirstYear'] < rows[1]['netFirstYear']
    assert 0 < rows[0]['netP10'] < rows[0]['netMedian'] < rows[0]['netP90']
    assert runner.invoke(app, arguments).output == result.output  # the default seed makes a run reproducible


def test_pmt_outlook_of_a_single_plan_shows_its_course_over_the_years(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    arguments = [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--output', 'json',
        'simulate', 'pmt-outlook',
        '--expected-return', '4',
        '--volatility', '17',
        '--date', '2026-01-01',
        '--end-date', '2036-01-01',
        '--tax-rate', '26.375',
        '--paths', '200',
    ]

    result = runner.invoke(app, arguments + ['--return', '4'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    rows = json.loads(result.stdout)
    assert [row['year'] for row in rows] == list(range(2026, 2036))
    assert rows[-1]['grossRate'] == pytest.approx(100.0)


def _pmt_outlook_arguments(request: TopRequest, *returns: str) -> list[str]:
    arguments = [
        '--file', str(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'),
        'simulate', 'pmt-outlook',
        '--date', '2026-01-01',
        '--end-date', '2036-01-01',
        '--tax-rate', '26.375',
        '--paths', '200',
    ]
    for assumed_return in returns:
        arguments += ['--return', assumed_return]
    return arguments


def test_pmt_outlook_compares_several_plans_without_their_course(request: TopRequest) -> None:
    result = CliRunner().invoke(app, _pmt_outlook_arguments(request, '2', '4') + ['--expected-return', '4', '--volatility', '17'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert 'Outlook on 2026-01-01' in result.output
    assert 'Outlook per Year' not in result.output
    assert 'Run again with a single --return' in result.output


def test_pmt_outlook_prompts_for_missing_assumptions(request: TopRequest) -> None:
    arguments = [argument for argument in _pmt_outlook_arguments(request) if argument not in ('--end-date', '2036-01-01')]

    result = CliRunner().invoke(app, arguments, input='4\n2036-01-01T18:00\n2036-01-01\n-120\n4.5\n17\n')

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert '2036-01-01T18:00 is not a date in the format YYYY-MM-DD' in result.output
    assert 'Outlook per Year at 4.00%' in result.output
    assert 'Outlook on' not in result.output


def test_pmt_outlook_labels_a_plan_without_return(request: TopRequest) -> None:
    result = CliRunner().invoke(app, _pmt_outlook_arguments(request, '0', '4') + ['--expected-return', '4', '--volatility', '17'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert re.search(r'^\s+0\.00%\s', result.output, re.MULTILINE)


def test_pmt_outlook_per_year_shows_plain_years_and_rates_including_a_zero_shortfall_rate(request: TopRequest) -> None:
    arguments = _pmt_outlook_arguments(request, '4') + ['--expected-return', '4', '--volatility', '17', '--minimum-net', '1']

    result = CliRunner().invoke(app, arguments)

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert re.search(r'^\s*2026\s+11\.85%\s.*\s0\.00%\s*$', result.output, re.MULTILINE)


def test_pmt_outlook_limits_the_number_of_paths(request: TopRequest) -> None:
    arguments = _pmt_outlook_arguments(request, '4') + ['--expected-return', '4', '--volatility', '17', '--paths', '100000000']

    assert CliRunner().invoke(app, arguments).exit_code == 2


def test_pmt_prompts_for_missing_return_and_end_date(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--output', 'json',
        'simulate', 'pmt',
        '--tax-rate', '26.375',
    ], input='300\n3\n2056\n2056-01-01\n')  # the out-of-range return and the malformed date are asked for again

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert '"assumedReturn":3.0' in result.output


def test_pmt_multiple_return_rates(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--output', 'json',
        'simulate', 'pmt',
        '--return', '2',
        '--return', '5',
        '--end-date', '2056-01-01',
        '--tax-rate', '26.375',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    rows = json.loads(result.stdout)
    assert [row['assumedReturn'] for row in rows] == [2.0, 5.0]
    assert rows[0]['grossPerYear'] < rows[1]['grossPerYear']  # higher assumed return allows a higher withdrawal


def test_pmt_reads_defaults_from_config(request: TopRequest, tmp_path: Path) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    config_file = tmp_path / 'config.toml'
    config_file.write_text('[commands.simulate.pmt]\nreturns = [3, 6]\nend-date = "2051-01-01"\n', encoding='utf-8')

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(config_file),
        '--output', 'json',
        'simulate', 'pmt',
        '--tax-rate', '26.375',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert [row['assumedReturn'] for row in json.loads(result.stdout)] == [3.0, 6.0]


def test_pmt_derives_return_from_allocation(request: TopRequest, tmp_path: Path) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    config_file = tmp_path / 'config.toml'
    config_file.write_text(
        'taxonomy = "Anlagekategorien"\n'
        '[commands.simulate.pmt]\n'
        'end-date = "2051-01-01"\n'
        'returns = [{ "Eigenkapital" = 5.0, "Fremdkapital" = 2.0, "Rohstoffe" = 3.0, "Barvermögen" = 0.0 }]\n',
        encoding='utf-8'
    )

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(config_file),
        '--output', 'json',
        'simulate', 'pmt',
        '--tax-rate', '26.375',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    rows = json.loads(result.stdout)
    assert len(rows) == 1
    assert 0 < rows[0]['assumedReturn'] < 5.0  # blended from the allocation, diluted by cash and lower-return classes


def test_pmt_mixes_fixed_returns_and_allocation_blend(request: TopRequest, tmp_path: Path) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    config_file = tmp_path / 'config.toml'
    config_file.write_text(
        'taxonomy = "Anlagekategorien"\n'
        '[commands.simulate.pmt]\n'
        'end-date = "2051-01-01"\n'
        'returns = [2, 6, { "Eigenkapital" = 5.0, "Fremdkapital" = 2.0, "Rohstoffe" = 3.0, "Barvermögen" = 0.0 }]\n',
        encoding='utf-8'
    )

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--config', str(config_file),
        '--output', 'json',
        'simulate', 'pmt',
        '--tax-rate', '26.375',
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    rows = json.loads(result.stdout)
    assert [row['assumedReturn'] for row in rows[:2]] == [2.0, 6.0]  # fixed scenarios kept in order
    assert 0 < rows[2]['assumedReturn'] < 5.0  # per-category entry blended into one scenario


def test_anonymize_warns_and_keeps_output_clean(request: TopRequest, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runner = CliRunner()
    xml_file = shutil.copy(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', tmp_path)  # the anonymized copy is written next to the file

    with caplog.at_level(logging.WARNING, logger='pp_terminal.main'):
        result = runner.invoke(app, [
            '--file', str(xml_file),
            '--anonymize',
            '--output', 'json',
            'view', 'accounts'
        ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert 'anonymized' in caplog.text  # emitted as a log warning (stderr), not as part of the result
    assert 'anonymized' not in result.stdout
    assert json.loads(result.stdout)  # the warning must not corrupt machine-readable output


@pytest.fixture(name='isolated_logging')
def fixture_isolated_logging() -> Iterator[None]:
    """Verbose runs reconfigure the root logger process-wide, which would leak into later tests."""
    root = logging.getLogger()
    level, handlers = root.level, root.handlers[:]
    yield
    root.setLevel(level)
    root.handlers[:] = handlers


@pytest.mark.usefixtures('isolated_logging')
def test_input_files_are_reported_in_verbose_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: TopRequest
) -> None:
    """Neither path was typed by the user here, so both must be traceable from the log."""
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    config_dir = tmp_path / 'pp-terminal'
    config_dir.mkdir()
    (config_dir / 'config.toml').write_text(f'file = "{xml_file}"\n', encoding='utf-8')
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))

    result = CliRunner().invoke(app, ['--debug', 'view', 'accounts'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    logged = ''.join(result.output.split())  # rich wraps long paths at terminal width
    assert str(config_dir / 'config.toml') in logged
    assert str(xml_file) in logged


@pytest.mark.usefixtures('isolated_logging')
def test_mistyped_field_aborts_without_a_traceback(request: TopRequest) -> None:
    runner = CliRunner()
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    args = ['--file', str(xml_file), 'view', 'securities', '--fields', 'name,nope']

    assert isinstance(runner.invoke(app, args).exception, SystemExit)
    assert isinstance(runner.invoke(app, ['--debug', *args]).exception, InputError)


@pytest.mark.parametrize("flag", ['--verbose', '--debug'])
@pytest.mark.usefixtures('isolated_logging')
def test_verbose_logging_flags_are_synonyms(request: TopRequest, flag: str) -> None:
    """Both let the underlying error surface instead of the bare abort a normal run produces."""
    runner = CliRunner()
    xml_file = request.path.parent.parent / 'fixtures' / 'invalid.xml'
    args = ['--file', str(xml_file), 'view', 'accounts']

    assert isinstance(runner.invoke(app, args).exception, SystemExit)
    assert isinstance(runner.invoke(app, [flag, *args]).exception, InputError)


@pytest.mark.parametrize("field", [
    '33333333-3333-3333-3333-333333333333',  # the attribute uuid, as the error message on a typo suggests
    'IBAN',                                  # its friendly name
    'iban',                                  # names match case-insensitively
])
def test_view_accounts_selects_an_account_attribute_by_uuid_or_name(request: TopRequest, field: str) -> None:
    runner = CliRunner()
    xml_file = request.path.parent.parent / 'fixtures' / 'account_attribute.ids.xml'

    result = runner.invoke(app, [
        '--file', str(xml_file), '--output', 'csv', 'view', 'accounts', '--fields', f'name,{field}'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert 'DE00 1234 5678' in result.output


def test_view_accounts_formats_a_percent_attribute_as_percentage(request: TopRequest) -> None:
    """A PercentConverter attribute is stored as a fraction, so the table has to render it as a percentage."""
    runner = CliRunner()
    xml_file = request.path.parent.parent / 'fixtures' / 'account_attribute.ids.xml'

    result = runner.invoke(app, ['--file', str(xml_file), 'view', 'accounts', '--fields', 'name,Zinssatz'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert '3.25%' in result.output
    assert result.output.count('3.25%') == 1, "the total row must not sum up percentages"


def test_requested_column_is_kept_even_when_it_has_no_values(request: TopRequest) -> None:
    """An attribute nobody filled in is still a column the user asked for, so it must not be pruned silently."""
    runner = CliRunner()
    xml_file = request.path.parent.parent / 'fixtures' / 'account_attribute.ids.xml'

    result = runner.invoke(app, ['--file', str(xml_file), 'view', 'accounts', '--fields', 'name,Fiktiv'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert 'FIKTIV' in result.output


def test_columns_from_the_config_file_are_kept_even_when_empty(request: TopRequest, tmp_path: Path) -> None:
    runner = CliRunner()
    xml_file = request.path.parent.parent / 'fixtures' / 'account_attribute.ids.xml'
    config_file = tmp_path / 'config.toml'
    config_file.write_text(f'file = "{xml_file}"\n\n[commands.view.accounts]\nfields = ["name", "Fiktiv"]\n', encoding='utf-8')

    result = runner.invoke(app, ['--config', str(config_file), 'view', 'accounts'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert 'FIKTIV' in result.output


def test_empty_columns_are_still_pruned_from_the_default_view(request: TopRequest) -> None:
    """Pruning keeps the default table readable; only an explicit request overrides it."""
    runner = CliRunner()
    xml_file = request.path.parent.parent / 'fixtures' / 'account_attribute.ids.xml'

    result = runner.invoke(app, ['--file', str(xml_file), 'view', 'accounts'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert 'FIKTIV' not in result.output


def test_view_accounts_currency_column_order_is_stable(request: TopRequest) -> None:
    """Currency columns are derived from the unstacked balance, so their order must not depend on set iteration."""
    runner = CliRunner()
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'

    result = runner.invoke(app, [
        '--file', str(xml_file),
        '--output', 'csv',
        'view', 'accounts'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert result.output.splitlines()[0] == 'accountId,name,type,EUR,GBP,USD,messages'


def test_view_securities_csv_output(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    xml_file = fixtures_dir / 'kommer.ids.xml'
    golden_file = fixtures_dir / 'expected_view_securities_kommer.csv'

    result = runner.invoke(app, [
        '--file', str(xml_file),
        '--output', 'csv',
        'view', 'securities'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    expected_output = Path(golden_file).read_text(encoding='utf-8')
    assert result.stdout == expected_output


def test_view_accounts_json_output(request: TopRequest) -> None:
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'
    xml_file = fixtures_dir / 'kommer.ids.xml'
    golden_file = fixtures_dir / 'expected_view_accounts_kommer.json'

    result = runner.invoke(app, [
        '--file', str(xml_file),
        '--output', 'json',
        'view', 'accounts'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"

    actual_rows = json.loads(result.stdout)
    expected_rows = json.loads(Path(golden_file).read_text(encoding='utf-8'))

    assert actual_rows == expected_rows


def test_simulate_interest_json_output_is_parseable(request: TopRequest) -> None:
    """A console without soft wrapping folds the payload at the terminal width, injecting newlines into the JSON."""
    runner = CliRunner()
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = runner.invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'),
        '--output', 'json',
        'simulate', 'interest',
        '--interest-rate', '2',
        '--year', '2024'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert json.loads(result.stdout) == [
        {'name': name, 'currency': currency, 'meanBalance': mean_balance, 'interestRate': '2.0%', 'simulatedInterest': interest, 'actualInterest': None}
        for name, currency, mean_balance, interest in (
            ('Fremdwährungskonto USD', 'USD', 324.0, 6.6552475269),
            ('Tagesgeld', 'EUR', 500.0, 10.2704437144),
            ('Wertpapierkonto', 'EUR', 578.1557103825, 11.8123306763),
            ('Fremdwährungskonto GBP', 'GBP', 2000.0, 41.0817748576),
        )
    ]


def test_missing_file_is_reported_as_a_usage_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))  # no config that could provide the file

    result = CliRunner().invoke(app, ['view', 'accounts'])

    assert result.exit_code == 2
    assert 'no Portfolio Performance file given' in ' '.join(result.output.split())


def test_accounts_without_the_id_field_have_no_id_column(request: TopRequest) -> None:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'

    result = CliRunner().invoke(app, ['--file', str(xml_file), '--output', 'csv', 'view', 'accounts', '--fields', 'name,balance'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert result.output.splitlines()[0].startswith('name,')


def test_excel_total_label_skips_a_leading_numeric_column(request: TopRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    monkeypatch.chdir(tmp_path)  # the excel file is written to the working directory

    result = CliRunner().invoke(app, ['--file', str(xml_file), '--output', 'excel', 'view', 'accounts', '--fields', 'balance,name'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    total_row = pd.read_excel(next(tmp_path.glob('*.xlsx'))).iloc[-1]
    assert total_row['Name'] == 'TOTAL'
    assert total_row['EUR'] > 0


def test_excel_keeps_the_account_ids(request: TopRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    monkeypatch.chdir(tmp_path)  # the excel file is written to the working directory

    result = CliRunner().invoke(app, ['--file', str(xml_file), '--output', 'excel', 'view', 'accounts'])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    account_ids = pd.read_excel(next(tmp_path.glob('*.xlsx')))['accountId']
    assert '57ede399-7ef8-4696-a874-1f425e25d1f5' in account_ids.to_list()
    assert account_ids.iloc[-1] == 'TOTAL'


def test_excel_total_leaves_out_the_footer_lines(request: TopRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    monkeypatch.chdir(tmp_path)  # the excel file is written to the working directory

    result = CliRunner().invoke(app, [
        '--file', str(xml_file), '--config', str(xml_file.parent / 'kommer_funds.toml'), '--output', 'excel',
        'simulate', 'vap', '--year', '2024', '--base-rate', '2.29', '--tax-rate', '26.375'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    sheet = pd.read_excel(next(tmp_path.glob('*.xlsx')))
    total, account_balance = sheet.iloc[-2], sheet.iloc[-1]
    assert total['WKN'] == 'TOTAL'
    assert account_balance['Name'] == 'Related Account Balance'
    assert total['Depot'] == pytest.approx(sheet['Depot'].iloc[:-2].sum())


def test_excel_shows_every_column_in_its_unit(request: TopRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fixtures_dir = request.path.parent.parent / 'fixtures'
    monkeypatch.chdir(tmp_path)  # the excel file is written to the working directory

    result = CliRunner().invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'), '--config', str(fixtures_dir / 'kommer.toml'), '--output', 'excel',
        'simulate', 'share-sell', '--target-net', '1000', '--tax-rate', '26.375'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    header, first_row, *_ = load_workbook(next(tmp_path.glob('*.xlsx'))).active.iter_rows()
    formats = {title.value: cell.number_format for title, cell in zip(header, first_row)}
    assert formats['Shares'] == '0.0000####'
    assert formats['Tax Ratio'] == '0.00%'
    assert 'EUR' in formats['Net Proceeds']


@pytest.mark.parametrize('command, expected', [
    (('simulate', 'pmt', '--date', '2025-01-21', '--end-date', '2060-01-01', '--return', '4', '--tax-rate', '26.375'), ' 5.16% '),
    (('simulate', 'share-sell', '--date', '2025-01-21', '--tax-rate', '26.375', '--lots', '--fields', 'securityName,exemptRate'), ' 30.00% '),
])
def test_rates_are_shown_in_percent(request: TopRequest, command: tuple[str, ...], expected: str) -> None:
    fixtures_dir = request.path.parent.parent / 'fixtures'

    result = CliRunner().invoke(app, ['--file', str(fixtures_dir / 'kommer.ids.xml'), '--config', str(fixtures_dir / 'kommer.toml'), *command], env={'COLUMNS': '200'})

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    assert expected in result.output
    assert '€ 120.00' not in result.output  # the exempt rates added up as money


def test_excel_total_does_not_sum_the_class_share(request: TopRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fixtures_dir = request.path.parent.parent / 'fixtures'
    monkeypatch.chdir(tmp_path)  # the excel file is written to the working directory

    result = CliRunner().invoke(app, [
        '--file', str(fixtures_dir / 'kommer.ids.xml'), '--config', str(fixtures_dir / 'kommer.toml'), '--output', 'excel',
        'simulate', 'share-sell', '--target-net', '1000', '--preserve-allocation', 'Anlagekategorien', '--tax-rate', '26.375'
    ])

    assert result.exit_code == 0, f"Command failed with: {result.output}"
    total = pd.read_excel(next(tmp_path.glob('*.xlsx'))).iloc[-1]
    assert total['Asset Class'] == 'TOTAL'
    assert pd.isna(total['Class Share'])


class _LaterDatetime(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> '_LaterDatetime':
        return cls(2030, 6, 1)


@pytest.mark.parametrize('command', ['accounts', 'securities', 'cash-flows', 'taxonomies'])
def test_view_defaults_to_the_date_of_the_run_not_of_the_start(command: str, request: TopRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    fixtures_dir = request.path.parent.parent / 'fixtures'
    monkeypatch.setattr('pp_terminal.utils.helper.datetime', _LaterDatetime)

    result = CliRunner().invoke(app, ['--file', str(fixtures_dir / 'kommer.ids.xml'), '--config', str(fixtures_dir / 'kommer.toml'), 'view', command])

    assert result.exit_code == 0, result.output
    assert 'per 2030-06-01' in result.stdout
