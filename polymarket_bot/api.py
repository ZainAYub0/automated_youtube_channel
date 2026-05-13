"""Thin wrappers around Polymarket's public HTTP APIs.

Three endpoints are used:

* Leaderboard (`lb-api.polymarket.com/profit`) - ranked traders by realized
  profit over a time window. Returns proxy wallet addresses.
* Positions (`data-api.polymarket.com/positions`) - open positions for one
  proxy wallet, including current mark price and PnL.
* Gamma markets (`gamma-api.polymarket.com/markets`) - market metadata
  (used optionally to enrich the consensus output with an event slug URL).
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Iterable

import requests

LEADERBOARD_URL = "https://lb-api.polymarket.com/profit"
POSITIONS_URL = "https://data-api.polymarket.com/positions"
GAMMA_MARKETS_URL = "https://gamma-api.polymarket.com/markets"

DEFAULT_TIMEOUT = 20
USER_AGENT = "polymarket-smart-money-bot/0.1 (+https://github.com/zainayub0)"


class PolymarketAPIError(RuntimeError):
    pass


@dataclass(frozen=True)
class Trader:
    wallet: str
    profit_usd: float
    pseudonym: str


def _get(url: str, params: dict, session: requests.Session, retries: int = 3) -> object:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            r = session.get(url, params=params, timeout=DEFAULT_TIMEOUT,
                            headers={"User-Agent": USER_AGENT})
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as exc:
            last_exc = exc
            time.sleep(0.5 * (2 ** attempt))
    raise PolymarketAPIError(f"GET {url} failed after {retries} attempts: {last_exc}")


def fetch_leaderboard(window: str = "all", limit: int = 50,
                      session: requests.Session | None = None) -> list[Trader]:
    """Return top `limit` traders by realized profit over `window`.

    `window` is one of "day", "week", "month", "all" (Polymarket's terms).
    """
    sess = session or requests.Session()
    raw = _get(LEADERBOARD_URL, {"window": window, "limit": limit}, sess)
    if not isinstance(raw, list):
        raise PolymarketAPIError(f"Unexpected leaderboard payload: {raw!r}")
    out: list[Trader] = []
    for row in raw:
        wallet = row.get("proxyWallet")
        amount = row.get("amount")
        if wallet and amount is not None:
            out.append(Trader(wallet=wallet.lower(),
                              profit_usd=float(amount),
                              pseudonym=row.get("pseudonym") or ""))
    return out


def fetch_positions(wallet: str, limit: int = 500,
                    session: requests.Session | None = None) -> list[dict]:
    """Return open positions for a proxy wallet. Each entry is the raw
    JSON dict from the data API; key fields we care about:

      conditionId, asset, outcome, size, avgPrice, curPrice,
      currentValue, cashPnl, redeemable, endDate, title, slug, eventSlug,
      negativeRisk
    """
    sess = session or requests.Session()
    raw = _get(POSITIONS_URL, {"user": wallet, "limit": limit}, sess)
    if not isinstance(raw, list):
        raise PolymarketAPIError(f"Unexpected positions payload for {wallet}: {raw!r}")
    return raw


def fetch_positions_bulk(wallets: Iterable[str], limit: int = 500,
                         max_workers: int = 10) -> dict[str, list[dict]]:
    """Fetch positions for many wallets concurrently.

    Returns a dict keyed by wallet (lowercased). Wallets that error out are
    silently skipped - those are usually rate-limit blips or addresses that
    have been deactivated.
    """
    wallets = list(dict.fromkeys(w.lower() for w in wallets))  # dedupe, keep order
    out: dict[str, list[dict]] = {}
    sess = requests.Session()
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(fetch_positions, w, limit, sess): w for w in wallets}
        for fut in as_completed(futures):
            wallet = futures[fut]
            try:
                out[wallet] = fut.result()
            except PolymarketAPIError:
                out[wallet] = []
    return out
