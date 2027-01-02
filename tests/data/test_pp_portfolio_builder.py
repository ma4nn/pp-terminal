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
from pathlib import Path

import pandas as pd
import pytest
from _pytest.fixtures import TopRequest

from pp_terminal.exceptions import InputError
from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from pp_terminal.domain.cost_basis import SellContext, calculate_cost_basis_by_security, enrich_fifo_lots, lots_to_currency
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import TransactionType

FIXTURES = Path(__file__).parent.parent / 'fixtures'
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
        PpPortfolioBuilder().construct(Path('non-existing.xml'))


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


def test_import_xml_without_ids_matches_id_flavor(request: TopRequest) -> None:
    fixtures = request.path.parent.parent / 'fixtures'
    without_ids = PpPortfolioBuilder().construct(fixtures / 'kommer.xml')
    with_ids = PpPortfolioBuilder().construct(fixtures / 'kommer.ids.xml')

    assert without_ids.base_currency == with_ids.base_currency
    assert without_ids.taxonomies == with_ids.taxonomies
    assert without_ids.all_attributes == with_ids.all_attributes

    for name in ('securities', 'prices', 'taxonomy_categories', 'taxonomy_assignments', 'securities_accounts', 'deposit_accounts',
                 'securities_account_transactions', 'deposit_account_transactions'):
        pd.testing.assert_frame_equal(getattr(without_ids, name), getattr(with_ids, name))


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
    PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'empty.ids.xml')


def test_import_xml_with_null_property_value(request: TopRequest) -> None:
    """PP v69+ can have properties with empty/null values (e.g. portfolio-chart-details)."""
    PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'empty_null_prop.ids.xml')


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


def test_import_xml_without_base_currency(tmp_path: Path) -> None:
    xml_file = tmp_path / 'without_base_currency.ids.xml'
    xml_file.write_text((FIXTURES / 'empty.ids.xml').read_text().replace('<baseCurrency>EUR</baseCurrency>', ''))

    with pytest.raises(InputError, match='missing baseCurrency'):
        PpPortfolioBuilder().construct(xml_file)


def test_the_xml_is_left_as_it_is_and_nothing_is_written_next_to_it(tmp_path: Path) -> None:
    xml_file = tmp_path / 'depot.xml'
    xml_file.write_bytes((FIXTURES / 'kommer.xml').read_bytes())

    PpPortfolioBuilder().construct(xml_file)

    assert list(tmp_path.iterdir()) == [xml_file]
    assert xml_file.read_bytes() == (FIXTURES / 'kommer.xml').read_bytes()


@pytest.mark.parametrize('xml_file', ['portfolio_transfer.ids.xml', 'portfolio_transfer.xml'])
def test_a_transfer_names_the_securities_account_it_goes_to(xml_file: str) -> None:
    transactions = PpPortfolioBuilder().construct(FIXTURES / xml_file).securities_account_transactions.set_index('type')

    assert transactions.loc[TransactionType.TRANSFER_OUT.value, 'transferTargetAccount'] == 'transfer-depot-b'
    assert pd.isna(transactions.loc[TransactionType.TRANSFER_IN.value, 'transferTargetAccount'])


@pytest.mark.parametrize('xml_file', ['portfolio_transfer.ids.xml', 'portfolio_transfer.xml'])
def test_transactions_of_the_same_time_keep_the_order_of_the_lists_of_their_accounts(xml_file: str) -> None:
    """The inbound leg is written inside the outbound one, but belongs to the list of the second securities account."""
    transactions = PpPortfolioBuilder().construct(FIXTURES / xml_file).securities_account_transactions

    assert transactions['uuid'].tolist() == ['transfer-txn-delivery-001', 'transfer-txn-out-001', 'transfer-txn-in-001']


def test_the_latest_quote_overrides_the_price_of_its_day_unless_outdated() -> None:
    prices = PpPortfolioBuilder().construct(FIXTURES / 'latest_quotes.ids.xml').prices['price'].unstack('securityId')

    history = {pd.Timestamp('2024-01-02'): 100.0, pd.Timestamp('2024-01-03'): 110.0}
    assert prices['quote-security-001'].dropna().to_dict() == history | {pd.Timestamp('2024-01-04'): 120.0}  # newer
    assert prices['quote-security-002'].dropna().to_dict() == history | {pd.Timestamp('2024-01-03'): 115.0}  # of the same day
    assert prices['quote-security-003'].dropna().to_dict() == history  # outdated
    assert prices['quote-security-004'].dropna().to_dict() == {pd.Timestamp('2024-01-04'): 50.0}  # without historical prices
    assert prices['quote-security-005'].dropna().to_dict() == history  # none


def test_attributes_without_a_plain_value_are_read() -> None:
    security = PpPortfolioBuilder().construct(FIXTURES / 'latest_quotes.ids.xml').securities.loc['quote-security-001']

    assert security['price-alert'] == 'GREATER_OR_EQUAL 12000000000'
    assert security['link'] == '{"label": "Example", "pattern": "https://example.com/{isin}"}'
    assert pd.isna(security['fund-size'])


def _with_reference_account(tmp_path: Path, reference: str) -> Path:
    xml_file = tmp_path / 'portfolio_transfer.xml'
    xml_file.write_text((FIXTURES / 'portfolio_transfer.xml').read_text().replace('"../../../accounts/account"', f'"{reference}"'))
    return xml_file


@pytest.mark.parametrize('reference', ['../../../accounts/account[2]', '../../../../accounts/account', '../../../accounts/account[x]', '../../../portfolios/portfolio[2]'])
def test_a_reference_that_leads_nowhere_is_reported_with_its_line(tmp_path: Path, reference: str) -> None:
    with pytest.raises(InputError, match=r'unable to resolve reference ".+" in line 41'):
        PpPortfolioBuilder().construct(_with_reference_account(tmp_path, reference))
