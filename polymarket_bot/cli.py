"""Command-line entry point for the smart-money signal generator.

Usage:
  python -m polymarket_bot                   # default: top 50, min 3 traders
  python -m polymarket_bot --top 100 --min-traders 4
  python -m polymarket_bot --window month    # use last-month leaderboard
  python -m polymarket_bot --json            # machine-readable output
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, time, timezone
from typing import Sequence

from .api import fetch_leaderboard, fetch_positions_bulk
from .consensus import Signal, find_consensus

# Polymarket's leaderboard endpoint silently caps results at 50 regardless of
# the `limit` query param. We clamp client-side so --top above this is honest.
LEADERBOARD_MAX = 50


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="polymarket_bot",
        description="Find Polymarket trades that multiple top-profit traders are "
                    "currently holding. Output is a watchlist; trades are placed "
                    "manually by the user on polymarket.com.",
    )
    p.add_argument("--top", type=int, default=50,
                   help="Number of top-profit traders to consider (default: 50).")
    p.add_argument("--window", choices=["day", "week", "month", "all"], default="all",
                   help="Leaderboard window. 'all' = most credible track record; "
                        "'month' = currently hot. Default: all.")
    p.add_argument("--min-traders", type=int, default=3,
                   help="Minimum distinct smart-money holders on the same side "
                        "for a signal to qualify (default: 3).")
    p.add_argument("--min-position", type=float, default=500.0,
                   help="Ignore stakes worth less than $N at current mark "
                        "(default: 500).")
    p.add_argument("--ends-by", type=str, default=None,
                   help="Only include markets resolving on or before this date "
                        "(YYYY-MM-DD, UTC end-of-day). Useful for near-term bets.")
    p.add_argument("--limit", type=int, default=25,
                   help="Maximum signals to display (default: 25).")
    p.add_argument("--json", action="store_true",
                   help="Emit JSON instead of a table.")
    p.add_argument("--workers", type=int, default=10,
                   help="Concurrent HTTP workers for position fetches (default: 10).")
    return p.parse_args(argv)


def _format_table(signals: list[Signal], limit: int) -> str:
    if not signals:
        return ("No consensus signals found. Try lowering --min-traders or raising "
                "--top, or switch --window to 'month' for a more active sample.")

    headers = ["#", "N", "Outcome", "Cur", "AvgEntry", "Smart$", "Days", "Market"]
    rows = []
    for i, s in enumerate(signals[:limit], start=1):
        days = s.days_to_resolution
        days_str = f"{days}d" if days is not None else "?"
        title = s.market_title
        if len(title) > 60:
            title = title[:57] + "..."
        rows.append([
            str(i),
            str(s.n_smart_money),
            s.outcome[:10],
            f"${s.current_price:.2f}",
            f"${s.avg_entry_price:.2f}",
            f"${s.total_value_usd:,.0f}",
            days_str,
            title,
        ])

    widths = [max(len(r[i]) for r in [headers] + rows) for i in range(len(headers))]
    sep = "  "
    out = [sep.join(h.ljust(widths[i]) for i, h in enumerate(headers))]
    out.append(sep.join("-" * w for w in widths))
    for r in rows:
        out.append(sep.join(c.ljust(widths[i]) for i, c in enumerate(r)))

    out.append("")
    out.append("Detail:")
    for i, s in enumerate(signals[:limit], start=1):
        out.append(f"  [{i}] {s.market_title}  ->  {s.outcome}")
        if s.url:
            out.append(f"      {s.url}")
        names = ", ".join(
            f"{st.pseudonym or st.wallet[:8]} (${st.current_value:,.0f})"
            for st in s.stakes[:8]
        )
        more = "" if s.n_smart_money <= 8 else f", +{s.n_smart_money - 8} more"
        out.append(f"      held by: {names}{more}")
    return "\n".join(out)


def _to_json(signals: list[Signal], limit: int) -> str:
    payload = []
    for s in signals[:limit]:
        payload.append({
            "condition_id": s.condition_id,
            "market_title": s.market_title,
            "outcome": s.outcome,
            "url": s.url,
            "end_date": s.end_date,
            "days_to_resolution": s.days_to_resolution,
            "current_price": s.current_price,
            "avg_entry_price": s.avg_entry_price,
            "n_smart_money": s.n_smart_money,
            "total_value_usd": s.total_value_usd,
            "stakes": [
                {
                    "wallet": st.wallet,
                    "pseudonym": st.pseudonym,
                    "lifetime_profit_usd": st.profit_usd,
                    "size_shares": st.size,
                    "avg_price": st.avg_price,
                    "current_value_usd": st.current_value,
                    "cash_pnl_usd": st.cash_pnl,
                }
                for st in s.stakes
            ],
        })
    return json.dumps(payload, indent=2)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)

    top = args.top
    if top > LEADERBOARD_MAX:
        if not args.json:
            print(f"Note: leaderboard caps at {LEADERBOARD_MAX} traders; "
                  f"clamping --top {top} to {LEADERBOARD_MAX}.", file=sys.stderr)
        top = LEADERBOARD_MAX

    if not args.json:
        print(f"Fetching top {top} traders by {args.window}-window profit...",
              file=sys.stderr)
    traders = fetch_leaderboard(window=args.window, limit=top)
    if not traders:
        print("Leaderboard returned no traders.", file=sys.stderr)
        return 1

    if not args.json:
        print(f"Fetching open positions for {len(traders)} wallets "
              f"(workers={args.workers})...", file=sys.stderr)
    positions = fetch_positions_bulk((t.wallet for t in traders),
                                     max_workers=args.workers)

    ends_by = None
    if args.ends_by:
        try:
            d = datetime.strptime(args.ends_by, "%Y-%m-%d").date()
        except ValueError:
            print(f"--ends-by must be YYYY-MM-DD, got {args.ends_by!r}", file=sys.stderr)
            return 2
        ends_by = datetime.combine(d, time(23, 59, 59), tzinfo=timezone.utc)

    signals = find_consensus(traders, positions,
                             min_traders=args.min_traders,
                             min_position_usd=args.min_position,
                             ends_by=ends_by)

    if args.json:
        print(_to_json(signals, args.limit))
    else:
        print(_format_table(signals, args.limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
