"""Read-only public book helpers shared with the PC edition."""
import math
import requests

URL = "https://api.hyperliquid.xyz/info"
PREF = "hyperliquid_reference"
DEFAULT_PINS = ["xyz:SOXL", "xyz:SOXS", "xyz:GOLD"]
MAX_AGE = 20
# These are explicit reference contracts. Avoid mapping stock tickers to
# same-named crypto contracts, or mapping an ETF to its underlying company.
REFERENCES = {k: "xyz:" + k for k in (
    "SOXL SOXS NVDA ORCL AMD TSLA INTC MU TSM SMH AAPL MSFT META AMZN GOOGL "
    "RIVN PLTR SNDK MSTR TQQQ IBIT COIN QCOM AVGO HOOD CRCL WDC NFLX RKLB"
).split()}
REFERENCES.update({"XAUUSD": "xyz:GOLD", "SOFI": "para:SOFI"})


def suggested(symbol, markets):
    name = str(symbol or "").upper()
    coin = REFERENCES.get(name)
    if name.endswith(("-USD", "-USDT", "-USDC")):
        coin = name.split("-", 1)[0]
    return coin if coin and (not markets or coin in markets) else None

def listing(payload):
    """Parse flat allPerpMetas or the nested metadata/contexts format."""
    names = set()
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, list) and item:
                item = item[0]
            if not isinstance(item, dict):
                continue
            for row in item.get("universe") or []:
                if not isinstance(row, dict) or row.get("isDelisted"):
                    continue
                coin = row.get("name")
                if isinstance(coin, str) and 0 < len(coin) <= 80:
                    names.add(coin)
    if not names:
        raise ValueError("No market directory")
    return tuple(sorted(names, key=lambda c: (not c.startswith("xyz:"), c.lower())))

def _info(body):
    response = requests.post(URL, json=body, timeout=(10, 10), allow_redirects=False)
    response.raise_for_status()
    return response.json()

def parse_book(coin, payload):
    if not isinstance(payload, dict) or payload.get("coin") != coin:
        raise ValueError("No matching perpetual book")
    bids, asks = payload["levels"]
    if not bids or not asks:
        raise ValueError("One-sided market")
    bid, ask = float(bids[0]["px"]), float(asks[0]["px"])
    ts = int(payload["time"]) / 1000
    if not (0 < bid < ask and math.isfinite(bid+ask) and ts > 0):
        raise ValueError("Invalid market")
    for row in (bids[0], asks[0]):
        size = float(row["sz"])
        if not math.isfinite(size) or size <= 0:
            raise ValueError("Empty market")
    return {"timestamp": ts, "bid": bid, "ask": ask, "mid": (bid+ask)/2}

def _read(coin):
    try:
        return parse_book(coin, _info({"type": "l2Book", "coin": coin}))
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else 0
        return {"error": "Rate limited" if status == 429 else "Feed unavailable"}
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError, OverflowError):
        return {"error": "No valid quote"}
