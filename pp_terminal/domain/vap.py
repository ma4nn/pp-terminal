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

from datetime import datetime
import logging

import pandas as pd
import numpy as np
from pandera.typing import DataFrame

from pp_terminal.data.filters import filter_by_type, filter_later_than, drop_empty_values
from pp_terminal.domain.cost_basis import get_remaining_lots_after_fifo_matching
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import TransactionType, Percent, Money, VapResultSchema

log = logging.getLogger(__name__)

# Basiszinssatz (base interest rate) by year for German tax calculations
# @link https://www.bundesbank.de/de/statistiken/geld-und-kapitalmaerkte/zinssaetze-und-renditen/basiszinssatz
_BASE_RATE_BY_YEAR: dict[int, Percent] = {
    2018: 0.87,
    2019: 0.52,
    2020: 0.07,
    2021: -0.45,
    2022: -0.05,
    2023: 2.55,
    2024: 2.29,
    2025: 2.53,
    2026: 3.2,
}

_SUSPICIOUSLY_SHORT_TIME_BETWEEN_PAYOUTS = pd.Timedelta(days=3)


def get_base_rate_for_year(year: int, fallback: Percent = 3.2) -> Percent:
    return _BASE_RATE_BY_YEAR.get(year, fallback)


def vap_period_snapshots(portfolio: Portfolio, year: int) -> tuple[PortfolioSnapshot, PortfolioSnapshot]:
    # §18 (1) InvStG asks for the first redemption price of the year, usually the one of its first weekday
    first_trading_day = pd.offsets.BDay().rollforward(datetime(year, 1, 2)).to_pydatetime()
    return PortfolioSnapshot(portfolio, first_trading_day), PortfolioSnapshot(portfolio, datetime(year, 12, 31))


def _calculate_distributions_per_share(snapshot_end: PortfolioSnapshot) -> pd.Series:
    securities = snapshot_end.portfolio.securities
    dividends = snapshot_end.deposit_account_transactions.pipe(filter_by_type, transaction_types=TransactionType.DIVIDENDS)
    dividends = dividends[dividends.index.get_level_values('date').year == snapshot_end.date.year]
    dividends = dividends.reset_index()

    def names_of(security_ids: pd.Series) -> str:
        return ', '.join(securities['name'].reindex(security_ids.unique()).dropna())

    without_shares = dividends['shares'] <= 0
    # the amount is then in the account currency and cannot be deducted from a base yield in the security currency
    without_exchange_rate = dividends['currency'] != dividends['securityId'].map(securities['currency'])
    for missing, without in (('a share count', without_shares), ('an exchange rate', without_exchange_rate)):
        if without.any():
            log.warning(
                'Ignoring distributions without %s for the Vorabpauschale %d of %s — add it to the dividend in Portfolio Performance',
                missing, snapshot_end.date.year, names_of(dividends.loc[without, 'securityId'])
            )
    dividends = dividends[~(without_shares | without_exchange_rate)]

    # Portfolio Performance cannot create a deposit account without a currency
    is_forex = dividends['currency'] != dividends['accountId'].map(snapshot_end.portfolio.deposit_accounts['currency'])
    # PpPortfolioBuilder deducts the fees from every amount; a foreign currency payout's amount is then already
    # the gross value in the security currency, any other is the credited value after taxes and fees
    dividends['gross'] = dividends['amount'] + dividends['fees'] + (dividends['taxes'] + dividends['fees']).where(~is_forex, 0.0)
    # every depot gets its own booking of a payout
    per_payout = dividends.groupby(['securityId', dividends['date'].dt.normalize()])[['gross', 'shares']].sum().reset_index()

    is_shortly_after_previous = per_payout.groupby('securityId')['date'].diff() <= _SUSPICIOUSLY_SHORT_TIME_BETWEEN_PAYOUTS
    if is_shortly_after_previous.any():
        log.warning(
            'Distributions of %s within %d days count as separate payouts for the Vorabpauschale %d — give them the same date in Portfolio Performance if they are the same payout',
            names_of(per_payout.loc[is_shortly_after_previous, 'securityId']), _SUSPICIOUSLY_SHORT_TIME_BETWEEN_PAYOUTS.days, snapshot_end.date.year
        )

    return (per_payout['gross'] / per_payout['shares']).groupby(per_payout['securityId']).sum()


def _calculate_effective_shares(
        snapshot_period_begin: PortfolioSnapshot,
        snapshot_period_end: PortfolioSnapshot
) -> pd.Series:
    # §18 (2) InvStG
    lots = get_remaining_lots_after_fifo_matching(snapshot_period_end.securities_account_transactions).reset_index()
    purchase_dates = lots['date']
    months_held = (snapshot_period_end.date.month - purchase_dates.dt.month + 1) / 12
    lots['shares'] = lots['shares'] * months_held.where(purchase_dates > snapshot_period_begin.date, 1.0)

    # §18 (1) InvStG deducts all distributions of the year, but only those the holder received are booked
    portfolio = snapshot_period_end.portfolio
    held_at_begin = snapshot_period_begin.shares.index.get_level_values('securityId')
    distributing = portfolio.deposit_account_transactions.pipe(filter_by_type, transaction_types=TransactionType.DIVIDENDS).index.get_level_values('securityId')
    without_earlier_distributions = pd.Index(lots['securityId'].unique()).difference(held_at_begin).intersection(distributing)
    if not without_earlier_distributions.empty:
        log.warning(
            'Distributions of %s before the first purchase in %d, if any, are not booked in Portfolio Performance and cannot be deducted — the Vorabpauschale may be too high',
            ', '.join(portfolio.securities['name'].reindex(without_earlier_distributions).dropna()), snapshot_period_end.date.year
        )

    return lots.groupby(['accountId', 'securityId'])['shares'].sum()


# @see https://www.gesetze-im-internet.de/invstg_2018/__18.html
def calculate_vap(  # pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments
        snapshot_period_begin: PortfolioSnapshot,
        snapshot_period_end: PortfolioSnapshot,
        base_rate_percent: Percent,
        tax_rate_percent: Percent,
        exempt_rates: pd.Series | None = None
) -> DataFrame[VapResultSchema]:
    """
    Calculate detailed Vorabpauschale (VAP) for German tax purposes, for the funds given by their exempt rate in percent
    (if omitted, every security is a fund without exemption).

    Returns:
        DataFrame with VAP amounts per security and account.
        Returns empty DataFrame if no VAP can be calculated.

    Reference:
        https://www.gesetze-im-internet.de/invstg_2018/__18.html
    """
    deemed_income_per_share = calculate_deemed_income_per_share(snapshot_period_begin, snapshot_period_end, base_rate_percent)
    effective_shares = _calculate_effective_shares(snapshot_period_begin, snapshot_period_end)
    deemed_income = effective_shares.mul(deemed_income_per_share, level="securityId")
    vap = deemed_income.groupby(['accountId', 'securityId']).sum().fillna(0)

    vap = vap * tax_rate_percent / 100

    if exempt_rates is not None:
        is_fund = vap.index.get_level_values('securityId').isin(exempt_rates.index)
        vap = vap[is_fund].mul(1 - exempt_rates / 100, level='securityId')

    without_begin_price = vap.index.get_level_values('securityId').unique().difference(snapshot_period_begin.latest_prices.index)
    if not without_begin_price.empty:
        log.warning(
            'No price of %s at the beginning of %d, the Vorabpauschale is based on the first price in the year and may be too low — add the earlier prices in Portfolio Performance unless the fund was launched in that year',
            ', '.join(snapshot_period_end.portfolio.securities['name'].reindex(without_begin_price).dropna()), snapshot_period_end.date.year
        )

    if not vap.empty:
        vap = vap.unstack(level='accountId')

    vap = vap.pipe(drop_empty_values)
    if vap.empty:
        return VapResultSchema.empty()

    vap = pd.merge(snapshot_period_end.portfolio.securities[['wkn', 'name', 'currency']], vap, left_index=True, right_index=True, how='right', validate='one_to_one').sort_values(by='name')

    securities_accounts = snapshot_period_end.portfolio.securities_accounts
    result = vap.rename(columns=securities_accounts['name'])

    return VapResultSchema.validate(result)


def apply_allowance_to_vap(vap_result: DataFrame[VapResultSchema], allowance: Money, tax_rate: Percent) -> DataFrame[VapResultSchema]:
    """Offset the summed Vorabpauschale tax with the annual Sparerpauschbetrag.

    The allowance is a portfolio-level deduction on the taxable income (after Teilfreistellung), so it lowers
    the total VAP tax by allowance*rate and is distributed proportionally across the per-account cells.
    """
    if allowance <= 0 or vap_result.empty:
        return vap_result

    account_columns = [col for col in vap_result.columns if col not in ['wkn', 'name', 'currency']]
    total_tax = float(vap_result[account_columns].sum().sum())
    if total_tax <= 0:
        return vap_result

    reduction = min(allowance * tax_rate / 100.0, total_tax)
    factor = (total_tax - reduction) / total_tax
    result = vap_result.copy()
    result[account_columns] = result[account_columns] * factor
    return VapResultSchema.validate(result)


def calculate_vap_by_security(
        portfolio: Portfolio,
        year: int,
        tax_rate_percent: Percent,
        exempt_rates: pd.Series
) -> dict[str, Money] | None:
    """
    Calculate total VAP per security, summed across all securities accounts.

    Returns:
        Dictionary mapping security IDs to total VAP amounts.
        Returns None if VAP cannot be calculated.
    """
    base_rate_percent = get_base_rate_for_year(year)
    snapshot_begin, snapshot_end = vap_period_snapshots(portfolio, year)

    vap_result = calculate_vap(
        snapshot_begin,
        snapshot_end,
        base_rate_percent,
        tax_rate_percent,
        exempt_rates
    )

    if vap_result.empty:
        return None

    account_columns = [col for col in vap_result.columns if col not in ['wkn', 'name', 'currency']]
    if not account_columns:
        return None

    vap_result['total_vap'] = vap_result[account_columns].sum(axis=1)
    result: dict[str, Money] = {str(k): Money(v) for k, v in vap_result['total_vap'].to_dict().items()}
    return result


def calculate_deemed_income_per_share(
        snapshot_period_begin: PortfolioSnapshot,
        snapshot_period_end: PortfolioSnapshot,
        base_rate_percent: Percent
) -> pd.Series:
    # a fund without a price at the beginning of the year starts with its first one in the year
    prices_in_year = snapshot_period_end.prices.pipe(filter_later_than, target_date=snapshot_period_begin.date)
    first_prices_in_year = prices_in_year.sort_index(level='date').groupby('securityId')['price'].first()
    begin_prices = snapshot_period_begin.latest_prices.combine_first(first_prices_in_year)

    outcome = snapshot_period_end.latest_prices.subtract(begin_prices, fill_value=0).clip(lower=0).fillna(0)
    base_yield = begin_prices * 0.7 * max(base_rate_percent, 0) / 100
    distributions = _calculate_distributions_per_share(snapshot_period_end)

    # §18 (1) InvStG: the base yield is capped at the price increase plus distributions, which are then deducted
    return outcome.combine(base_yield.subtract(distributions, fill_value=0), np.minimum).clip(lower=0)


def calculate_vap_by_account(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        portfolio: Portfolio,
        year: int,
        tax_rate_percent: Percent,
        exempt_rates: pd.Series
) -> dict[str, Money] | None:
    """
    Calculate total VAP liability per deposit account.

    Returns:
        Dictionary mapping deposit account IDs to total VAP liability.
        Returns None if VAP cannot be calculated (no securities, no prices, etc.).
    """
    base_rate_percent = get_base_rate_for_year(year)
    snapshot_begin, snapshot_end = vap_period_snapshots(portfolio, year)

    vap_result = calculate_vap(
        snapshot_begin,
        snapshot_end,
        base_rate_percent,
        tax_rate_percent,
        exempt_rates
    )

    if vap_result.empty:
        return None

    account_columns = [col for col in vap_result.columns if col not in ['wkn', 'name', 'currency']]
    if not account_columns:
        return None

    vap_totals_by_securities_account = {}
    for col in account_columns:
        total = vap_result[col].sum()
        if pd.notna(total) and total > 0:
            vap_totals_by_securities_account[col] = total

    if not vap_totals_by_securities_account:
        return None

    # Map securities account names to deposit account IDs via referenceAccount
    securities_accounts = portfolio.securities_accounts
    if securities_accounts.empty or 'referenceAccount' not in securities_accounts.columns:
        log.debug('Cannot map VAP to deposit accounts: no referenceAccount field')
        return None

    name_to_deposit = securities_accounts.set_index('name')['referenceAccount'].to_dict()

    # Aggregate VAP by deposit account
    vap_by_deposit_account: dict[str, Money] = {}
    for securities_account_name, vap_amount in vap_totals_by_securities_account.items():
        deposit_account_id = name_to_deposit.get(securities_account_name)
        if deposit_account_id and pd.notna(deposit_account_id):
            deposit_account_id = str(deposit_account_id)
            vap_by_deposit_account[deposit_account_id] = Money(
                vap_by_deposit_account.get(deposit_account_id, 0) + vap_amount
            )

    return vap_by_deposit_account if vap_by_deposit_account else None


def add_exempt_rates(vap_result: DataFrame[VapResultSchema], exempt_rates: pd.Series) -> DataFrame[VapResultSchema]:
    vap_result.insert(vap_result.columns.get_loc('currency') + 1, 'exemptRate', exempt_rates.reindex(vap_result.index))
    return vap_result


def add_account_balances(
        vap_result: DataFrame[VapResultSchema],
        portfolio: Portfolio,
        snapshot_end: PortfolioSnapshot
) -> DataFrame[VapResultSchema]:
    """
    Add reference account balance row to VAP result for display purposes.

    Returns:
        VAP result with balance row appended at the end.
    """
    securities_accounts = portfolio.securities_accounts
    if securities_accounts.empty or 'referenceAccount' not in securities_accounts:
        return vap_result

    balance_by_account = pd.merge(
        securities_accounts,
        snapshot_end.balances.groupby(['accountId']).sum(),
        left_on='referenceAccount',
        right_index=True,
        how='left',
        validate='many_to_one'
    ).set_index('name')['balance'].dropna().to_dict()

    balance_data = balance_by_account | {'name': 'Related Account Balance', 'currency': portfolio.base_currency}

    vap_result.loc[len(vap_result)] = balance_data
    return VapResultSchema.validate(vap_result)
