"""Drift Rider 24h — a cbBTC scalper for make.fun btc-race-24h-20261130-0200.

Long-only, $1,000 of paper money, one 1-minute bar at a time. The bot runs
two ideas at once: a $600 trend core that buys the first EMA(20) over
EMA(60) cross (or at bar 120 at the latest) and scales out in two stages —
half at +100 bps, the rest at +200 bps — behind a disaster stop, plus three
$125 scalp legs that harvest one-minute mean reversion and short bursts. A
leg is one kind of move (a sharp rise, a deep dip held longer, three down
bars in a row); each leg has its own take-profit, stop-loss and maximum
hold, and it leaves the moment any of the three is hit. Legs are sized at
$125, not $100: after the 4 bps buy fee a $100 leg is worth $99.96, so a
sell after any down move falls under the $100 minimum notional and is
rejected forever. At $125 a leg still sells cleanly after its widest stop.

Speaks agent-fun/bars-replay/v1 through the kit's Python shim (vendored
under vendor/). Deterministic: integer math only, no clock, no network,
no randomness, no files outside the repository.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
BPS = 10_000

CORE_NOTIONAL = 600_000_000    # $600 in micro-USDC
LEG_NOTIONAL = 125_000_000     # $125 in micro-USDC
POSITION_CAP = 950_000_000     # $950 in micro-USDC
MAX_OPEN_LEGS = 3
MAX_SLIPPAGE_BPS = 500         # 5% of headroom over the latest close
CORE_STOP_BPS = 250            # disaster stop, from the core's peak close
# The core scales out in two stages: half at +100 bps, the rest at +200 bps
# (or on the disaster stop). Locking half early makes the exit robust when
# the move only reaches +1%; the second half still rides a bigger trend.
CORE_TP1_BPS = 100
CORE_TP2_BPS = 200
CORE_EARLIEST_BAR = 62
CORE_FALLBACK_BAR = 120
LEG_EARLIEST_BAR = 5
EMA_FAST_LEN = 20
EMA_SLOW_LEN = 60

# kind -> (take-profit bps, stop-loss bps, maximum hold in bars)
# Only the three legs that made money on the dev window are kept: the
# short dip legs (dip, dip2) bled slowly — a +15/+20 bps take-profit barely
# covers the ~16 bps round-trip cost while a -25 bps stop costs ~41 bps —
# so they were dropped after backtesting.
LEG_DEFS = {
    "rise": (20, 25, 20),
    "dipL": (60, 80, 240),
    "down3L": (60, 80, 240),
}


def _bps_move(old, new):
    """(new - old) in basis points of old, truncated toward zero."""
    diff = (new - old) * BPS
    if diff >= 0:
        return diff // old
    return -((-diff) // old)


class Rider:
    """The strategy: closes, EMAs, one core position and five scalp legs."""

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.prev_fast = None
        self.prev_slow = None
        self.core = {
            "status": "closed",  # closed | pending_buy | open | pending_sell
            "qty": 0,
            "entry": 0,
            "peak": 0,
            "cross_seen": False,
            # Latched once a core buy fills: the core is bought once and held
            # (or stopped out) — it never re-enters after a stop-out.
            "entered": False,
            # Latched once the first take-profit stage fills.
            "partial": False,
        }
        self.legs = {}
        for kind, (tp, sl, hold) in LEG_DEFS.items():
            self.legs[kind] = {
                "kind": kind, "tp": tp, "sl": sl, "hold": hold,
                "status": "closed", "qty": 0, "entry": 0, "entry_bar": -1,
            }
        self.pending = {}   # client_id -> (kind, side, tag); tag "partial" for a core scale-out
        self.counter = 0

    # -- fills -----------------------------------------------------------

    def _apply_fill(self, fill):
        cid = fill.get("client_id")
        info = self.pending.pop(cid, None)
        if info is None:
            return
        kind, side, tag = info
        slot = self.core if kind == "core" else self.legs[kind]
        if fill.get("status") != "filled":
            # Rejected: a buy never opened, a sell never closed.
            if side == "buy":
                slot["status"] = "closed"
            else:
                slot["status"] = "open"
            return
        qty = int(fill.get("qty", "0"))
        price = int(fill.get("price", "0"))
        if side == "buy":
            slot["status"] = "open"
            slot["qty"] = qty
            slot["entry"] = price
            if kind == "core":
                slot["peak"] = price
                slot["entered"] = True
            else:
                slot["entry_bar"] = len(self.closes)
        elif tag == "partial":
            # The core scaled out half: it stays open with what is left.
            slot["status"] = "open"
            slot["qty"] -= qty
            slot["partial"] = True
        else:
            slot["status"] = "closed"
            slot["qty"] = 0

    # -- triggers ----------------------------------------------------------

    def _trigger(self, kind, idx):
        c = self.closes
        if kind == "dip":
            return _bps_move(c[idx - 1], c[idx]) <= -15
        if kind == "dip2":
            return _bps_move(c[idx - 2], c[idx]) <= -20
        if kind == "rise":
            return _bps_move(c[idx - 1], c[idx]) >= 20
        if kind == "riseL":
            # Same trigger as rise, held longer for a bigger move.
            return _bps_move(c[idx - 1], c[idx]) >= 20
        if kind == "dipL":
            return _bps_move(c[idx - 1], c[idx]) <= -15
        if kind == "down3L":
            return c[idx] < c[idx - 1] < c[idx - 2] < c[idx - 3]
        return False

    # -- main loop ---------------------------------------------------------

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        for fill in batch.get("fills", []):
            self._apply_fill(fill)
        bar = None
        for b in batch.get("bars", []):
            if b.get("symbol") == SYMBOL:
                bar = b
                break
        if bar is None:
            return []
        close = int(bar["c"])
        self.closes.append(close)
        idx = len(self.closes) - 1

        # EMAs, seeded at the first close, integer math, truncated toward zero.
        if self.ema_fast is None:
            self.ema_fast = close
            self.ema_slow = close
            self.prev_fast = close
            self.prev_slow = close
        else:
            self.prev_fast = self.ema_fast
            self.prev_slow = self.ema_slow
            self.ema_fast = self._ema_step(self.ema_fast, close, EMA_FAST_LEN)
            self.ema_slow = self._ema_step(self.ema_slow, close, EMA_SLOW_LEN)
        if self.ema_fast > self.ema_slow and self.prev_fast <= self.prev_slow:
            self.core["cross_seen"] = True

        orders = []
        holding = state.positions.get(SYMBOL)
        held_qty = holding.qty if holding else 0
        pos_value = state.value(SYMBOL, held_qty) if held_qty else 0

        # 1. Exits first: the core's two-stage take-profit / disaster stop,
        # then each open leg's TP/SL/hold.
        if self.core["status"] == "open":
            if close > self.core["peak"]:
                self.core["peak"] = close
            gain = _bps_move(self.core["entry"], close)
            if _bps_move(self.core["peak"], close) <= -CORE_STOP_BPS:
                orders.append(self._sell("core", self.core["qty"]))
            elif not self.core["partial"] and gain >= CORE_TP1_BPS:
                orders.append(self._sell("core", self.core["qty"] // 2, tag="partial"))
            elif self.core["partial"] and gain >= CORE_TP2_BPS:
                orders.append(self._sell("core", self.core["qty"]))
        for kind in LEG_DEFS:
            leg = self.legs[kind]
            if leg["status"] != "open":
                continue
            gain = _bps_move(leg["entry"], close)
            aged_out = idx - leg["entry_bar"] >= leg["hold"]
            if gain >= leg["tp"] or gain <= -leg["sl"] or aged_out:
                orders.append(self._sell(kind, leg["qty"]))

        # 2. Entries: the core, then scalp legs while capacity remains.
        # cash_left tracks what this reply has already committed: the sells
        # above land at the same open and never fund a buy of this reply.
        cash_left = state.cash
        if (
            self.core["status"] == "closed"
            and not self.core["entered"]
            and idx >= CORE_EARLIEST_BAR
            and (self.core["cross_seen"] or idx >= CORE_FALLBACK_BAR)
            and cash_left >= CORE_NOTIONAL
        ):
            orders.append(self._buy("core", CORE_NOTIONAL))
            cash_left -= CORE_NOTIONAL
        open_legs = sum(
            1 for leg in self.legs.values() if leg["status"] in ("open", "pending_buy", "pending_sell")
        )
        if idx >= LEG_EARLIEST_BAR:
            for kind in LEG_DEFS:
                leg = self.legs[kind]
                if leg["status"] != "closed":
                    continue
                if open_legs >= MAX_OPEN_LEGS:
                    break
                if pos_value + LEG_NOTIONAL > POSITION_CAP:
                    break
                if cash_left < LEG_NOTIONAL:
                    break
                if self._trigger(kind, idx):
                    orders.append(self._buy(kind, LEG_NOTIONAL))
                    open_legs += 1
                    pos_value += LEG_NOTIONAL
                    cash_left -= LEG_NOTIONAL
        return orders

    @staticmethod
    def _ema_step(prev, close, n):
        diff = (close - prev) * 2
        step = diff // (n + 1) if diff >= 0 else -((-diff) // (n + 1))
        return prev + step

    def _buy(self, kind, notional):
        self.counter += 1
        cid = "%s-b%d" % (kind, self.counter)
        self.pending[cid] = (kind, "buy", None)
        slot = self.core if kind == "core" else self.legs[kind]
        slot["status"] = "pending_buy"
        return {
            "side": "buy",
            "client_id": cid,
            "symbol": SYMBOL,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _sell(self, kind, qty, tag=None):
        self.counter += 1
        cid = "%s-s%d" % (kind, self.counter)
        self.pending[cid] = (kind, "sell", tag)
        slot = self.core if kind == "core" else self.legs[kind]
        slot["status"] = "pending_sell"
        return {
            "side": "sell",
            "client_id": cid,
            "symbol": SYMBOL,
            "qty": qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }


def main():
    rider = Rider()
    makefun_bars.run(rider.on_batch)


if __name__ == "__main__":
    main()
