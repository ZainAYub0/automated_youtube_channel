# polymarket_bot — smart-money consensus scanner

Finds Polymarket trades that **multiple top-profit traders** are currently
holding on the same side, in markets that haven't resolved yet. You read the
output and place the trades manually on polymarket.com.

## Why this might work

Polymarket publishes both a profit leaderboard and every wallet's open
positions. Traders who appear on the leaderboard have at least *survived*
selection bias over a long horizon; when several of them independently take
the same side of a market that hasn't paid out yet, that's a signal you
can free-ride on without inside info.

## Why this might not work

- Top traders sometimes hedge — a "Yes" position might be cover for a
  larger off-book "No" exposure.
- Some leaderboard names are market-maker bots that profit from spread,
  not direction.
- Leaderboard profit is realized P&L. A whale can hold a huge loser and
  still be #1.
- You're trading *after* the smart money has already moved the price. The
  edge is in conviction (they're still holding), not in entry price.
- Polymarket charges a 2% taker fee built into the spread, plus gas.

Treat the output as a **watchlist**, not gospel.

## Install

```
pip install requests
```

## Run

```
# From repo root:
python -m polymarket_bot

# Pickier (only show markets with 5+ top traders on the same side):
python -m polymarket_bot --top 100 --min-traders 5

# Use the past month's leaderboard instead of all-time:
python -m polymarket_bot --window month

# JSON output for scripting:
python -m polymarket_bot --json > signals.json
```

## Flags

| Flag | Default | Meaning |
|------|---------|---------|
| `--top` | 50 | How many leaderboard traders to consider. Polymarket caps its leaderboard at 50, so values above 50 are clamped. |
| `--window` | all | Leaderboard time window: day/week/month/all. |
| `--min-traders` | 3 | Minimum distinct top-traders on the same side for a signal to qualify. |
| `--min-position` | 500 | Ignore positions worth less than $N at current mark (filters dust). |
| `--limit` | 25 | Max signals to display. |
| `--workers` | 10 | Concurrent HTTP workers when fetching positions. |
| `--json` | off | Machine-readable output. |

## Reading the table

```
#   N   Outcome   Cur     AvgEntry   Smart$       Days   Market
1   6   Yes       $0.42   $0.35      $1,240,000   45d    Will X happen by 2026?
```

- **N** — distinct top-profit traders on this side
- **Cur** — current market price (implied probability)
- **AvgEntry** — size-weighted average price at which the smart money got in
- **Smart$** — total USD currently committed by those traders on this side
- **Days** — days until market resolution

If `Cur` is close to `AvgEntry`, you can enter near the same price the
smart money got. If `Cur` is much higher than `AvgEntry`, the trade has
already moved in their favor and you'd be paying up.

## Risks (read before sending real money)

1. **This tool does not execute trades.** That's intentional — you should
   look at each signal before clicking buy.
2. **Don't bet the rent.** Sizing rule: never put more on a single
   Polymarket trade than you can lose without affecting your life.
3. **Resolution risk.** Some Polymarket markets resolve in unexpected ways
   due to ambiguous wording. Read the market description before buying.
4. **Liquidity.** Many markets have tight order books. A $1000 market buy
   can slip you 5-10% in price. Use limit orders.
5. **You will lose on some of these.** Even smart money is wrong often.
   Diversification across signals matters more than picking the "best" one.

## What's not in this version

- No private key handling / no automated execution.
- No backtesting (Polymarket doesn't expose historical position snapshots
  cleanly, so we can't replay this strategy on past data without a lot of
  scaffolding).
- No notifications. Re-run the CLI on a schedule (cron, `watch -n 600`)
  if you want fresh signals.
