"""Broker adapters.

``PaperBroker`` is a fully functional simulated account with persistent state.
``LiveBroker`` is deliberately inert: routing real capital requires credentials,
a venue-specific implementation, and a human decision, none of which this agent
manufactures for itself.
"""

from __future__ import annotations

import json
import os
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, time, timezone

from .marketcal import nyse_is_open
from .risk import ProposedOrder


@dataclass(frozen=True)
class Fill:
    """The result of a submitted order."""

    order_id: str
    symbol: str
    side: str
    quantity: int
    price: float
    stop_price: float
    status: str            # filled | rejected | skipped
    venue: str
    ts: datetime
    detail: str = ""

    def as_dict(self) -> dict:
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "side": self.side,
            "quantity": self.quantity,
            "price": round(self.price, 4),
            "stop_price": round(self.stop_price, 4),
            "status": self.status,
            "venue": self.venue,
            "ts": self.ts.isoformat(),
            "detail": self.detail,
        }



class BrokerAdapter(ABC):
    """Interface the agent routes through. Implementations must be swappable."""

    venue: str = "abstract"
    is_live: bool = False

    @abstractmethod
    def get_equity(self) -> float: ...

    @abstractmethod
    def get_positions(self) -> dict[str, float]:
        """Symbol -> signed notional currently held."""

    @abstractmethod
    def submit_order(self, order: ProposedOrder) -> Fill: ...

    def is_market_open(self, now: datetime | None = None) -> bool:
        """NYSE regular session, 09:30-16:00 Eastern, with holidays and early closes.

        Uses the America/New_York zone so daylight saving is handled. Holidays
        are the 2026 NYSE full-day closures; early closes are 13:00 Eastern.
        A live implementation should still defer to the venue's own calendar.
        """
        return nyse_is_open(now or datetime.now(timezone.utc))

@dataclass
class PaperBroker(BrokerAdapter):
    """Simulated account. Fills at the requested price, no slippage model."""

    venue: str = "paper"
    is_live: bool = False
    starting_equity: float = 100_000.0
    state_path: str | None = None
    positions: dict[str, float] = field(default_factory=dict)
    cash: float = field(init=False)

    def __post_init__(self) -> None:
        self.cash = self.starting_equity
        if self.state_path and os.path.exists(self.state_path):
            self._load()

    def get_equity(self) -> float:
        return self.cash + sum(self.positions.values())

    def get_positions(self) -> dict[str, float]:
        return dict(self.positions)

    def submit_order(self, order: ProposedOrder) -> Fill:
        notional = order.quantity * order.entry_price
        signed = notional if order.side == "buy" else -notional

        self.positions[order.symbol] = self.positions.get(order.symbol, 0.0) + signed
        self.cash -= signed
        self._save()

        return Fill(
            order_id=f"paper-{uuid.uuid4().hex[:12]}",
            symbol=order.symbol,
            side=order.side,
            quantity=order.quantity,
            price=order.entry_price,
            stop_price=order.stop_price,
            status="filled",
            venue=self.venue,
            ts=datetime.now(timezone.utc),
            detail=(
                f"Simulated fill; protective stop at {order.stop_price:.2f} "
                f"({order.stop_pct:.2%} away)."
            ),
        )

    # ------------------------------------------------------------ persistence

    def _save(self) -> None:
        if not self.state_path:
            return
        os.makedirs(os.path.dirname(self.state_path) or ".", exist_ok=True)
        with open(self.state_path, "w") as handle:
            json.dump({"cash": self.cash, "positions": self.positions}, handle, indent=2)

    def _load(self) -> None:
        with open(self.state_path) as handle:  # type: ignore[arg-type]
            state = json.load(handle)
        self.cash = state.get("cash", self.starting_equity)
        self.positions = state.get("positions", {})


class LiveBroker(BrokerAdapter):
    """Placeholder for a real venue connection.

    Intentionally not implemented. Wiring this up is a deliberate human act:
    it needs venue credentials, an order-routing implementation, and someone
    accountable for the capital. Constructing it raises rather than silently
    degrading to paper trading, so a misconfigured run fails loudly instead of
    pretending to be live.
    """

    venue = "live"
    is_live = True

    def __init__(self, *_args, **_kwargs):
        raise NotImplementedError(
            "Live order routing is not implemented. No broker credentials are "
            "configured for this agent and it will not route real capital. "
            "To go live: implement BrokerAdapter against your venue's API, "
            "supply credentials out of band, and enable it explicitly."
        )

    def get_equity(self) -> float:  # pragma: no cover - unreachable
        raise NotImplementedError

    def get_positions(self) -> dict[str, float]:  # pragma: no cover
        raise NotImplementedError

    def submit_order(self, order: ProposedOrder) -> Fill:  # pragma: no cover
        raise NotImplementedError


class OrderTicketBroker(BrokerAdapter):
    """Human-in-the-loop execution for Robinhood.

    Writes each approved order as a ticket for a person to place in the
    Robinhood app. Nothing is sent to a venue. The ticket carries the entry
    limit and the protective stop, so the 5% ceiling is set by hand at the
    same time as the entry. After placing, update the positions file so the
    duplicate-position and exposure checks see the new holding.
    """

    venue = "robinhood-manual"
    is_live = False  # the person places the order, so the synthetic-data block is not armed

    def __init__(self, equity: float, tickets_path: str, positions_path: str):
        self.equity = equity
        self.tickets_path = tickets_path
        self.positions_path = positions_path

    def get_equity(self) -> float:
        return self.equity

    def get_positions(self) -> dict[str, float]:
        if not os.path.exists(self.positions_path):
            return {}
        with open(self.positions_path) as handle:
            return {k: float(v) for k, v in json.load(handle).items()}

    def submit_order(self, order: ProposedOrder) -> Fill:
        ts = datetime.now(timezone.utc)
        ticket = {
            "order_id": f"ticket-{uuid.uuid4().hex[:12]}",
            "ts": ts.isoformat(),
            "symbol": order.symbol,
            "side": order.side,
            "quantity": order.quantity,
            "limit_price": round(order.entry_price, 2),
            "stop_price": round(order.stop_price, 2),
            "stop_pct": round(order.stop_pct, 5),
            "risk_amount": round(order.risk_amount, 2),
            "instructions": (
                f"Robinhood: {order.side.upper()} {order.quantity} {order.symbol} "
                f"LIMIT @ {order.entry_price:.2f}; then place a STOP-MARKET "
                f"{'SELL' if order.side == 'buy' else 'BUY'} {order.quantity} "
                f"{order.symbol} at {order.stop_price:.2f} immediately after the fill."
            ),
            "status": "pending_manual",
        }
        os.makedirs(os.path.dirname(self.tickets_path) or ".", exist_ok=True)
        with open(self.tickets_path, "a") as handle:
            handle.write(json.dumps(ticket) + "\n")

        return Fill(
            order_id=ticket["order_id"],
            symbol=order.symbol,
            side=order.side,
            quantity=order.quantity,
            price=order.entry_price,
            stop_price=order.stop_price,
            status="pending_manual",
            venue=self.venue,
            ts=ts,
            detail=ticket["instructions"],
        )


def build_broker(mode: str, equity: float, state_path: str | None = None) -> BrokerAdapter:
    """Factory used by the CLI and agent."""
    if mode == "paper":
        return PaperBroker(starting_equity=equity, state_path=state_path)
    if mode == "ticket":
        base = os.path.dirname(state_path) if state_path else "data"
        return OrderTicketBroker(
            equity=equity,
            tickets_path=os.path.join(base, "order_tickets.jsonl"),
            positions_path=os.path.join(base, "manual_positions.json"),
        )
    if mode == "live":
        return LiveBroker()
    raise ValueError(f"Unknown mode '{mode}'. Choose 'paper', 'ticket' or 'live'.")
