# Withdrawal Planning

`simulate pmt` calculates this year's net withdrawal (after German tax) so that the portfolio lasts exactly until the end date
at an assumed real return, and `simulate pmt-outlook` tests how that yearly recomputed withdrawal holds up over random markets.
Both read their defaults from `[commands.simulate.pmt]` in the [configuration file](../README.md#configuration).

The tax assumes that a withdrawal sells the same share of every holding and of the cash, oldest lots first (FIFO), and nets
gains and losses only within a holding. The oldest lots usually carry the highest gains, so the first withdrawals bear more
tax than the average gain of all lots suggests. `simulate share-sell --target-gross` plans the orders of a withdrawal.

## Expected Returns

`simulate pmt` computes one scenario per `returns` entry: a fixed rate, or a per-category table blended over your current
allocation (`"*"` is the default for unlisted categories, holdings without a category count as 0%). `view taxonomies`
shows these returns as `expectedReturn` columns for cross-checking:
```toml
taxonomy = "Asset Allocation"  # the Portfolio Performance taxonomy representing your asset allocation

[commands.simulate.pmt]
# fixed scenarios plus one blended from the allocation; keys are taxonomy category names
returns = [2, 4, 6, { "*" = 4.0, "Eigenkapital" = 5.0, "Fremdkapital" = 1.9 }]
```

## Market Outlook

`simulate pmt-outlook` replays the plan over random markets, all assumed real returns tested against the same market paths
defined by `--expected-return` and `--volatility`: several `--return` are compared with one row each, a single one is shown
over the years instead:
```bash
pp-terminal --file depot.xml simulate pmt-outlook --return 3 --return 4 --expected-return 4.5 --volatility 17 --minimum-net 25000 --end-date 2081-12-31
pp-terminal --file depot.xml simulate pmt-outlook --return 4 --expected-return 4.5 --volatility 17 --minimum-net 25000 --end-date 2081-12-31
```
The model is simplified: one lognormal return distribution for the whole
capital with independent years, a constant tax rate and allowance, and no separate cash buffer.
