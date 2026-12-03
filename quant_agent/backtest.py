"""Daily-bar backtest that mirrors Robinhood's rules for a long-only account.

Rules modelled:
- Long only. Bearish signals are ignored (agentic trading is long-only).
- No lookahead: the signal uses bars up to the close of day t, and the order
  fills at the open of day t+1, a market order.
- Stop-loss is a stop-market order. If the day opens through the stop, it
  fills at the open, not at the stop price.
- Take-profit is a limit order at entry + target. If the day opens above the
  target, it fills at the open.
- If one bar touches both the stop and the target, the stop is assumed first
  (the conservative choice).
- No commissions, no slippage, whole shares. Robinhood charges no commission
  on US equities, but real fills can differ from the open, so treat results
  as optimistic.
"""

from __future__ import annotations

from dataclasses import dataclass

from .data import Series
from .sentiment import score_series


@dataclass(frozen=True)
class Trade:
    entry_date: str
    entry_price: float
    exit_date: str
    exit_price: float
    reason: str

    @property
    def pnl_per_share(self) -> float:
        return self.exit_price - self.entry_price


def run_backtest(
    series: Series,
    take_profit_usd: float = 15.0,
    max_stop_pct: float = 0.05,
    min_conviction: float = 0.25,
    lookback: int = 250,
    warmup: int = 60,
) -> list[Trade]:
    bars = series.bars
    n = len(bars)
    trades: list[Trade] = []
    i = warmup
    while i < n - 1:
        window = Series(series.symbol, bars[max(0, i + 1 - lookback) : i + 1], series.source)
        score = score_series(window, min_conviction)
        if score.direction != "buy" or score.insufficient_data:
            i += 1
            continue

        atr_pct = score.snapshot.atr_pct or max_stop_pct
        stop_pct = min(2.0 * atr_pct, max_stop_pct)
        entry_bar = bars[i + 1]
        entry = entry_bar.open
        stop = entry * (1 - stop_pct)
        target = entry + take_profit_usd

        exit_price, exit_idx, reason = None, None, None
        for j in range(i + 1, n):
            bar = bars[j]
            if bar.open <= stop:
                exit_price, reason = bar.open, "stop_gap"
            elif bar.low <= stop:
                exit_price, reason = stop, "stop"
            elif bar.open >= target:
                exit_price, reason = bar.open, "target_gap"
            elif bar.high >= target:
                exit_price, reason = target, "target"
            if exit_price is not None:
                exit_idx = j
                break

        if exit_price is None:  # Still open at the end of the data.
            exit_idx = n - 1
            exit_price, reason = bars[-1].close, "end_of_data"

        trades.append(
            Trade(
                entry_date=entry_bar.ts.date().isoformat(),
                entry_price=entry,
                exit_date=bars[exit_idx].ts.date().isoformat(),
                exit_price=exit_price,
                reason=reason,
            )
        )
        i = exit_idx  # No overlapping positions.

    return trades


def summarize(trades: list[Trade]) -> dict:
    if not trades:
        return {"trades": 0}
    wins = [t.pnl_per_share for t in trades if t.pnl_per_share > 0]
    losses = [t.pnl_per_share for t in trades if t.pnl_per_share <= 0]
    total = sum(t.pnl_per_share for t in trades)
    reasons: dict[str, int] = {}
    for t in trades:
        reasons[t.reason] = reasons.get(t.reason, 0) + 1
    return {
        "trades": len(trades),
        "win_rate": round(len(wins) / len(trades), 3),
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "total_pnl_per_share": round(total, 2),
        "expectancy_per_trade": round(total / len(trades), 2),
        "exits": reasons,
    }
