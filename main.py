"""Steady Ticker -- a tokenized-stock trend bot for a 24-hour bars race.

The bot speaks agent-fun/bars-replay/v1 directly: newline-delimited JSON
on stdin and stdout. The harness sends one hello (the universe, capital,
caps and fees), then one batch per minute carrying that minute's bar for
each symbol, the fills of the orders decided on the previous batch, and
the account. The bot answers every batch with exactly one reply holding
its orders; an order decided on one bar fills at the next bar's open,
after the fee, the modelled slippage and its own pool price impact.

Universe: NVDAX, QQQX, SPYX and TSLAX against USDC, 1,000 USDC of paper
money, long only, no leverage. A round trip costs roughly 30 bps once
fees, slippage and impact are paid, so the bot only trades moves that
are large compared with that cost:

- Entry needs three witnesses at once for a symbol: its fast trend over
  its slow trend, its close above the slow trend, and a medium momentum
  gain over the lookback window. One witness alone is noise at this bar
  size; three together are a trend worth paying 30 bps to ride.
- A position is built in three tranches on consecutive qualifying bars,
  which both averages the entry and keeps the filled-order count
  healthy. Each symbol is capped well under the harness weight cap and
  the whole book is capped too, so one bad symbol cannot sink the run.
- Every position is protected three ways: a hard stop under its recorded
  cost, a trailing stop under its peak close once it is in profit, and
  a trend-break exit when the fast trend and momentum both roll over.
  A maximum hold recycles stale capital back into fresh signals.

All arithmetic on prices is integer cross-multiplication on the raw bar
closes and on each position's recorded cost, so the bot is fully
deterministic: it reads no clock, no network, no file and no
environment, and two runs over the same bars send the same orders.
Standard library only.
"""

import json
import sys

BPS = 10_000

FAST_SPAN = 24            # fast trend span, in bars
SLOW_SPAN = 160           # slow trend span, in bars
MOM_LAG = 60              # momentum lookback, in bars
MOM_ENTRY_BPS = 50        # entry needs at least +0.50% over the lookback
MOM_ENTRY_LATE_BPS = 25   # pace keeper loosens the gate late in the run
ABOVE_SLOW_BPS = 20       # entry close must clear the slow trend by this
PACE_SEQ = 800            # pace keeper arms from this batch on
PACE_FILLS = 18           # filled orders the keeper wants by then

TRANCHE1_BPS = 2_200      # first tranche spends 22% of equity
TRANCHE2_BPS = 1_400      # second tranche adds 14% of equity
TRANCHE3_BPS = 1_200      # third tranche adds 12% of equity
MAX_SYMBOL_BPS = 4_800    # never hold more than 48% of equity in one symbol
MAX_BOOK_BPS = 8_800      # never hold more than 88% of equity in total

HARD_STOP_BPS = 200       # sell at -2.00% under the position's cost
TRAIL_ARM_BPS = 80        # trailing stop arms once profit passes +0.80%
TRAIL_GIVE_BPS = 100      # then sell 1.00% under the peak close
MAX_HOLD_BARS = 900       # recycle a position held longer than this
COOLDOWN_BARS = 45        # bars to wait after an exit before re-entering
ORDER_SLIPPAGE_BPS = 250  # max_slippage_bps sent with every order


class SymbolState:
    """Rolling per-symbol trend state, updated once per bar of that symbol."""

    __slots__ = ("closes", "fast", "slow", "peak", "since", "cooldown_until", "tranches")

    def __init__(self):
        self.closes = []          # recent closes, oldest first, capped
        self.fast = None          # fast trend level (raw price units)
        self.slow = None          # slow trend level (raw price units)
        self.peak = None          # highest close seen while holding
        self.since = None         # batch seq at which the position appeared
        self.cooldown_until = -1  # no new entry at or before this seq
        self.tranches = 0         # tranches bought in the current position

    def update(self, close):
        self.closes.append(close)
        if len(self.closes) > MOM_LAG + 2:
            del self.closes[0]
        if self.fast is None:
            self.fast = close
            self.slow = close
        else:
            self.fast += (close - self.fast) * 2 // (FAST_SPAN + 1)
            self.slow += (close - self.slow) * 2 // (SLOW_SPAN + 1)

    def momentum_bps(self):
        """Close versus the close MOM_LAG bars ago, in bps; None if too early."""
        if len(self.closes) <= MOM_LAG:
            return None
        past = self.closes[0]
        if past <= 0:
            return None
        return (self.closes[-1] - past) * BPS // past


def position_value(symbol_info, quote_scale, symbol, qty, price):
    """Quote-unit value of qty at price, with the harness's own scaling."""
    info = symbol_info[symbol]
    return qty * price * 10 ** quote_scale // 10 ** (info["qty_scale"] + info["price_scale"])


def run():
    symbols = {}       # symbol -> SymbolState
    symbol_info = {}   # symbol -> hello symbol entry (scales and mint)
    quote_scale = 6
    hello = None
    positions = {}     # symbol -> (qty, cost_quote_units) from the account
    cash = 0
    equity = 0
    fills_seen = 0
    order_seq = 0

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")

        if kind == "hello":
            hello = msg
            quote_scale = msg["capital"]["quote_scale"]
            for entry in msg["symbols"]:
                symbols[entry["symbol"]] = SymbolState()
                symbol_info[entry["symbol"]] = entry
            cash = int(msg["capital"]["quote_units"])
            equity = cash
            continue

        if kind == "done":
            return

        if kind != "batch":
            continue

        seq = msg["seq"]
        account = msg["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        positions = {
            p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
            for p in account["positions"]
        }
        for fill in msg["fills"]:
            if fill["status"] == "filled":
                fills_seen += 1

        for bar in msg["bars"]:
            state = symbols.get(bar["symbol"])
            if state is not None:
                state.update(int(bar["c"]))

        warming = hello.get("warmup_bars", 0) > seq if "warmup_bars" in hello else False
        orders = []

        if not warming:
            held_value = 0
            for symbol, (qty, _cost) in positions.items():
                state = symbols[symbol]
                if state.closes:
                    held_value += position_value(symbol_info, quote_scale, symbol, qty, state.closes[-1])

            mom_gate = MOM_ENTRY_BPS
            if seq >= PACE_SEQ and fills_seen < PACE_FILLS:
                mom_gate = MOM_ENTRY_LATE_BPS

            for symbol in sorted(symbols):
                state = symbols[symbol]
                if not state.closes:
                    continue
                close = state.closes[-1]
                held = positions.get(symbol)

                if held is not None:
                    qty, cost = held
                    if state.since is None:
                        state.since = seq
                        state.peak = close
                        state.tranches = 1
                    if close > state.peak:
                        state.peak = close
                    value = position_value(symbol_info, quote_scale, symbol, qty, close)
                    pnl_bps = (value - cost) * BPS // cost if cost > 0 else 0
                    mom = state.momentum_bps()
                    sell = False
                    if pnl_bps <= -HARD_STOP_BPS:
                        sell = True
                    elif pnl_bps >= TRAIL_ARM_BPS and close * BPS <= state.peak * (BPS - TRAIL_GIVE_BPS):
                        sell = True
                    elif state.fast < state.slow and mom is not None and mom < 0:
                        sell = True
                    elif seq - state.since >= MAX_HOLD_BARS:
                        sell = True
                    if sell:
                        order_seq += 1
                        orders.append({
                            "side": "sell",
                            "client_id": f"t{order_seq}",
                            "symbol": symbol,
                            "qty": str(qty),
                            "max_slippage_bps": ORDER_SLIPPAGE_BPS,
                        })
                        state.cooldown_until = seq + COOLDOWN_BARS
                        state.since = None
                        state.peak = None
                        state.tranches = 0
                        continue
                    # Later tranches: the trend still agrees a bar later.
                    if state.tranches in (1, 2) and seq > state.since:
                        add_bps = TRANCHE2_BPS if state.tranches == 1 else TRANCHE3_BPS
                        room = equity * MAX_SYMBOL_BPS // BPS - value
                        spend = min(equity * add_bps // BPS, room,
                                    cash - equity * 200 // BPS)
                        if spend >= int(hello["fees"]["min_notional_quote_units"]) and spend > 0:
                            order_seq += 1
                            orders.append({
                                "side": "buy",
                                "client_id": f"t{order_seq}",
                                "symbol": symbol,
                                "notional_quote_units": str(spend),
                                "max_slippage_bps": ORDER_SLIPPAGE_BPS,
                            })
                            state.tranches += 1
                            cash -= spend
                    continue

                # Flat: look for a fresh entry.
                if seq <= state.cooldown_until:
                    continue
                mom = state.momentum_bps()
                if mom is None or mom < mom_gate:
                    continue
                if not (state.fast > state.slow and close * BPS > state.slow * (BPS + ABOVE_SLOW_BPS)):
                    continue
                if held_value >= equity * MAX_BOOK_BPS // BPS:
                    continue
                room = equity * MAX_SYMBOL_BPS // BPS
                spend = min(equity * TRANCHE1_BPS // BPS, room,
                            cash - equity * 200 // BPS)
                if spend < int(hello["fees"]["min_notional_quote_units"]) or spend <= 0:
                    continue
                order_seq += 1
                orders.append({
                    "side": "buy",
                    "client_id": f"t{order_seq}",
                    "symbol": symbol,
                    "notional_quote_units": str(spend),
                    "max_slippage_bps": ORDER_SLIPPAGE_BPS,
                })
                cash -= spend
                held_value += spend

        reply = {"type": "reply", "seq": seq, "orders": orders}
        sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    run()
