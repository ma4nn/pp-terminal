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

# pylint: disable=c-extension-no-member
import logging
import re
from pathlib import Path
from typing import Any

import lxml.etree as ET
import pytest

from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from pp_terminal.data.xml_anonymizer import XmlAnonymizer
from pp_terminal.exceptions import InputError


def test_date_shifting_preserves_order(tmp_path: Path) -> None:
    """Relative date order is preserved after anonymization."""
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <transactions>
      <account-transaction>
        <date>2019-01-01</date>
      </account-transaction>
      <account-transaction>
        <date>2019-06-01</date>
      </account-transaction>
    </transactions>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    dates = tree.findall('.//date')

    assert len(dates) == 2, "Should have two dates"
    shifted1 = dates[0].text
    shifted2 = dates[1].text

    assert shifted1 < shifted2, "Date order should be preserved"
    assert shifted1 != "2019-01-01", "First date should be changed"
    assert shifted2 != "2019-06-01", "Second date should be changed"


def test_date_shifting_with_time(tmp_path: Path) -> None:
    """Date shifting works with ISO datetime format."""
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <transactions>
      <account-transaction>
        <date>2019-01-01T00:00</date>
      </account-transaction>
    </transactions>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    date = tree.find('.//date')

    assert date is not None, "Date element should exist"
    shifted = date.text

    assert "T" in shifted, "Time component should be preserved"
    assert shifted != "2019-01-01T00:00", "Date should be changed"


def test_xstream_ids_unchanged(tmp_path: Path) -> None:
    """XStream id and reference attributes are not modified."""
    xml_content = """<client id="1">
  <account id="20">
    <name>Test Account</name>
  </account>
  <portfolio id="24">
    <name>Test Portfolio</name>
    <referenceAccount reference="20"/>
  </portfolio>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    root = tree.getroot()

    assert root.get('id') == '1', "Root id should be unchanged"
    account = root.find('.//account')
    assert account.get('id') == '20', "Account id should be unchanged"
    ref_account = root.find('.//referenceAccount')
    assert ref_account.get('reference') == '20', "Reference should be unchanged"


def test_financial_ids_preserved(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <security id="2">
    <uuid>f52d3250-9a9f-4fd5-b4e4-5bcf705e0a15</uuid>
    <name>Test Security</name>
    <isin>DE0008469008</isin>
    <wkn>846900</wkn>
    <tickerSymbol>^GDAXI</tickerSymbol>
  </security>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    security = tree.find('.//security')

    assert security.find('uuid').text == "f52d3250-9a9f-4fd5-b4e4-5bcf705e0a15", "UUID should be unchanged"
    assert security.find('isin').text == "DE0008469008", "ISIN should be unchanged"
    assert security.find('wkn').text == "846900", "WKN should be unchanged"
    assert security.find('tickerSymbol').text == "^GDAXI", "Ticker should be unchanged"


def test_amount_randomization_preserves_magnitude(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <transactions>
      <account-transaction>
        <amount>1000000</amount>
      </account-transaction>
    </transactions>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42, amount_factor_range=(0.5, 2.0))
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    amount = tree.find('.//amount')
    new_amount = int(amount.text)

    assert 500000 <= new_amount <= 2000000, f"Amount {new_amount} out of expected range"
    assert new_amount != 1000000, "Amount should be changed"


def test_names_are_anonymized(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <security id="2">
    <name>Real Company Name</name>
  </security>
  <account id="3">
    <name>My Personal Account</name>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    security_name = tree.find('.//security/name').text
    account_name = tree.find('.//account/name').text

    assert security_name == "Real Company Name", "Security name should NOT be changed"
    assert account_name != "My Personal Account", "Account name should be changed"


def test_names_chosen_by_the_user_are_anonymized(tmp_path: Path) -> None:
    input_file, output_file = tmp_path / "test_input.xml", tmp_path / "test_output.xml"
    input_file.write_text("""<client id="1">
  <watchlist><name>Depot Erika Mustermann</name></watchlist>
  <investment-plan><name>Sparplan Max Mustermann</name></investment-plan>
  <dashboard name="Finanzen Erika Mustermann"/>
  <taxonomy><name>Asset Allocation</name><root><name>Asset Allocation</name><classification><name>Aktien</name></classification></root></taxonomy>
  <attribute-type><name>Vendor</name></attribute-type>
</client>""")

    XmlAnonymizer(seed=42).anonymize_file(input_file, output_file)

    assert 'Mustermann' not in output_file.read_text()
    tree = ET.parse(str(output_file))
    assert tree.find('.//watchlist/name').text != 'Depot Erika Mustermann'
    assert tree.find('.//investment-plan/name').text != 'Sparplan Max Mustermann'
    assert [name.text for name in tree.findall('.//taxonomy//name')] == ['Asset Allocation', 'Asset Allocation', 'Aktien']
    assert tree.find('.//attribute-type/name').text == 'Vendor'


def test_feed_urls_are_removed(tmp_path: Path) -> None:
    """They may carry an API token."""
    input_file, output_file = tmp_path / "test_input.xml", tmp_path / "test_output.xml"
    input_file.write_text("""<client id="1">
  <security id="2">
    <name>Test Security</name>
    <feed>GENERIC-JSON</feed>
    <feedURL>https://api.example.com/eod/XYZ?api_token=SECRET</feedURL>
    <latestFeed>GENERIC-JSON</latestFeed>
    <latestFeedURL>https://api.example.com/latest/XYZ?api_token=SECRET</latestFeedURL>
  </security>
</client>""")

    XmlAnonymizer(seed=42).anonymize_file(input_file, output_file)

    assert 'example.com' not in output_file.read_text()
    assert ET.parse(str(output_file)).find('.//feed').text == 'GENERIC-JSON'


def test_notes_are_anonymized(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <note>This is my personal note with sensitive info</note>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    note = tree.find('.//note').text

    assert note != "This is my personal note with sensitive info", "Note should be replaced"


def test_empty_notes_preserved(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <note></note>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    note = tree.find('.//note')

    assert not note.text or not note.text.strip(), "Empty note should remain empty"


def test_deterministic_anonymization(tmp_path: Path) -> None:
    input_file = tmp_path / "test_input.xml"
    input_file.write_text("""<client id="1">
  <account id="2">
    <name>Test Account</name>
    <transactions>
      <account-transaction>
        <date>2019-01-01</date>
        <amount>100000</amount>
      </account-transaction>
    </transactions>
  </account>
</client>""")

    def anonymize(seed: int) -> list[str | None]:
        output_file = tmp_path / "test_output.xml"
        XmlAnonymizer(seed=seed).anonymize_file(input_file, output_file)
        return [ET.parse(str(output_file)).findtext(f'.//{tag}') for tag in ('name', 'date', 'amount')]

    first, second, other = anonymize(42), anonymize(42), anonymize(43)

    assert first == second
    assert all(value != other_value for value, other_value in zip(first, other))


def test_price_attributes_anonymized(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <security id="2">
    <name>Test</name>
    <prices>
      <price t="2015-01-16" v="1016776950000"/>
    </prices>
  </security>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    price = tree.find('.//price')

    assert price.get('t') != "2015-01-16", "Price date should be changed"
    assert price.get('v') != "1016776950000", "Price value should be changed"


def test_latest_price_is_anonymized_like_the_historical_prices(tmp_path: Path) -> None:
    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text("""<client id="1">
  <security id="2">
    <name>Test</name>
    <prices>
      <price t="2015-01-16" v="1000000000000"/>
    </prices>
    <latest t="2015-01-16" v="1000000000000">
      <high>1000000000000</high>
      <low>-1</low>
    </latest>
  </security>
</client>""")

    XmlAnonymizer(seed=42).anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    price, latest = tree.find('.//price'), tree.find('.//latest')

    assert latest.get('t') != "2015-01-16"
    assert (latest.get('t'), latest.get('v')) == (price.get('t'), price.get('v'))
    assert (latest.findtext('high'), latest.findtext('low')) == (price.get('v'), '-1')


def test_attribute_anonymization_with_config(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <securities>
    <security id="2">
      <name>Test Security</name>
      <attributes>
        <map>
          <entry>
            <string>test-uuid-123</string>
            <string>0.75</string>
          </entry>
        </map>
      </attributes>
    </security>
  </securities>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    config = {
        "test-uuid-123": {
            "provider": "pyfloat",
            "args": {"min_value": 0.0, "max_value": 1.0, "right_digits": 2}
        }
    }

    anonymizer = XmlAnonymizer(seed=42, config=config)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    entry = tree.find('.//entry')
    strings = entry.findall('string')

    assert strings[0].text == "test-uuid-123", "UUID should remain unchanged"
    assert strings[1].text != "0.75", "Value should be changed"
    assert 0.0 <= float(strings[1].text) <= 1.0, "Value should be between 0 and 1"


@pytest.mark.parametrize('value, provider, args, expected', [
    ('<double>0.0325</double>', 'pyfloat', {'min_value': 1.0, 'max_value': 2.0, 'right_digits': 2}, r'<double>1\.\d{1,2}</double>'),
    ('<long>5</long>', 'pyint', {'min_value': 1000, 'max_value': 2000}, r'<long>1\d{3}</long>'),
    ('<local-date>2099-12-31</local-date>', 'date', {}, r'<local-date>(19|20)\d{2}-\d{2}-\d{2}</local-date>'),
    ('<boolean>true</boolean>', 'pybool', {'truth_probability': 0}, r'<boolean>false</boolean>'),
])
def test_attributes_of_any_type_are_anonymized(value: str, provider: str, args: dict[str, Any], expected: str, tmp_path: Path) -> None:
    input_file, output_file = tmp_path / "test_input.xml", tmp_path / "test_output.xml"
    input_file.write_text(f'<client id="1"><account id="2"><attributes><map><entry><string>test-uuid-123</string>{value}</entry></map></attributes></account></client>')

    XmlAnonymizer(seed=42, config={'test-uuid-123': {'provider': provider, 'args': args}}).anonymize_file(input_file, output_file)

    content = output_file.read_text()
    assert value not in content
    assert re.search(expected, content)


@pytest.mark.parametrize('value, provider', [
    ('<double>0.0325</double>', 'word'), ('<long>5</long>', 'word'), ('<local-date>2099-12-31</local-date>', 'word'), ('<boolean>true</boolean>', 'word'),
    ('<double>0.0325</double>', 'not_a_provider'),
])
def test_provider_not_returning_the_type_of_the_attribute_is_rejected(value: str, provider: str, tmp_path: Path) -> None:
    input_file = tmp_path / "test_input.xml"
    input_file.write_text(f'<client id="1"><account id="2"><attributes><map><entry><string>test-uuid-123</string>{value}</entry></map></attributes></account></client>')

    with pytest.raises(InputError, match=f'provider "{provider}" of attribute test-uuid-123'):
        XmlAnonymizer(seed=42, config={'test-uuid-123': {'provider': provider}}).anonymize_file(input_file, tmp_path / "test_output.xml")


def test_attribute_of_an_unsupported_type_is_reported(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    value = '<limitPrice><operator>GREATER</operator><value>12300000000</value></limitPrice>'
    input_file, output_file = tmp_path / "test_input.xml", tmp_path / "test_output.xml"
    input_file.write_text(f'<client id="1"><security id="2"><attributes><map><entry><string>test-uuid-123</string>{value}</entry></map></attributes></security></client>')

    with caplog.at_level(logging.WARNING):
        XmlAnonymizer(seed=42, config={'test-uuid-123': {'provider': 'pyint'}}).anonymize_file(input_file, output_file)

    assert value in output_file.read_text()
    assert 'test-uuid-123 is not anonymized' in caplog.text


def test_attribute_anonymization_without_config(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <securities>
    <security id="2">
      <name>Test</name>
      <attributes>
        <map>
          <entry>
            <string>unconfigured-uuid</string>
            <string>original-value</string>
          </entry>
        </map>
      </attributes>
    </security>
  </securities>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    entry = tree.find('.//entry')
    strings = entry.findall('string')

    assert strings[0].text == "unconfigured-uuid", "UUID should remain unchanged"
    assert strings[1].text == "original-value", "Value should remain unchanged"


def test_attribute_uuid_not_in_xml_no_error(tmp_path: Path) -> None:
    """Test that specifying a non-existent UUID in anonymization config doesn't cause errors."""
    xml_content = """<client id="1">
  <security id="2">
    <name>Test</name>
  </security>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    config = {
        "non-existent-uuid-123": {
            "provider": "pyfloat"
        }
    }

    anonymizer = XmlAnonymizer(seed=42, config=config)
    # Should not raise an error, just silently doesn't match anything
    anonymizer.anonymize_file(input_file, output_file)


def test_shares_are_randomized(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <transactions>
      <account-transaction>
        <shares>2400000000</shares>
      </account-transaction>
    </transactions>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42, amount_factor_range=(0.5, 2.0))
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    new_shares = int(tree.find('.//shares').text)

    assert 1200000000 <= new_shares <= 4800000000, f"Shares {new_shares} out of expected range"
    assert new_shares != 2400000000, "Shares should be changed"


def test_unit_amount_attribute_anonymized(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <transactions>
      <account-transaction>
        <units>
          <unit type="TAX">
            <amount currency="EUR" amount="99500"/>
          </unit>
        </units>
      </account-transaction>
    </transactions>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42, amount_factor_range=(2.0, 3.0))
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    amount = tree.find('.//unit/amount')

    assert amount.get('amount') != "99500", "Amount attribute should be changed"
    assert amount.get('currency') == "EUR", "Currency should be unchanged"


def test_forex_amount_attribute_anonymized(tmp_path: Path) -> None:
    """Foreign currency amounts in forex elements must not leak into the output."""
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <transactions>
      <account-transaction>
        <units>
          <unit type="GROSS_VALUE">
            <amount currency="EUR" amount="123456"/>
            <forex currency="USD" amount="654321"/>
            <exchangeRate>0.89</exchangeRate>
          </unit>
        </units>
      </account-transaction>
    </transactions>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42, amount_factor_range=(2.0, 3.0))
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    forex = tree.find('.//forex')

    assert forex.get('amount') != "654321", "Forex amount attribute should be changed"
    assert forex.get('currency') == "USD", "Forex currency should be unchanged"
    assert tree.find('.//exchangeRate').text == "0.89", "Exchange rate should be unchanged"


def test_source_filename_anonymized(tmp_path: Path) -> None:
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <transactions>
      <account-transaction>
        <source>Kontoauszug_DE12345678901234567890.pdf</source>
      </account-transaction>
    </transactions>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    source = tree.find('.//source').text

    assert source != "Kontoauszug_DE12345678901234567890.pdf", "Source filename should be changed"
    assert "DE12345678901234567890" not in source, "Account number should not survive"


def test_unparseable_values_kept_with_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Unparseable dates and amounts pass through unchanged but emit a warning."""
    xml_content = """<client id="1">
  <account id="2">
    <name>Test</name>
    <transactions>
      <account-transaction>
        <date>not-a-date</date>
        <amount>N/A</amount>
      </account-transaction>
    </transactions>
  </account>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    anonymizer = XmlAnonymizer(seed=42)
    with caplog.at_level(logging.WARNING):
        anonymizer.anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))

    assert tree.find('.//date').text == "not-a-date", "Unparseable date should pass through"
    assert tree.find('.//amount').text == "N/A", "Unparseable amount should pass through"
    assert "not-a-date" in caplog.text, "Warning for unparseable date expected"
    assert "N/A" in caplog.text, "Warning for unparseable amount expected"


def test_fixture_names_are_anonymized(request: pytest.FixtureRequest, tmp_path: Path) -> None:
    """No account or portfolio name from the fixture survives anonymization."""
    fixture = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    output_file = tmp_path / "anonymized.xml"

    XmlAnonymizer(seed=42).anonymize_file(fixture, output_file)

    content = output_file.read_text()
    for original_name in ('Wertpapierkonto', 'Tagesgeld', 'Fremdwährungskonto', 'Kryptowährung', '>Depot<'):
        assert original_name not in content, f"Name '{original_name}' should not survive"


def test_fixture_amounts_and_shares_are_anonymized(request: pytest.FixtureRequest, tmp_path: Path) -> None:
    """No amount or shares value from the fixture survives anonymization."""
    fixture = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    output_file = tmp_path / "anonymized.xml"

    XmlAnonymizer(seed=42, amount_factor_range=(2.0, 3.0)).anonymize_file(fixture, output_file)

    original = ET.parse(str(fixture))
    anonymized = ET.parse(str(output_file))
    for tag in ('amount', 'shares'):
        original_values = [(element.text, element.get('amount')) for element in original.iter(tag)]
        anonymized_values = [(element.text, element.get('amount')) for element in anonymized.iter(tag)]

        assert len(original_values) > 0, f"Fixture should contain {tag} elements"
        assert len(original_values) == len(anonymized_values), f"Number of {tag} elements should be unchanged"
        for (original_text, original_attribute), (anonymized_text, anonymized_attribute) in zip(original_values, anonymized_values):
            if original_text and original_text != '0':
                assert anonymized_text != original_text, f"Value of {tag} element should be changed"
            if original_attribute and original_attribute != '0':
                assert anonymized_attribute != original_attribute, f"Amount attribute of {tag} element should be changed"


def test_anonymized_fixture_loads_into_portfolio(request: pytest.FixtureRequest, tmp_path: Path) -> None:
    fixture = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    output_file = tmp_path / "anonymized.xml"

    XmlAnonymizer(seed=42).anonymize_file(fixture, output_file)

    portfolio = PpPortfolioBuilder().construct(output_file)

    assert not portfolio.securities_accounts.empty, "Anonymized file should still contain securities accounts"
    assert not portfolio.securities_account_transactions.empty, "Anonymized file should still contain transactions"


# Portfolio Performance serializes whichever leg of a cross entry it reaches first inline and the other
# one as a reference, so either tag of a pair can be the one carrying the figures.
@pytest.mark.parametrize('outer_tag, inner_tag', [
    ('portfolio-transaction', 'transactionFrom'),
    ('portfolio-transaction', 'transactionTo'),
    ('account-transaction', 'portfolioTransaction'),
    ('portfolioTransaction', 'accountTransaction'),
])
def test_cross_entry_legs_keep_booking_the_same_amount_and_shares(outer_tag: str, inner_tag: str, tmp_path: Path) -> None:
    """Both legs of a cross entry must stay in sync: Portfolio Performance books one share count and one
    amount on each, and anonymizing them apart would produce a file that contradicts itself."""
    xml_content = f"""<client id="1">
  <portfolio id="2">
    <name>Test</name>
    <transactions>
      <{outer_tag} id="3">
        <amount>1000000</amount>
        <crossEntry class="portfolio-transfer" id="4">
          <{inner_tag} id="5">
            <amount>1000000</amount>
            <shares>2400000000</shares>
          </{inner_tag}>
        </crossEntry>
        <shares>2400000000</shares>
      </{outer_tag}>
    </transactions>
  </portfolio>
</client>"""

    input_file = tmp_path / "test_input.xml"
    output_file = tmp_path / "test_output.xml"
    input_file.write_text(xml_content)

    XmlAnonymizer(seed=42, amount_factor_range=(0.5, 2.0)).anonymize_file(input_file, output_file)

    tree = ET.parse(str(output_file))
    shares = [int(element.text) for element in tree.iter('shares')]
    amounts = [int(element.text) for element in tree.iter('amount')]

    assert len(set(shares)) == 1, f"Transfer legs booked differing share counts: {shares}"
    assert len(set(amounts)) == 1, f"Transfer legs booked differing amounts: {amounts}"
    assert shares[0] != 2400000000, "Shares should be changed"


def test_fixture_cross_entry_legs_stay_in_sync(request: pytest.FixtureRequest, tmp_path: Path) -> None:
    """Every cross entry in a real Portfolio Performance file must still book one amount across both of its
    legs after anonymization (only the securities leg of a buysell carries shares, so those cannot be paired
    here — the synthetic transfers above cover that)."""
    fixture = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    output_file = tmp_path / "anonymized.xml"

    XmlAnonymizer(seed=42).anonymize_file(fixture, output_file)

    tree = ET.parse(str(output_file))
    elements_by_id = {element.get('id'): element for element in tree.iter() if element.get('id')}
    # spelled out rather than read from the anonymizer, so dropping a tag there cannot silently
    # shrink what this test compares
    leg_tags = ('portfolioTransaction', 'accountTransaction', 'transactionFrom', 'transactionTo')

    compared = 0
    for cross_entry in tree.iter('crossEntry'):
        legs = [elements_by_id[leg.get('reference')] if leg.get('reference') else leg
                for leg in cross_entry if leg.tag in leg_tags]
        amounts = [leg.findtext('amount') for leg in legs if leg.findtext('amount') is not None]
        if len(amounts) < 2:
            continue  # the other leg is serialized as a reference outside this cross entry
        compared += 1
        assert len(set(amounts)) == 1, f"{cross_entry.get('class')} legs book differing amounts: {amounts}"

    assert compared > 0, "Fixture should contain cross entries with both legs booking an amount"
