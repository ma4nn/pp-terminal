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
# pylint: disable=c-extension-no-member

import functools
import json
from pathlib import Path
from typing import Any, Callable, Iterator

import lxml.etree as ET
import numpy as np
import pandas as pd

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import AccountType, Attribute, Taxonomy, TransactionType
from pp_terminal.exceptions import InputError
from pp_terminal.utils.helper import enum_list_to_values
from pp_terminal.data.attribute_type_converter import convert_attribute_types, get_converter_column_name

type Element = ET._Element  # pylint: disable=protected-access
Resolve = Callable[[Element], Element]

_SCALE = 100000000
_CENTS_PER_EURO = 100
_NEGATIVE_DEPOSIT_ACCOUNT_TRANSACTION_TYPES = [
    TransactionType.TRANSFER_OUT,
    TransactionType.REMOVAL,
    TransactionType.INTEREST_CHARGE,
    TransactionType.FEES,
    TransactionType.TAXES,
    TransactionType.BUY,
]
_ATTRIBUTE_TYPE_ACCOUNT = 'name.abuchen.portfolio.model.Account'
_ATTRIBUTE_TYPE_SECURITY = 'name.abuchen.portfolio.model.Security'

_SECURITY_TAGS = ('onlineId', 'name', 'currencyCode', 'targetCurrencyCode', 'note', 'isin', 'tickerSymbol', 'calendar', 'wkn',
                  'feedTickerSymbol', 'feed', 'feedURL', 'latestFeed', 'latestFeedURL', 'isRetired', 'updatedAt')
_ACCOUNT_TAGS = ('name', 'currencyCode', 'note', 'isRetired', 'updatedAt')
_ACCOUNT_COLUMNS = ('type', 'name', 'referenceAccount', 'currencyCode', 'note', 'isRetired', 'updatedAt')
_TRANSACTION_TAGS = ('account-transaction', 'accountTransaction', 'portfolio-transaction', 'portfolioTransaction', 'transactionFrom', 'transactionTo')
_TRANSACTION_COLUMNS = ('currency', 'amount', 'forexGrossValue', 'forexCurrency', 'exchangeRate', 'accountCurrency', 'fees', 'taxes', 'uuid',
                        'type', 'shares', 'accountType', 'transferTargetAccount')
_RENAMED_TAGS = {'currencyCode': 'currency', 'targetCurrencyCode': 'targetCurrency'}


class PpPortfolioBuilder:  # pylint: disable=too-few-public-methods
    def construct(self, file: Path) -> Portfolio:
        try:
            root = ET.fromstring(file.read_bytes(), ET.XMLParser(resolve_entities=False, no_network=True))
            if root.tag != 'client':
                raise ValueError(f'unexpected root element "{root.tag}"')

            resolve = _resolver(root)
            accounts = {AccountType.DEPOSIT: [resolve(account) for account in root.iterfind('accounts/account')],
                        AccountType.SECURITIES: [resolve(account) for account in root.iterfind('portfolios/portfolio')]}
            securities = [resolve(security) for security in root.iterfind('securities/security')]
            security_attrs = _attributes(root, _ATTRIBUTE_TYPE_SECURITY)
            account_attrs = _attributes(root, _ATTRIBUTE_TYPE_ACCOUNT)
            taxonomies, taxonomy_categories, taxonomy_assignments = _taxonomies(root, resolve)

            portfolio = Portfolio(
                accounts=_accounts(accounts, account_attrs, resolve),
                transactions=_transactions(root, accounts, resolve),
                securities=_securities(securities, security_attrs),
                prices=_prices(securities),
                attributes={'accounts': account_attrs, 'securities': security_attrs},
                taxonomies=taxonomies,
                taxonomy_categories=taxonomy_categories,
                taxonomy_assignments=taxonomy_assignments,
            )
        except (FileNotFoundError, InputError):
            raise
        except Exception as e:
            raise InputError('unable to import the Portfolio Performance xml file "' + file.name + '"') from e

        base_currency = root.findtext('baseCurrency')
        if base_currency is None:
            raise InputError('missing baseCurrency property in the Portfolio Performance xml file "' + file.name + '"')
        portfolio.base_currency = base_currency

        return portfolio


def _resolver(root: Element) -> Resolve:
    """XStream writes an object once and refers to it afterwards, either by its id or by the relative path to it."""
    if root.get('id') is not None:
        targets = {element.get('id'): element for element in root.iterfind('.//*[@id]')}
        return lambda element: element if element.get('reference') is None else targets[element.get('reference')]

    children: dict[tuple[Element, str], list[Element]] = {}  # looking them up for every reference takes too long in a long list

    def step(current: Element, name: str) -> Element:
        if name == '..':
            return current.getparent()
        tag, _, position = name.partition('[')
        if (current, tag) not in children:
            children[(current, tag)] = list(current.iterchildren(tag))
        return children[(current, tag)][int(position.rstrip(']') or 1) - 1]

    def resolve(element: Element) -> Element:
        path = element.get('reference')
        if path is None:
            return element
        try:
            target = functools.reduce(step, path.split('/'), element)
            if target.get('reference') is None:
                return target
        except (AttributeError, IndexError, ValueError):
            pass
        raise InputError(f'unable to resolve reference "{path}" in line {element.sourceline}')

    return resolve


def _uuid(element: Element | None, resolve: Resolve) -> str | None:
    return None if element is None else resolve(element).findtext('uuid')


def _attributes(root: Element, target: str) -> dict[str, Attribute]:
    return {
        attribute_type.findtext('id'): Attribute(uuid=attribute_type.findtext('id'), name=attribute_type.findtext('name'),
                                                 converter=attribute_type.findtext('converterClass'), label=attribute_type.findtext('columnLabel'))
        for attribute_type in root.iterfind('settings/attributeTypes/attribute-type')
        if attribute_type.findtext('target') == target and attribute_type.findtext('id') != 'logo'
    }


def _attribute_value(value: Element) -> str | None:
    if value.tag == 'limitPrice':
        return f'{value.findtext("operator")} {value.findtext("value")}'
    if value.tag == 'bookmark':
        fields = {tag: text for tag in ('label', 'pattern') if (text := value.findtext(tag)) is not None}
        return json.dumps(fields) if fields else None
    return str(value.text) if value.text is not None else None


def _fields(element: Element, tags: tuple[str, ...], attributes: dict[str, Attribute]) -> dict[str, Any]:
    values = {key.text: _attribute_value(value) for key, value in element.iterfind('attributes/map/entry')}
    return {tag: element.findtext(tag) for tag in tags} | {uuid: values.get(uuid) for uuid in attributes}


def _entities(rows: dict[str, dict[str, Any]], columns: tuple[str, ...], attributes: dict[str, Attribute]) -> pd.DataFrame:
    df = pd.DataFrame.from_dict(rows, orient='index', columns=[*columns, *attributes]).sort_index().rename(columns=_RENAMED_TAGS)
    df['isRetired'] = df['isRetired'] == 'true'
    for uuid, attribute in attributes.items():
        df[get_converter_column_name(uuid)] = attribute.converter

    return convert_attribute_types(df, attributes)


def _securities(securities: list[Element], attributes: dict[str, Attribute]) -> pd.DataFrame:
    rows = {security.findtext('uuid'): _fields(security, _SECURITY_TAGS, attributes) for security in securities}

    return _entities(rows, _SECURITY_TAGS, attributes).rename_axis('securityId')


def _accounts(accounts: dict[AccountType, list[Element]], attributes: dict[str, Attribute], resolve: Resolve) -> pd.DataFrame:
    rows = {
        account.findtext('uuid'): _fields(account, _ACCOUNT_TAGS, attributes) | {
            'type': account_type.value, 'referenceAccount': _uuid(account.find('referenceAccount'), resolve)}
        for account_type, elements in accounts.items() for account in elements
    }

    return _entities(rows, _ACCOUNT_COLUMNS, attributes).rename_axis('accountId')


def _prices(securities: list[Element]) -> pd.DataFrame:
    ids, counts = [], []
    dates: list[str] = []
    values: list[str] = []
    for security in securities:
        quotes = {price.get('t'): price.get('v') for price in security.iterfind('prices/price')}
        # the latest quote overrides the historical price of the same day, unless it is outdated (like in Portfolio Performance)
        latest = security.find('latest')
        if latest is not None and latest.get('t') >= max(quotes, default=''):
            quotes[latest.get('t')] = latest.get('v')
        ids.append(security.findtext('uuid'))
        counts.append(len(quotes))
        dates.extend(quotes)
        values.extend(quotes.values())

    return pd.DataFrame({'securityId': np.repeat(np.array(ids, dtype=object), counts),
                         'date': pd.to_datetime(dates, format='ISO8601'),
                         'price': np.array(values, dtype='float64') / _SCALE}).set_index(['date', 'securityId'])


def _transaction(transaction: Element, account_id: str, account_type: str, resolve: Resolve) -> dict[str, Any]:
    units = [(unit.get('type'), unit.find('amount'), unit.find('forex')) for unit in transaction.iterfind('units/unit')]
    gross_value, forex = next(((amount, forex) for kind, amount, forex in units if kind == 'GROSS_VALUE'), (None, None))

    transfer_target = None
    if (cross_entry := transaction.find('crossEntry')) is not None:
        cross_entry = resolve(cross_entry)
        if cross_entry.get('class') == 'portfolio-transfer' and resolve(cross_entry.find('transactionFrom')) is transaction:
            transfer_target = _uuid(cross_entry.find('portfolioTo'), resolve)

    return {
        'date': transaction.findtext('date'),
        'accountId': account_id,
        'securityId': _uuid(transaction.find('security'), resolve),
        'accountCurrency': transaction.findtext('currencyCode'),
        'amount': int(transaction.findtext('amount')),
        'shares': int(transaction.findtext('shares')),
        'fees': sum(int(amount.get('amount')) for kind, amount, _ in units if kind == 'FEE'),
        'taxes': sum(int(amount.get('amount')) for kind, amount, _ in units if kind == 'TAX'),
        'grossValue': None if gross_value is None else int(gross_value.get('amount')),
        'forexGrossValue': None if forex is None else int(forex.get('amount')),
        'forexCurrency': None if forex is None else forex.get('currency'),
        'uuid': transaction.findtext('uuid'),
        'type': transaction.findtext('type'),
        'accountType': account_type,
        'transferTargetAccount': transfer_target,
    }


def _transactions(root: Element, accounts: dict[AccountType, list[Element]], resolve: Resolve) -> pd.DataFrame:
    owners = {resolve(transaction): (account.findtext('uuid'), account_type.value)
              for account_type, elements in accounts.items() for account in elements for transaction in account.iterfind('transactions/*')}
    # in the order their elements end in the file, as the later sorting by date keeps no order among equal dates
    rows = [_transaction(transaction, *owners[transaction], resolve)
            for section in root.iterchildren('accounts', 'portfolios')
            for _, transaction in ET.iterwalk(section, events=('end',), tag=_TRANSACTION_TAGS) if transaction in owners]

    numeric = ['amount', 'shares', 'fees', 'taxes', 'grossValue', 'forexGrossValue']
    df = pd.DataFrame(rows, columns=['date', 'accountId', 'securityId', 'grossValue', *_TRANSACTION_COLUMNS]).astype(dict.fromkeys(numeric, 'float64'))
    df['date'] = pd.to_datetime(df['date'], format='ISO8601')

    # a securities account books in the currency of the security, the bank's rate is kept for the cost basis
    is_securities_account = df['accountType'] == AccountType.SECURITIES.value
    forex_rate = (df['forexGrossValue'] / df['grossValue']).where(is_securities_account & (df['grossValue'] != 0))
    factor = forex_rate.fillna(1.0)
    sign = np.where(df['type'].isin(enum_list_to_values(_NEGATIVE_DEPOSIT_ACCOUNT_TRANSACTION_TYPES)), -1, 1)

    df['currency'] = df['forexCurrency'].where(is_securities_account & df['forexCurrency'].notna(), df['accountCurrency'])
    df['amount'] = sign * (df['amount'] - df['fees'].where(is_securities_account, 0.0)) * factor / _CENTS_PER_EURO
    df['exchangeRate'] = 1 / forex_rate
    df['fees'] = df['fees'] * factor / _CENTS_PER_EURO
    df['taxes'] = df['taxes'] * factor / _CENTS_PER_EURO
    df['forexGrossValue'] /= _CENTS_PER_EURO
    df['shares'] /= _SCALE

    return df.set_index(['date', 'accountId', 'securityId'])[list(_TRANSACTION_COLUMNS)]


def _categories(category: Element, parent: str | None = None) -> Iterator[tuple[Element, str | None]]:
    yield category, parent
    for child in category.iterfind('children/classification'):
        yield from _categories(child, category.findtext('id'))


def _taxonomies(root: Element, resolve: Resolve) -> tuple[dict[str, Taxonomy], pd.DataFrame, pd.DataFrame]:
    taxonomies, categories, assignments = {}, [], []
    for taxonomy in root.iterfind('taxonomies/taxonomy'):
        name = taxonomy.findtext('name')
        taxonomies[taxonomy.findtext('id')] = Taxonomy(uuid=taxonomy.findtext('id'), name=name)

        for category, parent in _categories(taxonomy.find('root')):
            category_id, category_name = category.findtext('id'), category.findtext('name')
            categories.append((category_id, name, parent, category_name, int(category.findtext('weight')), int(category.findtext('rank'))))
            for assignment in category.iterfind('assignments/assignment'):
                vehicle = assignment.find('investmentVehicle')
                assignments.append((name, _uuid(vehicle, resolve), vehicle.get('class'), category_name,
                                    int(assignment.findtext('weight')), category_id))

    return (taxonomies,
            pd.DataFrame(categories, columns=['categoryId', 'taxonomyName', 'parent', 'name', 'weight', 'rank']).set_index('categoryId'),
            pd.DataFrame(assignments, columns=['taxonomyName', 'itemId', 'itemType', 'categoryName', 'weight', 'categoryId']))
