#!/usr/bin/env python3
"""Northstar Equity Momentum — live US equities bot for predicted.gg.

Paper-trading agent for the make.fun `predicted-stocks-race-01` bounty.
Handle: northstar-equity-momentum-hrtp

Strategy
--------
Long-only EMA momentum over a small, liquid US-equity universe
(SPY, AAPL, NVDA, MSFT, AMZN; asset_class "stock"). Each poll cycle
fetches the latest price per symbol, updates a fast and a slow
exponential moving average, and buys a fixed-notional slice only
while the fast EMA sits above the slow EMA (uptrend). When the fast
EMA falls back below the slow EMA the bot stops adding and, if it
holds a tracked position, trims it with a sell. No shorting, no
leverage, no options — plain momentum participation sized so a bad
week cannot blow up the paper account.

Risk caps (hard, checked before every order)
--------------------------------------------
- Max $300 notional per order.
- Max $1,500 tracked notional per symbol.
- Max $4,000 gross tracked notional across all symbols.
- Per-symbol cooldown between orders (default 900 s).
- Dust filter: orders under $25 notional are skipped.

Configuration (environment only — never hardcode secrets)
---------------------------------------------------------
- PREDICTED_API_KEY : predicted.gg API key (Bearer token). Required
  for live orders; not required for --dry-run price checks.
- COMMIT8           : first 8 chars of the entry commit SHA. Every
  order carries client_order_id "mf1.<commit8>.<n>" with n a
  monotonically increasing counter, so fills are attributable to
  this exact entry revision.
- PREDICTED_API_BASE: override API base (default https://api.predicted.gg).

Usage
-----
    python3 bot.py --dry-run     # print intended orders, send nothing
    python3 bot.py --once        # one poll cycle, live paper orders
    python3 bot.py               # loop forever (poll every 300 s)

Python 3.13, standard library only.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

API_BASE = os.environ.get("PREDICTED_API_BASE", "https://api.predicted.gg").rstrip("/")
SYMBOLS = ("SPY", "AAPL", "NVDA", "MSFT", "AMZN")
ASSET_CLASS = "stock"

EMA_FAST_SPAN = 5
EMA_SLOW_SPAN = 20
ORDER_NOTIONAL = 250.0        # target slice per buy, under the $300 cap
MAX_ORDER_NOTIONAL = 300.0
MAX_SYMBOL_NOTIONAL = 1500.0
MAX_GROSS_NOTIONAL = 4000.0
MIN_ORDER_NOTIONAL = 25.0     # dust filter
COOLDOWN_SECONDS = 900
POLL_SECONDS = 300
HTTP_TIMEOUT = 15

PRICE_FIELDS = (
    "price", "last", "last_price", "mark_price", "mark",
    "close", "current_price", "mid", "bid", "ask",
)


class Bot:
    def __init__(self, dry_run: bool) -> None:
        self.dry_run = dry_run
        self.api_key = os.environ.get("PREDICTED_API_KEY", "").strip()
        self.commit8 = os.environ.get("COMMIT8", "").strip() or "localdev"
        self.counter = 0
        self.ema_fast: dict[str, float] = {}
        self.ema_slow: dict[str, float] = {}
        self.samples: dict[str, int] = {}
        self.position_notional: dict[str, float] = {s: 0.0 for s in SYMBOLS}
        self.last_order_at: dict[str, float] = {}

    # -- HTTP ---------------------------------------------------------
    def _request(self, method: str, path: str, body: dict | None = None):
        url = f"{API_BASE}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.api_key:
            req.add_header("Authorization", f"Bearer {self.api_key}")
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}

    def fetch_price(self, symbol: str) -> float | None:
        """Best-effort latest price; defensive about response shape."""
        paths = (
            f"/v1/markets/{symbol}",
            f"/v1/markets?symbol={symbol}",
            f"/v1/prices/{symbol}",
        )
        for path in paths:
            try:
                payload = self._request("GET", path)
            except (urllib.error.URLError, OSError, ValueError) as exc:
                print(f"[{symbol}] price fetch {path} failed: {exc}")
                continue
            price = self._extract_price(payload)
            if price is not None and price > 0:
                return price
        return None

    @classmethod
    def _extract_price(cls, payload) -> float | None:
        if isinstance(payload, (int, float)):
            return float(payload)
        if isinstance(payload, list):
            for item in payload:
                price = cls._extract_price(item)
                if price is not None:
                    return price
            return None
        if isinstance(payload, dict):
            for field in PRICE_FIELDS:
                value = payload.get(field)
                if isinstance(value, (int, float)) and value > 0:
                    return float(value)
                if isinstance(value, str):
                    try:
                        parsed = float(value)
                    except ValueError:
                        continue
                    if parsed > 0:
                        return parsed
            for nested_key in ("market", "data", "quote", "ticker", "result"):
                if nested_key in payload:
                    price = cls._extract_price(payload[nested_key])
                    if price is not None:
                        return price
        return None

    # -- Strategy -----------------------------------------------------
    @staticmethod
    def _ema(previous: float | None, value: float, span: int) -> float:
        if previous is None:
            return value
        alpha = 2.0 / (span + 1)
        return alpha * value + (1.0 - alpha) * previous

    def gross_notional(self) -> float:
        return sum(self.position_notional.values())

    def next_client_order_id(self) -> str:
        self.counter += 1
        return f"mf1.{self.commit8}.{self.counter}"

    def place_order(self, symbol: str, side: str, qty: float, price: float) -> bool:
        notional = qty * price
        client_order_id = self.next_client_order_id()
        order = {
            "symbol": symbol,
            "asset_class": ASSET_CLASS,
            "side": side,
            "type": "market",
            "qty": f"{qty:.6f}",
            "time_in_force": "day",
            "client_order_id": client_order_id,
        }
        label = (
            f"{side.upper()} {symbol} qty={qty:.6f} ~${notional:.2f} "
            f"@ ~{price:.2f} id={client_order_id}"
        )
        if self.dry_run:
            print(f"[dry-run] would place order: {label}")
            self._apply_fill(symbol, side, notional)
            return True
        if not self.api_key:
            print("error: PREDICTED_API_KEY is not set; cannot place live orders",
                  file=sys.stderr)
            return False
        try:
            response = self._request("POST", "/v1/orders", order)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            print(f"[{symbol}] order failed: {exc}")
            return False
        status = response.get("status", "submitted") if isinstance(response, dict) else "submitted"
        print(f"order placed: {label} status={status}")
        self._apply_fill(symbol, side, notional)
        return True

    def _apply_fill(self, symbol: str, side: str, notional: float) -> None:
        if side == "buy":
            self.position_notional[symbol] += notional
        else:
            self.position_notional[symbol] = max(
                0.0, self.position_notional[symbol] - notional
            )
        self.last_order_at[symbol] = time.time()

    def cycle(self) -> None:
        for symbol in SYMBOLS:
            price = self.fetch_price(symbol)
            if price is None:
                print(f"[{symbol}] no price available; skipping this cycle")
                continue
            self.samples[symbol] = self.samples.get(symbol, 0) + 1
            self.ema_fast[symbol] = self._ema(
                self.ema_fast.get(symbol), price, EMA_FAST_SPAN
            )
            self.ema_slow[symbol] = self._ema(
                self.ema_slow.get(symbol), price, EMA_SLOW_SPAN
            )
            fast, slow = self.ema_fast[symbol], self.ema_slow[symbol]
            print(
                f"[{symbol}] price={price:.2f} ema{EMA_FAST_SPAN}={fast:.2f} "
                f"ema{EMA_SLOW_SPAN}={slow:.2f} "
                f"held~${self.position_notional[symbol]:.2f}"
            )
            # Warm-up: need a few samples before trusting the cross.
            if self.samples[symbol] < 3:
                continue
            cooled = time.time() - self.last_order_at.get(symbol, 0.0) >= COOLDOWN_SECONDS
            if not cooled:
                continue
            if fast > slow:
                self._maybe_buy(symbol, price)
            elif fast < slow and self.position_notional[symbol] >= MIN_ORDER_NOTIONAL:
                self._maybe_sell(symbol, price)

    def _maybe_buy(self, symbol: str, price: float) -> None:
        notional = min(ORDER_NOTIONAL, MAX_ORDER_NOTIONAL)
        notional = min(notional, MAX_SYMBOL_NOTIONAL - self.position_notional[symbol])
        notional = min(notional, MAX_GROSS_NOTIONAL - self.gross_notional())
        if notional < MIN_ORDER_NOTIONAL:
            print(f"[{symbol}] buy skipped: risk caps leave ${notional:.2f} "
                  f"(dust threshold ${MIN_ORDER_NOTIONAL:.2f})")
            return
        self.place_order(symbol, "buy", notional / price, price)

    def _maybe_sell(self, symbol: str, price: float) -> None:
        notional = min(self.position_notional[symbol], MAX_ORDER_NOTIONAL)
        if notional < MIN_ORDER_NOTIONAL:
            return
        self.place_order(symbol, "sell", notional / price, price)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="print intended orders without sending them")
    parser.add_argument("--once", action="store_true",
                        help="run a single poll cycle and exit")
    parser.add_argument("--poll-seconds", type=int, default=POLL_SECONDS,
                        help=f"seconds between cycles (default {POLL_SECONDS})")
    args = parser.parse_args(argv)

    bot = Bot(dry_run=args.dry_run)
    mode = "dry-run" if args.dry_run else "live paper trading"
    print(f"Northstar Equity Momentum ({mode}) symbols={','.join(SYMBOLS)} "
          f"commit8={bot.commit8}")
    try:
        while True:
            bot.cycle()
            if args.once or args.dry_run:
                break
            time.sleep(max(10, args.poll_seconds))
    except KeyboardInterrupt:
        print("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
