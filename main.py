"""Wave2 Eighteen-Hour Leaders, Three Names at Sixteen Percent.

This bot speaks the bars-replay protocol through the vendored shim.  The
hello message names the seven-symbol universe, each symbol's price scale,
the starting quote capital, and the harness caps; every batch then carries
one hourly bar per symbol together with the account snapshot that already
reflects earlier fills.  Orders returned for a batch are decided on that
bar's close and, by the harness rules, fill at the next bar's open after
fees, modelled slippage, and pool impact.  That one-bar delay is why this
strategy never tries to react to intrabar noise: it only looks at closes,
waits for a full eighteen-hour lookback, and then rebalances on a calm
six-bar cadence instead of chasing every hourly wiggle.

Why eighteen hours?  On a one-hour timeframe for Solana-ecosystem names,
a much shorter window mostly measures the last liquidation cascade, while
a multi-day window in a seventy-two-bar final window would spend most of
the contest still warming up.  Eighteen closes back is long enough that a
name must have travelled, not merely twitched, yet short enough that the
first decision arrives at seq 18 and roughly nine more decision points
fit inside the final three days.  The dev window has no warmup, so the
same patience also applies there: the bot sits in cash for the first
eighteen bars rather than inventing a signal from a partial history.

Why only three names, and only when their eighteen-hour return is
positive?  The universe mixes majors such as SOL and WETH with far jumpier
memecoin-style names.  Holding all seven would dilute whatever leadership
exists and would pay the ten-basis-point fee plus slippage on names that
are merely drifting.  Ranking the whole universe and keeping the top
three positive scores concentrates the book on demonstrated strength
while the positivity filter gives an absolute, not merely relative,
reason to be invested at all: if every name fell over eighteen hours,
the correct position is cash, and the bot sells out and waits for the
next six-bar checkpoint.  Ties are broken by symbol name so two runs of
the same batch stream produce byte-identical orders.

Why sixteen percent of equity per name?  Three names at sixteen percent
deploy at most forty-eight percent of equity, leaving a majority cash
buffer.  That buffer matters for three reasons.  First, the harness cap
is twenty-five percent per symbol, so sixteen leaves headroom for a
winner to appreciate between rebalances without the position itself
becoming a cap violation.  Second, the guardrails demand at least eight
trades and a maximum drawdown no worse than twenty-five percent; a
half-invested book makes the drawdown guardrail very hard to breach
even if all three leaders reverse together, which in a correlated
Solana selloff they plausibly would.  Third, fees and pool impact are
charged per order, so modest notionals keep the cost drag small relative
to the move being harvested; the cost-sensitivity check at double fees
should therefore stay close to the base result rather than flipping it.

Why rebalance only every sixth bar?  Hourly re-ranking would churn the
book whenever two names swapped places by a few basis points, paying
fees each time for no information.  Six hours is a quarter of the
lookback window: long enough for leadership to actually change, short
enough to exit a name whose eighteen-hour score has rolled over before
a full day of damage.  Between checkpoints the bot returns no orders at
all, which also keeps the trade count comfortably above the eight-trade
minimum without turning the strategy into a fee-generating machine.

Mechanics that are easy to get wrong, and how they are handled here:

* Prices arrive as integer strings scaled by each symbol's price_scale
  from hello.symbols, so closes are stored as int(c) / 10**price_scale.
  Scores are ratios of closes of the same symbol, so the scale cancels,
  but storing true prices keeps the history honest and debuggable.
* A sell order carries the exact quantity from state.positions, never a
  recomputed approximation, so a full exit cannot be rejected for
  insufficient position because of rounding.
* A buy is sized in quote units against sixteen percent of current
  equity, and only topped up when the existing position value is below
  ninety percent of that target.  The ten-percent dead band stops tiny
  top-up orders after small price moves.
* Sell proceeds never fund buys in the same reply under the harness
  rules, so planned buys are limited to the cash already in the account
  minus buys already planned in this reply.  Counting sale proceeds
  would produce rejected orders exactly when rotating between names.
* Buys are also limited to the room under the twenty-five percent
  per-symbol cap, and anything under one dollar of quote units is
  skipped as dust that fees would only punish.  That one-dollar floor
  is derived from the hello message's quote_scale rather than assumed,
  the reply is trimmed to the harness max-orders-per-bar cap with exits
  kept ahead of entries, and a non-positive equity or cash balance
  suppresses buys entirely instead of sizing orders off a broken book.
* max_slippage_bps is set to the maximum, 10000, on every order.  The
  decision is made on a close and filled at the next open; refusing a
  fill because the open gapped would leave the book holding names the
  ranking already rejected.  Position sizing, not slippage refusal, is
  this strategy's risk control.
* The bot is deterministic and standard-library only: no clock, no
  randomness, no network, no environment reads.  The same hello and
  batch stream always yields the same orders, which the double-run
  determinism check requires.

Robustness for the unseen final window is the real objective; the dev
window is only a sanity check that the plumbing works and the costs are
survivable.  Nothing here is fitted to particular dev bars: the lookback,
breadth, cadence, and weight are round numbers chosen for the reasons
above, and the strategy degrades gracefully -- to cash in a broad
selloff, to a half-invested book in a mixed tape, and to three leaders
in a trending one.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
)
import makefun_bars

LOOKBACK_BARS = 18          # eighteen hourly closes of momentum history
REBALANCE_EVERY = 6         # decide only on every sixth bar after warmup
MAX_NAMES = 3               # hold at most the three strongest leaders
TARGET_WEIGHT_NUM = 16      # sixteen percent of equity per name ...
TARGET_WEIGHT_DEN = 100     # ... expressed as an exact integer fraction
CAP_WEIGHT_NUM = 25         # harness per-symbol cap is twenty-five percent
CAP_WEIGHT_DEN = 100
TOPUP_THRESHOLD_NUM = 90    # top up only below ninety percent of target
TOPUP_THRESHOLD_DEN = 100
MAX_SLIPPAGE_BPS = 10_000   # always accept the next open; sizing is the guard

# Close-price history per symbol, appended once per batch in arrival order.
# Index -1 is the current bar's close; index -(LOOKBACK_BARS + 1) is the
# close exactly LOOKBACK_BARS bars earlier, which is the score denominator.
_history = {}


def _record_closes(state, batch):
    """Append this batch's close for every symbol that printed a bar.

    The price scale comes from hello.symbols via state.symbols, so a raw
    integer close string becomes a true price.  Symbols missing from a
    batch simply do not extend their history that hour; the length check
    in the scorer then keeps them out until they have enough closes.
    """
    for bar in batch["bars"]:
        symbol = bar["symbol"]
        info = state.symbols.get(symbol)
        if info is None:
            continue
        price = int(bar["c"]) / (10 ** info["price_scale"])
        _history.setdefault(symbol, []).append(price)


def _momentum_scores():
    """Eighteen-bar close-to-close return for every symbol with history.

    A symbol needs LOOKBACK_BARS + 1 closes before it can be scored: the
    current close plus the close eighteen bars before it.  A zero or
    negative denominator is treated as unscorable rather than dividing
    by a degenerate price.
    """
    scores = {}
    for symbol, closes in _history.items():
        if len(closes) <= LOOKBACK_BARS:
            continue
        past = closes[-(LOOKBACK_BARS + 1)]
        if past <= 0:
            continue
        scores[symbol] = closes[-1] / past - 1.0
    return scores


def on_batch(state, batch):
    """Decide this bar's orders: usually none, every sixth bar a rotation."""
    _record_closes(state, batch)

    seq = batch["seq"]
    # No partial-history trades, and no churn between checkpoints: act
    # only once a full lookback exists and only on the six-bar cadence.
    if seq < LOOKBACK_BARS or seq % REBALANCE_EVERY != 0:
        return []

    scores = _momentum_scores()
    # Strongest first; symbol name breaks ties deterministically.  Only
    # genuinely positive momentum earns capital, so an all-red universe
    # leaves the candidate list empty and the bot exits to cash.
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    candidates = [symbol for symbol, score in ranked if score > 0.0][
        :MAX_NAMES
    ]
    candidate_set = set(candidates)

    orders = []

    # Full exits first: anything held that fell out of the top three (or
    # turned non-positive) is sold at its exact held quantity.
    for symbol in sorted(state.positions):
        if symbol in candidate_set:
            continue
        qty = state.positions[symbol].qty
        if qty > 0:
            orders.append(
                {
                    "side": "sell",
                    "symbol": symbol,
                    "qty": qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )

    # Entries and top-ups, in rank order so the strongest leader gets
    # first claim on the available cash.  A wiped-out book buys nothing.
    equity = state.equity
    if equity <= 0 or state.cash <= 0:
        return _within_order_cap(state, orders)
    # One whole quote currency unit (one dollar at quote_scale 6) is the
    # dust floor, derived from hello rather than hard-coded.
    min_buy = 10 ** state.hello["capital"]["quote_scale"]
    target = equity * TARGET_WEIGHT_NUM // TARGET_WEIGHT_DEN
    cap_value = equity * CAP_WEIGHT_NUM // CAP_WEIGHT_DEN
    planned_buys = 0
    for symbol in candidates:
        held = state.positions.get(symbol)
        current_value = state.value(symbol, held.qty) if held else 0
        # Dead band: a position already near target is left alone.
        if current_value * TOPUP_THRESHOLD_DEN >= target * TOPUP_THRESHOLD_NUM:
            continue
        wanted = target - current_value
        # Sale proceeds do not fund same-reply buys, so only existing
        # cash, minus buys already planned in this reply, is available.
        cash_room = state.cash - planned_buys
        # Never plan past the twenty-five percent per-symbol cap room.
        cap_room = cap_value - current_value
        amount = min(wanted, cash_room, cap_room)
        if amount < min_buy:
            continue
        orders.append(
            {
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": amount,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }
        )
        planned_buys += amount

    return _within_order_cap(state, orders)


def _within_order_cap(state, orders):
    """Trim a reply to hello.caps.max_orders_per_bar, exits first.

    With seven symbols, three buys and at most seven sells, a normal
    reply is far below the cap of sixteen; this guard exists so an
    unexpected universe size can never turn a rotation into a protocol
    violation that rejects the whole reply.  Sells were appended before
    buys, so slicing keeps the exits and drops the weakest entries.
    """
    cap = state.hello.get("caps", {}).get("max_orders_per_bar")
    if isinstance(cap, int) and cap >= 0 and len(orders) > cap:
        return orders[:cap]
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
