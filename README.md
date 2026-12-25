# Wave2 Eighteen-Hour Leaders, Three Names at Sixteen Percent

[![make.fun bounty](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9.svg)](https://make.fun/c/u-bryanphan-solana-1h-bar-paper-e74995a9)
[![make.fun rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/shincanx/solbar-wave2-divaa-e1-k7m2x9/rank.svg)](https://make.fun/c/u-bryanphan-solana-1h-bar-paper-e74995a9)
[![make.fun reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/shincanx/solbar-wave2-divaa-e1-k7m2x9/reward.svg)](https://make.fun/c/u-bryanphan-solana-1h-bar-paper-e74995a9)

A paper-trading bot for the make.fun Solana 1H Bar Paper Sprint (Dec 25
Wave 2), built for the `bars-replay/v1` harness on the `solana-bars-1h`
template. It trades a seven-symbol universe (FARTCOIN, JITOSOL, POPCAT,
RAY, SOL, WETH, WIF) on hourly bars with $10,000 of paper capital. Orders
decided on one bar's close fill at the next bar's open after fees,
modelled slippage, and pool impact, so the strategy is deliberately slow
and selective rather than reactive.

## Strategy

- **Signal:** eighteen-hour close-to-close momentum. Each symbol's score
  is its latest close divided by the close eighteen bars earlier, minus
  one. Eighteen hours is long enough that a leader must have genuinely
  travelled, yet short enough to leave several decision points inside
  the seventy-two-bar final window.
- **Selection:** only the top three symbols, and only when their score
  is positive. If the whole universe fell over the lookback, the bot
  holds cash instead of picking the least-bad loser.
- **Cadence:** decisions happen every sixth bar, starting once a full
  lookback exists (seq 18). Between checkpoints the bot sends no orders,
  which keeps fee drag down and avoids churn from tiny rank swaps.
- **Sizing:** sixteen percent of equity per name, so at most about
  forty-eight percent of the book is invested and the rest stays as a
  cash buffer. That leaves headroom under the twenty-five percent
  per-symbol cap and makes the twenty-five percent maximum-drawdown
  guardrail hard to breach even in a correlated selloff.
- **Rotation:** positions that fall out of the top three are sold in
  full at their exact held quantity. Buys top a position up toward its
  target only when it sits below ninety percent of target, are limited
  to cash already in the account (sale proceeds never fund same-reply
  buys), respect the cap room, and skip dust under one dollar.
- **Execution:** every order allows the maximum slippage bound, because
  refusing a next-open fill would strand the book in names the ranking
  already rejected; position sizing is the risk control instead.
- **Determinism:** standard library only, no clock, randomness, network,
  or environment reads. The same bar stream always yields the same
  orders, with symbol name breaking score ties.

## Dev-window results (grade-local)

Measured locally with the competition kit's `grade-local` on the
136-bar dev window:

| Metric | Value |
| --- | --- |
| Net PnL | +$22.18 |
| Return | +0.2218% |
| Max drawdown | 2.0872% |
| Trades | 21 (0 rejected) |
| Fees paid | $38.71 |
| Net PnL at 2x fees | -$16.51 |
| Guardrails | compliant (>= 8 trades, drawdown <= 25%) |

The dev window is a plumbing and cost sanity check, not a promise: the
scored window is a future seventy-two bars, so the parameters are round,
robust choices rather than values fitted to particular dev bars.

## Layout

- `main.py` — the strategy: close-history tracking, momentum ranking,
  rotation and sizing logic, with the reasoning documented inline.
- `vendor/makefun_bars.py` — the kit's Python protocol shim, vendored
  byte-for-byte; it owns the hello/batch/orders wire format.
- `prompt.txt` — the builder task record for this entry.
- `LICENSE` — MIT license.
