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

import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pandas as pd
import pytest
from _pytest.fixtures import TopRequest

from pp_terminal.exceptions import InputError
from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder, CachedPpPortfolioBuilder
from pp_terminal.data.ppxml2db_wrapper import Ppxml2dbWrapper, DB_NAME_IN_MEMORY
from pp_terminal.domain.cost_basis import SellContext, calculate_cost_basis_by_security, enrich_fifo_lots, lots_to_currency
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import TransactionType
from pp_terminal.utils.cache import get_cache_path

EXPECTED_AMOUNT_SIGNS = {
    TransactionType.BUY: -1,
    TransactionType.SELL: 1,
    TransactionType.DELIVERY_INBOUND: 1,
    TransactionType.DELIVERY_OUTBOUND: 1,
    TransactionType.TRANSFER_IN: 1,
    TransactionType.TRANSFER_OUT: -1,
    TransactionType.DEPOSIT: 1,
    TransactionType.REMOVAL: -1,
    TransactionType.INTEREST: 1,
    TransactionType.INTEREST_CHARGE: -1,
    TransactionType.FEES_REFUND: 1,
    TransactionType.FEES: -1,
    TransactionType.DIVIDENDS: 1,
    TransactionType.TAXES: -1,
    TransactionType.TAX_REFUND: 1,
}


def test_import_non_existent_file() -> None:
    with pytest.raises(FileNotFoundError):
        CachedPpPortfolioBuilder().construct(Path('non-existing.xml'))


@pytest.mark.parametrize("xml_file", ['invalid.xml', 'other.xml'])
def test_import_invalid_xml(request: TopRequest, xml_file: str) -> None:
    with pytest.raises(InputError):
        PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / xml_file)


def test_import_xml_violating_schema(request: TopRequest, tmp_path: Path) -> None:
    xml = (request.path.parent.parent / 'fixtures' / 'partial_sell.ids.xml').read_text(encoding='utf-8')
    file = tmp_path / 'security_without_name.ids.xml'
    file.write_text(xml.replace('<name>Test World ETF</name>', ''), encoding='utf-8')

    with pytest.raises(InputError, match="'name' contains null values"):
        PpPortfolioBuilder().construct(file)


def test_import_xml_without_ids(request: TopRequest) -> None:
    """The default xml flavor uses relative path references instead of id attributes."""
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'kommer.xml')

    assert not portfolio.securities.empty


def test_import_xml_without_ids_matches_id_flavor(request: TopRequest) -> None:
    fixtures = request.path.parent.parent / 'fixtures'
    without_ids = PpPortfolioBuilder().construct(fixtures / 'kommer.xml')
    with_ids = PpPortfolioBuilder().construct(fixtures / 'kommer.ids.xml')

    assert without_ids.base_currency == with_ids.base_currency
    assert without_ids.taxonomies == with_ids.taxonomies
    assert without_ids.all_attributes == with_ids.all_attributes

    # the "with ids" export carries one extra security attribute, shifting the xml bookkeeping columns too
    diverging = ['2baac2d0-459b-4b41-a0ef-d7dad0866892', '_xmlid', '_order']
    for name in ('securities', 'prices', 'taxonomy_assignments', 'securities_accounts', 'deposit_accounts',
                 'securities_account_transactions', 'deposit_account_transactions'):
        pd.testing.assert_frame_equal(getattr(without_ids, name).drop(columns=diverging, errors='ignore'),
                                      getattr(with_ids, name).drop(columns=diverging, errors='ignore'))


def test_import_boolean_attribute(request: TopRequest) -> None:
    """Portfolio Performance writes a java.lang.Boolean attribute as <boolean>true</boolean>."""
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'boolean_attribute.ids.xml')

    assert 'sustainable' in portfolio.security_attributes
    values = portfolio.securities.set_index('name')['sustainable']
    assert values['Sustainable ETF'] is True
    assert values['Conventional ETF'] is False
    assert pd.isna(values['Unrated ETF'])


def test_import_scaled_attributes(request: TopRequest) -> None:
    """Portfolio Performance writes an amount as <long> in cents and a quote multiplied by 10^8."""
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'boolean_attribute.ids.xml')

    security = portfolio.securities.set_index('name').loc['Sustainable ETF']
    assert security['aum'] == pytest.approx(500_000_000)
    assert security['price-limit'] == pytest.approx(12.5)


def test_import_pp_empty_xml(request: TopRequest) -> None:
    CachedPpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'empty.ids.xml')


def test_import_xml_with_null_property_value(request: TopRequest) -> None:
    """PP v69+ can have properties with empty/null values (e.g. portfolio-chart-details)."""
    CachedPpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'empty_null_prop.ids.xml')


def test_cache_database_is_written_for_special_character_filename(request: TopRequest, tmp_path: Path) -> None:
    """A "$" in the filename used to break the cache path, silently falling back to an in-memory database."""
    xml_file = tmp_path / 'depot $ [2025].ids.xml'
    shutil.copy(request.path.parent.parent / 'fixtures' / 'empty.ids.xml', xml_file)

    CachedPpPortfolioBuilder().construct(xml_file)

    assert get_cache_path(xml_file).exists()


def test_import_missing_base_currency_property(request: TopRequest) -> None:
    """A database without baseCurrency can occur when a cache database is reused and XML parsing is skipped."""
    xml_file = request.path.parent.parent / 'fixtures' / 'empty.ids.xml'
    db = Ppxml2dbWrapper()
    db.open(xml_file)
    db.connection.execute("delete from property where name = 'baseCurrency'")

    with patch.object(db, 'open'), pytest.raises(InputError):
        PpPortfolioBuilder(db).construct(xml_file)


def test_transaction_amount_sign_and_scaling_per_type(request: TopRequest) -> None:
    """Fixture stores each type once with amount 123456 (cents); portfolio transactions with shares 250000000 (10^8 scale)."""
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'transaction_types.ids.xml')

    transactions = pd.concat([portfolio.deposit_account_transactions, portfolio.securities_account_transactions])

    for transaction_type in TransactionType:
        amounts = transactions.loc[transactions['type'] == transaction_type.value, 'amount']
        assert amounts.tolist() == [EXPECTED_AMOUNT_SIGNS[transaction_type] * 1234.56], transaction_type.value

    assert portfolio.securities_account_transactions['shares'].tolist() == [2.5] * 6


def test_deposit_account_transactions_are_booked_in_the_account_currency(request: TopRequest) -> None:
    """A 25.00 USD and a 10.00 EUR gross dividend, credited to a EUR account as 16.50 and 7.25 after taxes and fees,
    and a transfer of 100.00 EUR to a USD account as 110.00 USD."""
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'forex.ids.xml')

    transactions = portfolio.deposit_account_transactions.sort_values('amount', ascending=False)

    assert transactions['currency'].tolist() == ['EUR', 'USD', 'EUR', 'EUR', 'EUR']
    assert transactions['amount'].tolist() == [1000.0, 110.0, 16.5, 7.25, -100.0]
    assert transactions['taxes'].tolist() == [0.0, 0.0, 3.0, 2.5, 0.0]
    assert transactions['fees'].tolist() == [0.0, 0.0, 0.5, 0.25, 0.0]
    dividends = transactions[transactions['type'] == TransactionType.DIVIDENDS.value]
    assert dividends['forexGrossValue'].dropna().tolist() == [25.0]
    assert dividends['forexCurrency'].dropna().tolist() == ['USD']
    assert PortfolioSnapshot(portfolio, datetime(2024, 12, 31)).balances.to_dict() == {
        ('forex-account-001', 'EUR'): 923.75,
        ('forex-account-002', 'USD'): 110.0,
    }


def test_foreign_currency_purchase_is_booked_in_the_security_currency(request: TopRequest) -> None:
    """An inbound delivery of 10 shares for 500.00 USD at 0.8 EUR, with 8.00 EUR (10.00 USD) fees and 4.00 EUR (5.00 USD) taxes."""
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'forex.ids.xml')

    purchase = portfolio.securities_account_transactions.iloc[0]

    assert purchase['currency'] == 'USD'
    assert purchase['amount'] == pytest.approx(505.0)
    assert purchase['fees'] == pytest.approx(10.0)
    assert purchase['taxes'] == pytest.approx(5.0)
    assert (purchase['exchangeRate'], purchase['accountCurrency']) == (pytest.approx(0.8), 'EUR')
    assert calculate_cost_basis_by_security(portfolio.securities_account_transactions.iloc[[0]]).sum() == pytest.approx(515.0)


def test_foreign_currency_position_costs_the_amount_paid_in_the_account_currency(request: TopRequest) -> None:
    """6 of the 10 shares delivered for 412.00 EUR are left."""
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'forex.ids.xml')
    lots = enrich_fifo_lots(portfolio.securities_account_transactions, SellContext(datetime(2024, 12, 31), 60.0, 25.0, 0.0))

    rates = pd.DataFrame({'rate': [1.25]}, index=pd.MultiIndex.from_tuples([(datetime(2024, 1, 2), 'USD')], names=['date', 'currency']))

    lots = lots_to_currency(lots, rates, 'EUR', datetime(2024, 12, 31))

    assert lots['costBasis'].sum() == pytest.approx(412.0 * 0.6)


def test_worthless_outbound_delivery_reduces_the_foreign_currency_position(request: TopRequest) -> None:
    """4 of 10 shares in USD are written off with a gross value of 0, which has no exchange rate to derive."""
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'forex.ids.xml')

    share_balances = PortfolioSnapshot(portfolio, datetime(2024, 12, 31)).share_balances

    assert share_balances.to_dict() == {('forex-portfolio-001', 'forex-security-usd-001', 'USD'): 6.0}


def test_xml_file_opened_readonly(request: TopRequest) -> None:
    """Verify that Portfolio Performance XML files are opened in read-only mode."""
    xml_file_path = request.path.parent.parent / 'fixtures' / 'empty.ids.xml'

    # Track the mode parameter passed to file.open()
    original_open = Path.open
    open_call_args: dict[str, Any] = {}

    def tracked_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        open_call_args['mode'] = kwargs.get('mode', 'r')
        open_call_args['path'] = self
        return original_open(self, *args, **kwargs)

    with patch.object(Path, 'open', tracked_open):
        PpPortfolioBuilder().construct(xml_file_path)

    assert 'mode' in open_call_args, "Path.open() was not called"
    assert open_call_args['mode'] == 'rb', \
        f"Expected file to be opened with mode='rb', but got mode='{open_call_args['mode']}'"
    assert open_call_args['path'] == xml_file_path, \
        f"Expected {xml_file_path} to be opened, but got {open_call_args['path']}'"


def test_cache_disabled_uses_in_memory(request: TopRequest, tmp_path: Path) -> None:
    """Test that use_cache=False uses in-memory database."""
    xml_file = request.path.parent.parent / 'fixtures' / 'empty.ids.xml'

    # Create temporary copy to avoid interference with other tests
    temp_xml = tmp_path / 'test.xml'
    temp_xml.write_bytes(xml_file.read_bytes())

    # Build portfolio without caching
    PpPortfolioBuilder().construct(temp_xml)

    # Verify no cache file was created
    cache_files = list(tmp_path.glob('.test.*.pp-terminal.db'))
    assert len(cache_files) == 0

def test_cache_hit_reuses_existing(request: TopRequest, tmp_path: Path) -> None:
    """Test that existing valid cache is reused."""
    xml_file = request.path.parent.parent / 'fixtures' / 'empty.ids.xml'

    # Create temporary copy
    temp_xml = tmp_path / 'test.xml'
    temp_xml.write_bytes(xml_file.read_bytes())

    # First build: creates cache
    CachedPpPortfolioBuilder().construct(temp_xml)

    # Get cache file
    cache_files = list(tmp_path.glob('.test.*.pp-terminal.db'))
    assert len(cache_files) == 1
    cache_file = cache_files[0]
    cache_mtime = cache_file.stat().st_mtime

    # Second build: should reuse cache (we can't easily verify open() wasn't called
    # without complex mocking, but we can verify the cache file wasn't recreated)
    CachedPpPortfolioBuilder().construct(temp_xml)

    # Cache file should still exist and not be recreated
    assert cache_file.exists()
    assert cache_file.stat().st_mtime == cache_mtime

def test_cache_invalidation_on_xml_change(request: TopRequest, tmp_path: Path) -> None:
    """Test that cache is invalidated when XML changes."""
    xml_file = request.path.parent.parent / 'fixtures' / 'empty.ids.xml'

    # Create temporary copy
    temp_xml = tmp_path / 'test.xml'
    temp_xml.write_bytes(xml_file.read_bytes())

    # First build: creates cache
    CachedPpPortfolioBuilder().construct(temp_xml)

    # Get original cache file
    old_cache_files = list(tmp_path.glob('.test.*.pp-terminal.db'))
    assert len(old_cache_files) == 1
    old_cache_file = old_cache_files[0]

    # Modify XML file
    content = temp_xml.read_text()
    temp_xml.write_text(content + "<!-- modified -->")

    # Second build: should create new cache with different checksum
    CachedPpPortfolioBuilder().construct(temp_xml)

    # New cache file should exist
    new_cache_files = list(tmp_path.glob('.test.*.pp-terminal.db'))
    assert len(new_cache_files) == 1
    new_cache_file = new_cache_files[0]

    # Old cache should be cleaned up, new cache should have different name
    assert not old_cache_file.exists()
    assert new_cache_file.name != old_cache_file.name

def test_old_cache_cleanup(request: TopRequest, tmp_path: Path) -> None:
    """Test that old cache files are deleted."""
    xml_file = request.path.parent.parent / 'fixtures' / 'empty.ids.xml'

    # Create temporary copy
    temp_xml = tmp_path / 'test.xml'
    temp_xml.write_bytes(xml_file.read_bytes())

    # Create fake old cache files
    (tmp_path / '.test.abc123.pp-terminal.db').write_text('old cache 1')
    (tmp_path / '.test.def456.pp-terminal.db').write_text('old cache 2')

    # Build portfolio: should cleanup old caches
    CachedPpPortfolioBuilder().construct(temp_xml)

    # Verify old caches deleted, only current cache exists
    cache_files = list(tmp_path.glob('.test.*.pp-terminal.db'))
    assert len(cache_files) == 1
    assert not (tmp_path / '.test.abc123.pp-terminal.db').exists()
    assert not (tmp_path / '.test.def456.pp-terminal.db').exists()

def test_cache_fallback_on_io_error(request: TopRequest, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Test graceful fallback to in-memory on cache I/O error."""
    xml_file = request.path.parent.parent / 'fixtures' / 'empty.ids.xml'

    # Create temporary copy in read-only directory to simulate I/O error
    readonly_dir = tmp_path / 'readonly'
    readonly_dir.mkdir()
    temp_xml = readonly_dir / 'test.xml'
    temp_xml.write_bytes(xml_file.read_bytes())

    # Make directory read-only
    readonly_dir.chmod(0o555)

    try:
        # Should fall back to in-memory mode
        CachedPpPortfolioBuilder().construct(temp_xml)

        # Verify warning was logged
        assert any('Cache unavailable' in record.message or 'Failed to initialize cache' in record.message
                  for record in caplog.records)
    finally:
        # Restore permissions for cleanup
        readonly_dir.chmod(0o755)

def test_securities_percent_attributes_converted(request: TopRequest) -> None:
    """Test that securities with PercentPlainConverter attributes are loaded as decimals, not raw values."""
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml')

    exempt_attr_uuid = '2baac2d0-459b-4b41-a0ef-d7dad0866892'
    assert exempt_attr_uuid in portfolio.securities.columns

    securities_with_exemption = portfolio.securities[portfolio.securities[exempt_attr_uuid].notna()]
    assert len(securities_with_exemption) > 0, "Should have at least one security with exemption rate"

    # Verify values are decimals (0.0-1.0 range), not raw percentages (0-100)
    for value in securities_with_exemption[exempt_attr_uuid]:
        assert isinstance(value, float), f"Exemption rate should be float, got {type(value)}"
        assert 0.0 <= value <= 1.0, f"Exemption rate should be normalized (0.0-1.0), got {value}"


def test_transfer_target_account_from_cross_entry(request: TopRequest) -> None:  # pylint: disable=unused-argument
    """The portfolio-transfer cross-entry link must surface as transferTargetAccount on the TRANSFER_OUT row."""
    db = Ppxml2dbWrapper(dbname=DB_NAME_IN_MEMORY)
    conn = db.connection
    conn.executescript("""
        INSERT INTO property(name, value) VALUES ('baseCurrency', 'EUR');
        INSERT INTO account(_id, uuid, type, name, updatedAt, _xmlid, _order) VALUES
            (1, 'depot1', 'portfolio', 'Depot 1', '2020', 1, 1),
            (2, 'depot2', 'portfolio', 'Depot 2', '2020', 2, 2);
        INSERT INTO security(_id, uuid, name, currency, updatedAt) VALUES
            (1, 'sec1', 'Test ETF', 'EUR', '2020');
        INSERT INTO xact(_id, uuid, acctype, account, date, currency, amount, security, shares, type, updatedAt, _xmlid, _order) VALUES
            (1, 'x-buy', 'portfolio', 'depot1', '2020-01-15', 'EUR', 100000, 'sec1', 1000000000, 'BUY', '2020', 1, 1),
            (2, 'x-out', 'portfolio', 'depot1', '2023-01-15', 'EUR', 0, 'sec1', 1000000000, 'TRANSFER_OUT', '2023', 2, 2),
            (3, 'x-in', 'portfolio', 'depot2', '2023-01-15', 'EUR', 0, 'sec1', 1000000000, 'TRANSFER_IN', '2023', 3, 3);
        INSERT INTO xact_cross_entry(type, from_acc, from_xact, to_acc, to_xact) VALUES
            ('portfolio-transfer', 'depot1', 'x-out', 'depot2', 'x-in');
    """)
    conn.commit()

    db.open = lambda _: None  # type: ignore  # DB already seeded, skip XML parsing
    portfolio = PpPortfolioBuilder(db).construct(Path('unused.xml'))

    transactions = portfolio.securities_account_transactions.reset_index()
    transfer_out = transactions[transactions['type'] == TransactionType.TRANSFER_OUT.value]
    assert len(transfer_out) == 1
    assert transfer_out.iloc[0]['transferTargetAccount'] == 'depot2'

    # non-transfer rows carry no destination link
    buy = transactions[transactions['type'] == TransactionType.BUY.value]
    assert pd.isna(buy.iloc[0]['transferTargetAccount'])


def test_database_is_closed_if_the_xml_is_invalid(request: TopRequest) -> None:
    db = Ppxml2dbWrapper(dbname=DB_NAME_IN_MEMORY)

    with pytest.raises(InputError):
        PpPortfolioBuilder(db).construct(request.path.parent.parent / 'fixtures' / 'invalid.xml')

    with pytest.raises(sqlite3.ProgrammingError, match='closed'):
        db.connection.execute('select 1')


def test_latest_quote_overrides_historical_price_of_same_day(request: TopRequest) -> None:
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'kommer.xml')

    dax_prices = portfolio.prices.xs('f52d3250-9a9f-4fd5-b4e4-5bcf705e0a15', level='securityId')

    assert dax_prices.loc[pd.Timestamp('2025-01-21'), 'price'] == pytest.approx(20999.61)
    assert not dax_prices.index.duplicated().any()
