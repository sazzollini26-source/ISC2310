"""Volatility and attention scanner over a ticker universe.

Ranks names by realised volatility, volume surge and 20-day move. It reports
what the numbers show and makes no buy recommendations. High volatility means
high risk, and volume spikes often come from news or pump-and-dump activity.

Usage:
    python -m quant_agent.scanner                       # built-in demo universe
    python -m quant_agent.scanner --universe data/universe.txt --top 15
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone

from .data import Bar, Series
from . import indicators as ind

DEMO_UNIVERSE = (
    "TSLA NVDA AMD META AAPL MSFT GOOGL AMZN NFLX AVGO SMCI ARM PLTR COIN "
    "MSTR SNOW CRWD SHOP UBER ROKU SOFI RIVN ENPH MRNA"
).split()

MIN_PRICE = 5.0                 # ignore penny stocks
MIN_DOLLAR_VOLUME = 5_000_000   # ignore names too thin to trade reliably
MIN_BARS = 80


@dataclass(frozen=True)
class ScanRow:
    symbol: str
    price: float
    vol_20d: float      # annualised realised volatility
    atr_pct: float
    ret_20d: float
    vol_ratio: float    # last 5 sessions vs prior 60 sessions
    dollar_volume: float
    flags: tuple[str, ...]


def load_universe(path: str | None) -> list[str]:
    if not path:
        return list(DEMO_UNIVERSE)
    with open(path) as handle:
        return [line.split("#")[0].strip().upper() for line in handle if line.split("#")[0].strip()]


def score_symbol(series: Series) -> ScanRow | None:
    closes, highs, lows, vols = series.closes, series.highs, series.lows, series.volumes
    if len(closes) < MIN_BARS:
        return None
    price = closes[-1]
    if price < MIN_PRICE:
        return None

    vol20 = ind.realized_volatility(closes, 20)
    atr = ind.atr(highs, lows, closes, 14)
    if vol20 is None or atr is None:
        return None

    recent = sum(vols[-5:]) / 5
    base = sum(vols[-65:-5]) / 60
    vol_ratio = recent / base if base else 0.0
    dollar_volume = sum(c * v for c, v in zip(closes[-20:], vols[-20:])) / 20
    if dollar_volume < MIN_DOLLAR_VOLUME:
        return None

    ret_20d = closes[-1] / closes[-21] - 1

    flags = []
    if vol_ratio >= 2.0:
        flags.append("volume surge")
    if abs(ret_20d) >= 0.25:
        flags.append("big move (>25% in 20d)")
    if vol20 >= 0.80:
        flags.append("very high volatility")

    return ScanRow(
        symbol=series.symbol,
        price=price,
        vol_20d=vol20,
        atr_pct=atr / price,
        ret_20d=ret_20d,
        vol_ratio=vol_ratio,
        dollar_volume=dollar_volume,
        flags=tuple(flags),
    )


def fetch_series(symbol: str) -> Series | None:
    import yfinance as yf  # imported lazily; the package is optional

    history = yf.Ticker(symbol).history(period="1y", interval="1d")
    if history.empty:
        return None
    bars = tuple(
        Bar(
            ts=idx.to_pydatetime().astimezone(timezone.utc),
            open=float(row["Open"]), high=float(row["High"]),
            low=float(row["Low"]), close=float(row["Close"]),
            volume=float(row["Volume"]),
        )
        for idx, row in history.iterrows()
    )
    return Series(symbol=symbol, bars=bars, source="yfinance")


def scan(symbols: list[str]) -> tuple[list[ScanRow], list[str]]:
    rows, skipped = [], []
    for sym in symbols:
        try:
            series = fetch_series(sym)
        except Exception as exc:  # noqa: BLE001 - one bad ticker must not stop the scan
            skipped.append(f"{sym} ({type(exc).__name__})")
            continue
        row = score_symbol(series) if series else None
        if row is None:
            skipped.append(f"{sym} (no data or fails filters)")
        else:
            rows.append(row)
    rows.sort(key=lambda r: r.vol_20d, reverse=True)
    return rows, skipped


def render(rows: list[ScanRow], skipped: list[str], top: int) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Volatility & attention scan - {stamp}",
        "",
        "Ranks what is moving, not what to buy. High volatility means high risk.",
        "",
        "| Symbol | Price | Vol 20d | ATR % | 20d move | Vol ratio (5d/60d) | Dollar vol/day | Flags |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for r in rows[:top]:
        lines.append(
            f"| {r.symbol} | {r.price:,.2f} | {r.vol_20d:.0%} | {r.atr_pct:.1%} | "
            f"{r.ret_20d:+.1%} | {r.vol_ratio:.2f}x | ${r.dollar_volume/1e6:,.0f}M | "
            f"{', '.join(r.flags) or '-'} |"
        )
    attention = [r for r in rows if "volume surge" in r.flags]
    lines += ["", "## Volume surges (last 5 sessions vs prior 60)"]
    lines += [f"- {r.symbol}: {r.vol_ratio:.1f}x normal volume, 20d move {r.ret_20d:+.1%}" for r in attention] or ["- none"]
    if skipped:
        lines += ["", "## Skipped", "- " + "; ".join(skipped)]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quant_agent.scanner")
    parser.add_argument("--universe", help="File with one ticker per line (# comments allowed).")
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--out", help="Write the Markdown report here.")
    args = parser.parse_args(argv)

    rows, skipped = scan(load_universe(args.universe))
    report = render(rows, skipped, args.top)
    print(report)
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w") as handle:
            handle.write(report)
        print(f"Report written to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
