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

from collections.abc import Callable
from typing import cast

import pandas as pd
from pandera.errors import SchemaError
from pandera.typing import DataFrame

from .schemas import AccountType, TransactionSchema, AccountSchema, SecuritySchema, SecurityPriceSchema, ExchangeRateSchema, \
    Security, Attribute, Taxonomy
from ..exceptions import InputError


class Portfolio:  # pylint: disable=too-many-instance-attributes
    _accounts: DataFrame[AccountSchema] = AccountSchema.empty()
    _securities: DataFrame[SecuritySchema] = SecuritySchema.empty()
    _transactions: DataFrame[TransactionSchema] = TransactionSchema.empty()
    _prices: DataFrame[SecurityPriceSchema] = SecurityPriceSchema.empty()
    _attributes: dict[str, dict[str, Attribute]] = {}
    _taxonomies: dict[str, Taxonomy] = {}
    _taxonomy_categories: pd.DataFrame = pd.DataFrame()  # indexed by categoryId: taxonomyName, parent, name, weight, rank
    _taxonomy_assignments: pd.DataFrame = pd.DataFrame()
    _exchange_rates: DataFrame[ExchangeRateSchema] = ExchangeRateSchema.empty()
    _load_exchange_rates: Callable[[], pd.DataFrame] | None = None
    base_currency: str = ''

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
            self,
            accounts: DataFrame[AccountSchema] | None = None,
            transactions: DataFrame[TransactionSchema] | None = None,
            securities: DataFrame[SecuritySchema] | None = None,
            prices: DataFrame[SecurityPriceSchema] | None = None,
            attributes: dict[str, dict[str, Attribute]] | None = None,
            taxonomies: dict[str, Taxonomy] | None = None,
            taxonomy_assignments: pd.DataFrame | None = None,
            taxonomy_categories: pd.DataFrame | None = None
    ):
        if accounts is not None:
            try:
                self._accounts = AccountSchema.validate(accounts)
            except SchemaError as e:
                raise InputError(f'accounts schema invalid: {e}') from e

        if securities is not None:
            try:
                self._securities = SecuritySchema.validate(securities)
            except SchemaError as e:
                raise InputError(f'securities schema invalid: {e}') from e

        if transactions is not None:
            try:
                self._transactions = TransactionSchema.validate(transactions)
            except SchemaError as e:
                raise InputError(f'transactions schema invalid: {e}') from e
        # the portfolio never changes, so these are split off once
        self._securities_account_transactions = self._transactions_of(AccountType.SECURITIES)
        self._deposit_account_transactions = self._transactions_of(AccountType.DEPOSIT)

        if prices is not None:
            try:
                self._prices = SecurityPriceSchema.validate(prices)
            except SchemaError as e:
                raise InputError(f'security prices schema invalid: {e}') from e

        self._attributes = attributes if attributes is not None else {}
        self._taxonomies = taxonomies if taxonomies is not None else {}
        self._taxonomy_assignments = taxonomy_assignments if taxonomy_assignments is not None else pd.DataFrame()
        self._taxonomy_categories = taxonomy_categories if taxonomy_categories is not None else pd.DataFrame()

    def _accounts_of(self, account_type: AccountType) -> DataFrame[AccountSchema]:
        return cast(DataFrame[AccountSchema], self._accounts[self._accounts['type'] == account_type.value])

    @property
    def securities_accounts(self) -> DataFrame[AccountSchema]:
        return self._accounts_of(AccountType.SECURITIES)

    @property
    def deposit_accounts(self) -> DataFrame[AccountSchema]:
        return self._accounts_of(AccountType.DEPOSIT)

    def _transactions_of(self, account_type: AccountType) -> DataFrame[TransactionSchema]:
        # stable, as transactions of the same time are taken in the order of the list of their account by Portfolio Performance
        # (name.abuchen.portfolio.snapshot.security.CalculationLineItemComparator in its source, re-check it from time to time)
        transactions = self._transactions[self._transactions['accountType'] == account_type.value]
        return cast(DataFrame[TransactionSchema], transactions.sort_values(by=['date'], kind='stable'))

    @property
    def exchange_rates(self) -> DataFrame[ExchangeRateSchema]:
        if self._load_exchange_rates is not None:
            self.exchange_rates = self._load_exchange_rates()
            self._load_exchange_rates = None
        return self._exchange_rates

    @exchange_rates.setter
    def exchange_rates(self, exchange_rates: pd.DataFrame) -> None:
        self._exchange_rates = ExchangeRateSchema.validate(exchange_rates)

    def defer_exchange_rates(self, load: Callable[[], pd.DataFrame]) -> None:
        """Loads the exchange rates only once they are needed."""
        self._load_exchange_rates = load

    @property
    def securities_account_transactions(self) -> DataFrame[TransactionSchema]:
        return cast(DataFrame[TransactionSchema], self._securities_account_transactions.copy())

    @property
    def deposit_account_transactions(self) -> DataFrame[TransactionSchema]:
        return cast(DataFrame[TransactionSchema], self._deposit_account_transactions.copy())

    @property
    def securities(self) -> DataFrame[SecuritySchema]:
        return self._securities

    @property
    def prices(self) -> DataFrame[SecurityPriceSchema]:
        return self._prices

    @property
    def all_attributes(self) -> dict[str, str]:
        return {uuid: attr.name for attributes in self._attributes.values() for uuid, attr in attributes.items()}

    @property
    def security_attributes(self) -> dict[str, Attribute]:
        return self._attributes.get('securities', {})

    @property
    def account_attributes(self) -> dict[str, Attribute]:
        return self._attributes.get('accounts', {})

    @property
    def taxonomies(self) -> dict[str, Taxonomy]:
        return self._taxonomies

    @property
    def taxonomy_assignments(self) -> pd.DataFrame:
        return self._taxonomy_assignments

    @property
    def taxonomy_categories(self) -> pd.DataFrame:
        return self._taxonomy_categories


def resolve_security(portfolio: Portfolio, security: str) -> str:
    if security in portfolio.securities.index:
        return security

    for column, label in (('isin', 'ISIN'), ('wkn', 'WKN')):
        matches = portfolio.securities.index[portfolio.securities[column] == security]
        if len(matches) > 1:
            raise InputError(f"{label} '{security}' matches multiple securities: {list(matches)}")
        if len(matches) == 1:
            return str(matches[0])

    raise InputError(f"Security '{security}' not found by ID, ISIN or WKN")


def get_security_by_id(portfolio: Portfolio, security_id: str) -> Security:
    if security_id not in portfolio.securities.index:
        raise InputError(f"Security '{security_id}' not found in portfolio")

    security_data = portfolio.securities.reset_index().set_index('securityId', drop=False).loc[security_id].to_dict()
    # Replace NaN with None for optional fields
    security_data = {k: (None if pd.isna(v) else v) for k, v in security_data.items()}
    return Security(**security_data)
