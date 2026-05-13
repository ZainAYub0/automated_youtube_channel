"""Find markets where multiple top-profit traders hold the same side.

The thesis: traders with a long track record of realized profit have some
combination of skill, information, or risk appetite that retail can borrow
by piggy-backing on the trades they're still holding (open positions).

A "signal" here is a `(conditionId, outcome)` pair held by at least
`min_traders` distinct leaderboard members, in a market that has not yet
resolved. Signals are ranked by:

  1. Number of distinct smart-money holders (more = more agreement)
  2. Total USD currently committed by that smart money
  3. Most recent average entry price (lower = more upside if it resolves YES)

This is a *signal generator*, not an executor. Output is meant to be read
by a human who then places trades manually on polymarket.com.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .api import Trader


@dataclass
class TraderStake:
    wallet: str
    pseudonym: str
    profit_usd: float
    size: float          # # of shares held
    avg_price: float     # entry price per share
    current_value: float # USD at current mark
    cash_pnl: float


@dataclass
class Signal:
    condition_id: str
    market_title: str
    event_slug: str
    outcome: str
    end_date: str
    current_price: float
    stakes: list[TraderStake] = field(default_factory=list)

    @property
    def n_smart_money(self) -> int:
        return len(self.stakes)

    @property
    def total_value_usd(self) -> float:
        return sum(s.current_value for s in self.stakes)

    @property
    def avg_entry_price(self) -> float:
        total_size = sum(s.size for s in self.stakes)
        if total_size <= 0:
            return 0.0
        return sum(s.avg_price * s.size for s in self.stakes) / total_size

    @property
    def days_to_resolution(self) -> int | None:
        if not self.end_date:
            return None
        try:
            end = datetime.fromisoformat(self.end_date.replace("Z", "+00:00"))
        except ValueError:
            return None
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        delta = end - datetime.now(timezone.utc)
        return max(0, delta.days)

    @property
    def url(self) -> str:
        slug = self.event_slug or ""
        return f"https://polymarket.com/event/{slug}" if slug else ""


def _is_open(position: dict) -> bool:
    """A position counts as 'open' if the market hasn't resolved.

    `redeemable=True` from the data API means the market has resolved in
    favor of this outcome (the trader can redeem winnings). `curPrice`
    pinned to exactly 0 or 1 also indicates resolution. Skip both.
    """
    if position.get("redeemable"):
        return False
    cur = position.get("curPrice")
    if cur is None:
        return False
    try:
        cur = float(cur)
    except (TypeError, ValueError):
        return False
    if cur <= 0.0 or cur >= 1.0:
        return False
    return True


def find_consensus(traders: list[Trader],
                   positions_by_wallet: dict[str, list[dict]],
                   min_traders: int = 3,
                   min_position_usd: float = 500.0,
                   ends_by: datetime | None = None) -> list[Signal]:
    """Compute the ranked list of smart-money consensus signals.

    Args:
      traders: leaderboard rows (used for pseudonym + profit context).
      positions_by_wallet: output of `fetch_positions_bulk`.
      min_traders: minimum distinct smart-money holders for a side to qualify.
      min_position_usd: ignore tiny positions that may just be dust or test
        trades. Defaults to $500.
      ends_by: if set, only include markets whose endDate is on or before
        this date (UTC). Useful for filtering to near-term resolutions.

    Returns signals sorted highest-conviction first.
    """
    trader_meta = {t.wallet: t for t in traders}

    # Group by (conditionId, outcome). Within a group, dedupe by wallet so a
    # trader who split a position across orders only counts once.
    groups: dict[tuple[str, str], dict[str, TraderStake]] = defaultdict(dict)
    market_meta: dict[str, dict] = {}  # conditionId -> first position's metadata

    for wallet, positions in positions_by_wallet.items():
        meta = trader_meta.get(wallet)
        if meta is None:
            continue
        for p in positions:
            if not _is_open(p):
                continue
            try:
                value = float(p.get("currentValue") or 0.0)
            except (TypeError, ValueError):
                continue
            if value < min_position_usd:
                continue

            cid = p.get("conditionId")
            outcome = p.get("outcome")
            if not cid or not outcome:
                continue

            if ends_by is not None:
                end_raw = p.get("endDate")
                if not end_raw:
                    continue
                try:
                    end_dt = datetime.fromisoformat(str(end_raw).replace("Z", "+00:00"))
                except ValueError:
                    continue
                if end_dt.tzinfo is None:
                    end_dt = end_dt.replace(tzinfo=timezone.utc)
                if end_dt > ends_by:
                    continue

            key = (cid, outcome)
            # Dedupe: one stake per wallet per side. Take the larger value if
            # the API ever returned multiple rows for the same side.
            existing = groups[key].get(wallet)
            stake = TraderStake(
                wallet=wallet,
                pseudonym=meta.pseudonym,
                profit_usd=meta.profit_usd,
                size=float(p.get("size") or 0.0),
                avg_price=float(p.get("avgPrice") or 0.0),
                current_value=value,
                cash_pnl=float(p.get("cashPnl") or 0.0),
            )
            if existing is None or stake.current_value > existing.current_value:
                groups[key][wallet] = stake

            if cid not in market_meta:
                market_meta[cid] = p

    signals: list[Signal] = []
    for (cid, outcome), stakes in groups.items():
        if len(stakes) < min_traders:
            continue
        meta = market_meta[cid]
        try:
            cur_price = float(meta.get("curPrice") or 0.0)
        except (TypeError, ValueError):
            cur_price = 0.0
        signals.append(Signal(
            condition_id=cid,
            market_title=str(meta.get("title") or ""),
            event_slug=str(meta.get("eventSlug") or meta.get("slug") or ""),
            outcome=outcome,
            end_date=str(meta.get("endDate") or ""),
            current_price=cur_price,
            stakes=sorted(stakes.values(), key=lambda s: -s.current_value),
        ))

    signals.sort(key=lambda s: (-s.n_smart_money, -s.total_value_usd, s.avg_entry_price))
    return signals
