import numpy as np
import pandas as pd

def _demo():
    """Deterministic illustrative OHLCV with no tie to a real instrument or account."""
    rng = np.random.default_rng(72)
    idx = pd.date_range("2025-01-06 00:01", periods=2880, freq="min", tz="UTC")
    t = np.arange(len(idx))
    drift = np.interp(t, [0, 1800, 2370, 2460, 2560, 2650, 2720, 2820, 2879],
                      [96, 101, 102, 100.2, 104.3, 102.4, 103.65, 102.05, 103.55])
    close = drift + np.cumsum(rng.normal(0, .058, len(idx))) + .19 * np.sin(t / 7)
    op = np.r_[close[0], close[:-1]]
    wick = rng.uniform(.01, .09, (2, len(idx)))
    return pd.DataFrame(dict(open=op, high=np.maximum(op, close)+wick[0], low=np.minimum(op, close)-wick[1],
                             close=close, volume=rng.integers(10, 700, len(idx))), index=idx).round(2)
