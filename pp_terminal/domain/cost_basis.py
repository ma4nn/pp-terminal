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

from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any, cast

import pandas as pd
from pandera.typing import DataFrame

from pp_terminal.domain.filters import filter_by_security, filter_by_type
from pp_terminal.domain.exchange_rates import conversion_factors
from pp_terminal.domain.schemas import SHARE_DECIMALS, ExchangeRateSchema, TransactionType, Money, TransactionSchema, TaxPaidSchema, TaxLotSchema, TaxLotSellSchema, Percent

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SellContext:
    """Parameters describing a simulated sale: the date, price per share, and the applicable tax rules."""
    sell_date: datetime
    sell_price: Money
    tax_rate: Percent
    exempt_rate: Percent = 0.0
    tax_csv_data: DataFrame[TaxPaidSchema] | None = None


def _filter_purchase_transactions(transactions: DataFrame[TransactionSchema]) -> DataFrame[TransactionSchema]:
    valid_purchases = transactions.pipe(filter_by_type, transaction_types=[TransactionType.BUY, TransactionType.DELIVERY_INBOUND]).sort_index(level='date')
    valid_purchases = valid_purchases[valid_purchases['shares'] > 0].copy()

    return TransactionSchema.validate(valid_purchases)


def _transfer_target_account(transfer_out_row: pd.Series) -> str | None:
    """Destination account of a depot transfer, from Portfolio Performance's cross-entry link."""
    account_id = transfer_out_row.get('transferTargetAccount')
    if account_id is None or pd.isna(account_id) or not str(account_id).strip():
        return None

    return str(account_id)


def _consume_lots_fifo(
        remaining_lots: list[dict[str, Any]],
        account_id: str,
        security_id: str,
        shares_to_match: float,
        target_account: str | None,
) -> tuple[float, list[dict[str, Any]]]:
    transferred_lots: list[dict[str, Any]] = []
    tolerance = shares_to_match * 1e-12  # floats do not hold all decimals of a position of millions of shares
    for lot in remaining_lots:
        if shares_to_match <= 0:
            break
        if lot['accountId'] != account_id or lot['securityId'] != security_id:
            continue
        lot_shares = lot['shares']
        if abs(shares_to_match - lot_shares) <= tolerance:
            shares_to_match = lot_shares
        shares_from_lot = min(shares_to_match, lot_shares)
        # rounded as Portfolio Performance stores shares, so that no residue of the floats adds up
        new_shares = round(lot_shares - shares_from_lot, SHARE_DECIMALS)
        shares_to_match = round(shares_to_match - shares_from_lot, SHARE_DECIMALS)

        if target_account and lot_shares > 0:
            # costBasis is left un-prorated here (still the source lot's full amount); every consumer
            # recomputes it from purchasePrice * shares + fees before reading it (see _calculate_cost_basis)
            transferred_lots.append({
                **lot,
                'accountId': target_account,
                'shares': shares_from_lot,
                'fees': lot['fees'] * (shares_from_lot / lot_shares),
            })

        if lot_shares > 0:
            lot['fees'] = lot['fees'] * (new_shares / lot_shares)
        lot['shares'] = new_shares

    return shares_to_match, transferred_lots


def get_remaining_lots_after_fifo_matching(transactions: DataFrame[TransactionSchema]) -> DataFrame[TaxLotSchema]:
    """
    Match all sell transactions to purchase lots using FIFO and return remaining lots.

    Returns:
        DataFrame of remaining lots after sales are matched.
        Each lot's 'shares' field represents remaining quantity.
        Exhausted lots (shares = 0) are removed.

    Implementation Note:
        FIFO matching is inherently sequential (each sale consumes lots in order,
        affecting state for the next sale). While the function accepts/returns DataFrames
        for schema validation and interface consistency, internally we use list of dicts
        for ~10x faster mutation during the matching algorithm. DataFrame .loc[] access
        has significant overhead that doesn't add value for sequential state updates.

        Depot transfers (TRANSFER_OUT → TRANSFER_IN pairs, as recorded by Portfolio
        Performance's "Wertpapierübertrag" feature) are handled by moving FIFO lots from the
        source account to the destination account while preserving the original acquisition
        cost. The destination is taken from the authoritative cross-entry link that Portfolio
        Performance stores for each transfer (TransactionSchema.transferTargetAccount).
    """
    lots = _filter_purchase_transactions(transactions)
    lots['purchasePrice'] = lots['amount'].abs() / lots['shares']  # save actual market price per share
    lots = lots.rename(columns={'amount': 'costBasis'})

    outgoing = transactions.pipe(filter_by_type, transaction_types=[TransactionType.SELL, TransactionType.DELIVERY_OUTBOUND, TransactionType.TRANSFER_OUT])
    # at the same time transfers come before sales, as in Portfolio Performance (CalculationLineItemComparator)
    outgoing = outgoing.sort_values('type', key=lambda kind: kind != TransactionType.TRANSFER_OUT.name, kind='stable').sort_values('date', kind='stable')
    if outgoing.empty:
        return TaxLotSchema.validate(lots)

    remaining_lots = lots.reset_index().to_dict('records')

    for (txn_date, account_id, security_id), row in outgoing.iterrows():
        shares_to_sell = float(row['shares'])
        target_account = None

        if row['type'] == TransactionType.TRANSFER_OUT.name:
            target_account = _transfer_target_account(row)
            if target_account is None:
                # no cross-entry link (corrupt data): keep the lots in the source account so security-level
                # cost basis stays correct — only account attribution is stale
                log.warning('TRANSFER_OUT of %.4f shares of %s on %s has no linked destination account — keeping lots in the source account', shares_to_sell, security_id, txn_date)
                continue

        # compared by day, as the time of day is often missing on one of the bookings
        next_day = txn_date.normalize() + pd.Timedelta(days=1)
        purchased_lots = [lot for lot in remaining_lots if lot['date'] < next_day]
        unmatched, transferred_lots = _consume_lots_fifo(purchased_lots, account_id, security_id, shares_to_sell, target_account)
        if transferred_lots:
            remaining_lots.extend(transferred_lots)
            # transferred lots keep their original purchase date, so restore acquisition-date
            # order for FIFO matching of subsequent sells in the destination account
            remaining_lots.sort(key=lambda lot: lot['date'])

        if unmatched > 0.0001:  # Allow small floating point errors
            log.warning(
                'Sale/transfer of %.8f shares for security %s on %s in account %s could not be fully matched to earlier purchase lots,'
                ' results for this security may be off by up to that many shares'
                ' — add the missing purchase or inbound delivery, or correct its date, in Portfolio Performance',
                unmatched, security_id, txn_date.date(), account_id
            )

    remaining_lots = [lot for lot in remaining_lots if lot['shares'] > 0]
    if not remaining_lots:
        return TaxLotSchema.empty()

    return TaxLotSchema.validate(pd.DataFrame(remaining_lots).set_index(['date', 'accountId', 'securityId']))


def _calculate_cost_basis(df: DataFrame[TaxLotSchema]) -> DataFrame[TaxLotSchema]:
    df = df.copy()
    df['costBasis'] = df['purchasePrice'] * df['shares'] + df['fees']
    return TaxLotSchema.validate(df)


def _order_keys(df: pd.DataFrame) -> list[Any]:
    return [df[key] if key in df.columns else df.index.get_level_values(key) for key in ('accountId', 'securityId')]


def _apply_tax(df: DataFrame[TaxLotSellSchema]) -> DataFrame[TaxLotSellSchema]:
    df['totalTax'] = df['taxableGain'] * (df['taxRate'] / 100.0)
    df['netProceeds'] = df['grossProceeds'] - df['totalTax']
    return df


def _compute_sell_metrics(df: DataFrame[TaxLotSellSchema]) -> DataFrame[TaxLotSellSchema]:
    df['costBasis'] = df['purchasePrice'] * df['shares'] + df['fees']
    df['grossProceeds'] = df['shares'] * df['salePrice']
    df['capitalGain'] = df['grossProceeds'] - df['costBasis']

    df['taxableGain'] = signed_taxable_gain(df).clip(lower=0)
    return _apply_tax(df)


def signed_taxable_gain(df: pd.DataFrame) -> pd.Series:
    """Taxable gain of each lot before netting, negative for a lot realizing a loss."""
    return (df['capitalGain'] - df['deemedIncome']) * (1 - df['exemptRate'] / 100)


def _net_taxable_gain_per_order(df: DataFrame[TaxLotSellSchema]) -> DataFrame[TaxLotSellSchema]:
    """The bank taxes the gain of a whole sale order, so losing lots offset the gaining lots of the same security
    and account; the order's taxable gain is attributed to its gaining lots in proportion to their gains."""
    lot_gain = signed_taxable_gain(df)
    order = _order_keys(df)
    order_gain = lot_gain.groupby(order).transform('sum').clip(lower=0)
    gaining = lot_gain.clip(lower=0)
    gaining_total = gaining.groupby(order).transform('sum')
    df['taxableGain'] = (gaining / gaining_total.where(gaining_total > 0) * order_gain).fillna(0.0)
    return _apply_tax(df)


def calculate_prepaid_tax_per_lot(
    lots: DataFrame[TaxLotSchema],
    current_date: datetime,
    tax_csv_data: DataFrame[TaxPaidSchema] | None
) -> pd.Series:
    """
    Calculate prepaid deemed income base per lot (e.g. Vorabpauschale deemed income).

    Args:
        lots: Current FIFO lots DataFrame (after matching sales)
        current_date: Evaluation date (for year range calculation)
        tax_csv_data: CSV data with deemed income base per share, indexed by (year, security_id)

    Returns:
        Series of prepaid deemed income base amounts, indexed to match the input lots dataframe.
    """
    if lots.empty or tax_csv_data is None or tax_csv_data.empty:
        return pd.Series(0.0, index=lots.index)

    # Track each lot by position: depot transfers can leave two lots sharing one
    # (date, accountId, securityId) key, so that key is not a safe per-lot identity
    lots_with_years = lots.copy().reset_index()
    lots_with_years['lotId'] = range(len(lots_with_years))
    lots_with_years['first_year'] = lots_with_years['date'].dt.year
    lots_with_years['last_year'] = current_date.year - 1

    # Filter out current year purchases (no prepaid deemed income yet)
    lots_with_years = lots_with_years[lots_with_years['last_year'] >= lots_with_years['first_year']]

    if lots_with_years.empty:
        return pd.Series(0.0, index=lots.index)

    # Create year range for each lot
    lots_with_years['year_range'] = lots_with_years.apply(
        lambda row: list(range(row['first_year'], row['last_year'] + 1)),
        axis=1
    )

    # Explode into lot-year pairs
    lot_years = lots_with_years.explode('year_range').rename(columns={'year_range': 'year'})

    # Calculate month_factor (prorate for purchase year)
    lot_years['month_factor'] = 1.0
    is_first_year = lot_years['year'] == lot_years['first_year']
    lot_years.loc[is_first_year, 'month_factor'] = (
        (13 - lot_years.loc[is_first_year, 'date'].dt.month) / 12.0
    )

    tax_csv_data = tax_csv_data.reset_index().rename(columns={'security_id': 'securityId'})
    lot_years = lot_years.merge(
        tax_csv_data,
        on=['year', 'securityId'],
        how='inner'
    )

    if lot_years.empty:
        return pd.Series(0.0, index=lots.index)

    lot_years['deemed_income_total'] = (
        lot_years['shares'] * lot_years['deemed_income'] * lot_years['month_factor']
    )

    # Group by the positional lot id (not the non-unique index key) to sum deemed income across all years
    per_lot_deemed_income = lot_years.groupby('lotId')['deemed_income_total'].sum()

    # Realign to the original lots positionally, filling lots without deemed income with 0
    aligned = per_lot_deemed_income.reindex(range(len(lots)), fill_value=0.0)
    return pd.Series(aligned.to_numpy(), index=lots.index)


def enrich_fifo_lots(transactions: DataFrame[TransactionSchema], ctx: SellContext) -> DataFrame[TaxLotSellSchema]:
    """Compute all sell metrics for remaining FIFO lots assuming full lot sale."""
    df = get_remaining_lots_after_fifo_matching(transactions)
    if df.empty:
        return TaxLotSellSchema.empty()

    df['salePrice'] = ctx.sell_price
    df['taxRate'] = ctx.tax_rate
    df['exemptRate'] = ctx.exempt_rate
    df['deemedIncome'] = calculate_prepaid_tax_per_lot(df, ctx.sell_date, ctx.tax_csv_data).values

    df['feePerShare'] = df['fees'] / df['shares']
    df['deemedIncomePerShare'] = df['deemedIncome'] / df['shares']

    return _compute_sell_metrics(df)


def lots_to_currency(lots: DataFrame[TaxLotSellSchema], exchange_rates: DataFrame[ExchangeRateSchema], currency: str, sell_date: datetime) -> DataFrame[TaxLotSellSchema]:
    """Converts the purchase of each lot with the exchange rate the bank booked or else the one of its day, and the sale
    with the one of the sell date, so the capital gain includes the currency gain; a lot without an exchange rate keeps its currency."""
    booked = lots.reindex(columns=['exchangeRate', 'accountCurrency'])
    purchase = booked['exchangeRate'].where(booked['accountCurrency'] == currency).fillna(
        conversion_factors(exchange_rates, currency, lots['currency'], lots.index.get_level_values('date')))
    sale = conversion_factors(exchange_rates, currency, lots['currency'], sell_date)
    is_convertible = purchase.notna() & sale.notna()
    purchase, sale = purchase.where(is_convertible, 1.0), sale.where(is_convertible, 1.0)

    df = lots.copy()
    df[['purchasePrice', 'fees', 'feePerShare']] = df[['purchasePrice', 'fees', 'feePerShare']].mul(purchase, axis=0)
    df['salePrice'] = df['salePrice'] * sale  # the deemed income is taken as given, the bank states it in the base currency
    df['currency'] = df['currency'].where(~is_convertible, currency)

    return _compute_sell_metrics(df)


def enrich_fifo_lots_per_security(transactions: DataFrame[TransactionSchema], contexts: dict[str, SellContext]) -> DataFrame[TaxLotSellSchema]:
    """Enrich the FIFO lots of several securities at once. The transactions are deliberately not filtered by
    account, so a depot transfer can relocate its lots into the destination account."""
    enriched = [lots for lots in (
        enrich_fifo_lots(transactions.pipe(filter_by_security, security_id=security_id), ctx)
        for security_id, ctx in contexts.items()
    ) if not lots.empty]

    return cast(DataFrame[TaxLotSellSchema], pd.concat(enriched)) if enriched else TaxLotSellSchema.empty()


def finalize_sell_lots(lots: pd.DataFrame) -> DataFrame[TaxLotSellSchema]:
    """Recalculate sell metrics for the lots actually sold, netting gains and losses within each sale order."""
    df = lots.copy()
    df['fees'] = df['feePerShare'] * df['shares']
    df['deemedIncome'] = df['deemedIncomePerShare'] * df['shares']
    return _net_taxable_gain_per_order(_compute_sell_metrics(df))


def summarize_lots_by_security(transactions: DataFrame[TransactionSchema]) -> pd.DataFrame:
    """The cost basis and the oldest purchase of the currently held shares of each security, with a single FIFO matching for all of them."""
    lots = _calculate_cost_basis(get_remaining_lots_after_fifo_matching(transactions)).reset_index()

    return lots.groupby('securityId').agg(costBasis=('costBasis', 'sum'), oldestPurchaseDate=('date', 'min'))


def calculate_cost_basis_by_security(transactions: DataFrame[TransactionSchema]) -> pd.Series:
    return summarize_lots_by_security(transactions)['costBasis']
