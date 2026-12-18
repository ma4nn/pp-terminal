# Contributing to pp-terminal

Thanks for your interest in improving _pp-terminal_! It is maintained in spare time, so the following rules keep
reviews short and get your changes merged quickly.

## Before You Start

- **Bug fixes** are always welcome, just open a pull request.
- **New features need an issue first.** Please describe what you need and wait for feedback before implementing it.
  Every feature has to be maintained afterwards, so pull requests for features that were not agreed on are usually closed.
- **Scope**: _pp-terminal_ adds analyses that [Portfolio Performance](https://www.portfolio-performance.info/) itself
  does not offer (e.g. tax simulations, sell planning, validation). Features that only expose data Portfolio Performance
  already shows or exports are out of scope.
- If your command is rather specific to your own use case, consider shipping it as a
  [plugin](README.md#create-your-own-command-️) instead. This needs no change in this repository.

## Pull Requests

- **One feature or fix per pull request**, based on the current `master`. The smaller the change, the faster the review.
- **No stacked pull requests**: do not open a pull request that contains the commits of another open one. Wait until
  the first one is merged, then rebase.
- For a larger change, open a draft pull request early to get feedback on the approach.
- Add tests for your change. New features are implemented as a command first (CLI), the MCP server only wraps it.
- `make` must pass (pylint 10/10, bandit, mypy and the tests).
- Never commit private data: use the [kommer sample](tests/fixtures/kommer.toml) or obviously made-up values in tests.

## Use of AI

AI tools are fine for writing code. But you have to understand your change and be able to explain it in your own words,
both in the pull request description and in the discussion. Pull requests that look generated without such a review are
closed.

## Development Setup

1. Fork and clone this repository
2. Run `make`
3. Verify build with `uv run pp-terminal --version`
4. Create a new branch based on `master`: `git checkout master && git pull && git checkout -b your-patch`
5. Implement your changes in this new branch
6. Run `make` to verify everything is fine
7. Submit a [Pull Request](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/about-pull-requests)
