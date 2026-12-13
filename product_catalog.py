from __future__ import annotations

from copy import deepcopy

WORKSPACES = {
    "🏠 Home": {
        "description": "Start with a ticker and a playbook, then monitor what matters without learning every tool first.",
        "tools": ["🏠 Start Here", "⚡ Dashboard"],
    },
    "🔎 Discover": {
        "description": "Find candidates and exact momentum structures before spending time on deeper analysis.",
        "tools": ["🔎 Scanners", "🎯 MACD Lab"],
    },
    "🔬 Analyze": {
        "description": "Validate trend, options context, volume/stop incentives, candle behavior and alternate price structure.",
        "tools": ["📊 Timeframes", "🧲 GEX", "🧱 Volume Pressure", "🟩🟥 Candle Volume", "↕️ Bounce Ladder", "🔃 Inverse Chart", "🧠 Context"],
    },
    "🧭 Plan": {
        "description": "Turn analysis into position size, drawdown limits and a deliberate exit plan.",
        "tools": ["🛡️ Risk Manager", "🚪 EXIT Calculator", "🏦 Sabio Risk"],
    },
    "📚 Learn": {
        "description": "Understand every metric, workflow and assumption in plain language.",
        "tools": ["📘 Guide"],
    },
    "⚙️ System": {
        "description": "Check data/provider health, configure sources and manage app-wide behavior.",
        "tools": ["🩺 Data Health", "⚙️ Settings"],
    },
}

TOOL_CATALOG = {
    "🏠 Start Here": {
        "title": "Start Here",
        "summary": "Choose a ticker and trading playbook, then let Swing Score Pro prefill the relevant tools and show the shortest workflow for that setup.",
        "best_for": ["New users", "Switching quickly between trading styles", "Keeping settings consistent across sections"],
        "inputs": ["Ticker", "Strategy/playbook", "Risk preference"],
        "outputs": ["App-wide suggested fills", "Recommended tool sequence", "Provider route"],
        "workflow": ["Choose a ticker", "Choose a playbook", "Apply suggested fills", "Open the recommended tools in order"],
        "caution": "Presets are starting configurations, not trade signals. Revalidate the actual chart and risk before acting.",
    },
    "⚡ Dashboard": {
        "title": "Dashboard",
        "summary": "Monitor your watchlist, open-position drawdown and saved Sabio risk state from one place.",
        "best_for": ["Daily monitoring", "Fast watchlist triage", "Checking whether an open position needs attention"],
        "inputs": ["Watchlist", "Saved positions", "Live prices"],
        "outputs": ["Swing score", "MTF alignment", "GEX status", "Drawdown state"],
        "workflow": ["Scan the watchlist", "Open a name only when it needs attention", "Use Risk/EXIT for action planning"],
        "caution": "Dashboard values summarize deeper engines. Use the dedicated analysis tool before making a position change.",
    },
    "🔎 Scanners": {
        "title": "Scanners",
        "summary": "Find momentum, early pullback and MACD-pattern candidates without manually checking every ticker.",
        "best_for": ["Idea discovery", "Early-entry screening", "Building a short research list"],
        "inputs": ["Market/universe", "Price/volume limits", "Timing mode"],
        "outputs": ["Ranked candidates", "Fallback diagnostics", "Watchlist add actions"],
        "workflow": ["Run broad scan", "Review top candidates", "Validate in Timeframes/Volume Pressure", "Size in Risk Manager"],
        "caution": "Scanner rank is a filter, not a forecast. Liquidity, news and context can invalidate a technically strong result.",
    },
    "🎯 MACD Lab": {
        "title": "MACD Lab",
        "summary": "Design, replay, scan and alert on exact multi-timeframe MACD geometry.",
        "best_for": ["Early reversals", "Cross confirmation", "Repeatable momentum setups"],
        "inputs": ["Ticker", "MACD profile", "Timeframes", "Historical timestamp"],
        "outputs": ["Pattern fit", "Replay state", "Scanner profile", "Alerts"],
        "workflow": ["Pick a suggested profile", "Test one ticker", "Replay historical examples", "Turn a stable setup into a scanner/alert"],
        "caution": "Avoid tuning a profile to one memorable chart. Validate it across multiple symbols and periods.",
    },
    "📊 Timeframes": {
        "title": "Multi-Timeframe Analysis",
        "summary": "Compare lower-timeframe entry timing with 4H/Daily/Weekly trend, momentum and volatility structure.",
        "best_for": ["Confirming entries", "Avoiding counter-trend trades", "Finding timeframe disagreement"],
        "inputs": ["Ticker", "Live/manual price", "Trade style"],
        "outputs": ["MTF alignment", "RSI/MACD/ADX/ATR", "Support/resistance", "Trade plan context"],
        "workflow": ["Check higher-timeframe regime", "Check entry timeframe", "Resolve conflicts", "Use Risk Manager only after structure is acceptable"],
        "caution": "A high alignment score can occur after an extended move. Always check ATR/extension and nearby resistance.",
    },
    "🧲 GEX": {
        "title": "GEX & Options Walls",
        "summary": "Estimate gamma regime, call/put walls, zero-gamma and magnet levels from available option-chain data.",
        "best_for": ["Locating options-related support/resistance", "Understanding pin/squeeze risk", "Adding context to Bounce/Pressure"],
        "inputs": ["Ticker", "Options chain", "Spot price"],
        "outputs": ["Call wall", "Put wall", "Zero gamma", "Gamma magnet", "GEX regime"],
        "workflow": ["Refresh options data", "Compare walls with price", "Use as context in Pressure/Bounce", "Do not substitute walls for a stop"],
        "caution": "XAUUSD uses a clearly labeled GC/GLD reference layer because spot XAUUSD has no centralized listed-options chain.",
    },
    "🧱 Volume Pressure": {
        "title": "Volume Pressure & Cascade",
        "summary": "Estimate where buying/selling incentives and stop/TP conversions may cluster, then simulate cascade paths.",
        "best_for": ["Support/resistance by participation", "Stop-conversion modeling", "Squeeze/fall-off planning"],
        "inputs": ["Ticker", "Interval", "Lookback", "Cascade profile", "Optional GEX"],
        "outputs": ["Pressure zones", "POC", "Weighted stack path", "Conversion/reversal scenarios"],
        "workflow": ["Run Overview", "Inspect positioning", "Apply/choose cascade preset", "Use Bounce for an arbitrary range"],
        "caution": "OHLCV cannot reveal every hidden stop. The cascade is an incentive model built from observable price/volume structure.",
    },
    "🟩🟥 Candle Volume": {
        "title": "Candle Volume",
        "summary": "Compare green/red candle volume, track multi-timeframe 2R incentives and watch live pattern conversion behavior.",
        "best_for": ["Reading immediate pressure", "Locating risk lines", "Confirming whether a modeled conversion is actually gaining participation"],
        "inputs": ["Ticker", "Interval/window", "Live tracker timeframes"],
        "outputs": ["Green/red volume balance", "Major risk lines", "2R incentive state", "Pattern plan"],
        "workflow": ["Snapshot volume", "Check Live 2R", "Use Candle Pattern for execution detail"],
        "caution": "Volume meaning differs by source. XAUUSD Dukascopy volume is a liquidity proxy rather than centralized exchange volume.",
    },
    "↕️ Bounce Ladder": {
        "title": "Bounce Ladder",
        "summary": "Apply cascade logic inside any user-defined high/low range and model fall-off, squeeze, bottom-stack and top-stack conversions.",
        "best_for": ["Arbitrary range analysis", "Stop-hunt scenarios", "Finding likely reconversion points after major breaches"],
        "inputs": ["Ticker", "Timeframe", "Range low/high", "Stack preset/profile"],
        "outputs": ["Fall-off path", "Squeeze path", "Bottom stack", "Top stack", "Reversal assumptions"],
        "workflow": ["Define the range", "Choose a market-stack preset", "Analyze both directions", "Compare with options walls and live candle behavior"],
        "caution": "The model infers stop-stack behavior; it does not see broker-held stop orders directly.",
    },
    "🔃 Inverse Chart": {
        "title": "Inverse Chart",
        "summary": "View the real candle sequence beside a geometrically mirrored, color-swapped version to expose visual bias and symmetry.",
        "best_for": ["Bias checks", "Pattern symmetry", "Studying whether a bullish-looking setup would feel equally convincing inverted"],
        "inputs": ["Ticker", "Timeframe", "Live/custom range", "Mirror pivot"],
        "outputs": ["Normal candles", "Mirrored candles", "Same-time comparison"],
        "workflow": ["Load a familiar chart", "Compare the inverse without changing time order", "Use differences in your reaction as a bias check"],
        "caution": "This is a visualization tool, not a predictive transform.",
    },
    "🧠 Context": {
        "title": "Context & Validation",
        "summary": "Add macro, earnings, news, relative-strength and walk-forward evidence around the technical setup.",
        "best_for": ["Event-risk checks", "Macro regime awareness", "Evaluating whether historical scoring actually worked"],
        "inputs": ["Ticker", "Macro/event data", "Tracked outcomes"],
        "outputs": ["Context confidence", "Event risk", "Performance evidence", "Optimizer suggestions"],
        "workflow": ["Check macro/events", "Review ticker context", "Inspect tracked outcomes", "Apply optimizer changes only with enough samples"],
        "caution": "Context is supporting evidence. A favorable macro backdrop does not override a broken price structure or excessive risk.",
    },
    "🛡️ Risk Manager": {
        "title": "Risk Manager",
        "summary": "Convert an entry, stop and account-risk budget into a position size and realistic reward/risk plan.",
        "best_for": ["Sizing new trades", "Keeping risk consistent", "Managing open-position drawdown"],
        "inputs": ["Account value", "Risk %", "Entry", "Stop", "Desired R:R"],
        "outputs": ["Share size", "Capital used", "Dollar risk", "Targets", "Trim guidance"],
        "workflow": ["Set account risk", "Define a technical stop", "Build the plan", "Save position if opened"],
        "caution": "Position sizing is only as good as the stop assumption. Do not widen a stop after sizing just to avoid an exit.",
    },
    "🚪 EXIT Calculator": {
        "title": "EXIT Calculator",
        "summary": "Distribute an exit across volume-pressure zones using conservative, balanced or aggressive plans, or define your own ranges.",
        "best_for": ["Scaling out", "Avoiding one-price exits", "Planning around resistance, walls and pressure clusters"],
        "inputs": ["Ticker", "Shares", "Average cost", "Pressure/GEX context"],
        "outputs": ["Low/medium/high-risk exit suites", "Weighted sell ranges", "Manual allocation checks"],
        "workflow": ["Run auto suite", "Choose the scenario matching your tolerance", "Adjust manually if needed", "Re-run when structure materially changes"],
        "caution": "An exit plan should be updated when price structure or position size changes; stale allocations can misrepresent remaining risk.",
    },
    "🏦 Sabio Risk": {
        "title": "Sabio Risk",
        "summary": "Size leveraged trades around Sabio-style daily and trailing drawdown constraints before ranking setups.",
        "best_for": ["Evaluation-account risk control", "Leverage-aware sizing", "Monitoring remaining drawdown buffer"],
        "inputs": ["Account limits", "Instrument", "Leverage", "Entry/stop"],
        "outputs": ["Safe size", "Margin use", "Drawdown buffer", "Ranked monitored setups"],
        "workflow": ["Confirm account limits", "Build one trade plan", "Save monitored setups", "Do not let aggregate risk exceed the buffer"],
        "caution": "Broker/evaluation rules can change. Verify current account rules independently before relying on stored limits.",
    },
    "📘 Guide": {
        "title": "Guide",
        "summary": "Plain-language definitions, interpretation ranges and quick-reference workflows for the app's metrics.",
        "best_for": ["Learning the app", "Checking what a score means", "Understanding limitations"],
        "inputs": ["Metric/category"],
        "outputs": ["Definitions", "Interpretation", "Direction/risk meaning"],
        "workflow": ["Search the metric", "Read the interpretation", "Return to the analysis with the definition in mind"],
        "caution": "Thresholds are heuristics unless a section explicitly reports backtested evidence.",
    },
    "🩺 Data Health": {
        "title": "Data Health",
        "summary": "Verify provider routing, freshness, cache state and whether a symbol/timeframe can actually draw data before trusting an analysis result.",
        "best_for": ["Troubleshooting blank charts", "Checking XAUUSD vs GC=F routing", "Preparing the app for other users"],
        "inputs": ["Ticker", "Timeframe"],
        "outputs": ["Provider route", "Row count", "Last bar age", "OHLCV integrity", "Warnings"],
        "workflow": ["Choose a symbol", "Run provider test", "Fix stale/missing data before analysis", "Use Settings for provider configuration"],
        "caution": "A healthy connection does not guarantee every upstream provider has complete data for every session/timeframe.",
    },
    "⚙️ Settings": {
        "title": "Settings",
        "summary": "Configure watchlists, scanners, alerts, provider preferences and advanced defaults.",
        "best_for": ["Initial setup", "Changing app-wide defaults", "Managing data-source behavior"],
        "inputs": ["Watchlist", "Cadence", "Sources", "Alerts"],
        "outputs": ["Saved app configuration"],
        "workflow": ["Change only what you understand", "Save", "Use Data Health after provider changes"],
        "caution": "Advanced thresholds can alter scanner/analysis behavior throughout the app. Change one family of settings at a time.",
    },
}

STRATEGY_PRESETS = {
    "Trend Pullback Swing": {
        "description": "2–8 week style pullback entries: higher-timeframe trend stays constructive while lower timeframes reset and turn back up.",
        "best_for": "Stocks/ETFs in established uptrends after a controlled retracement.",
        "risk_label": "Balanced",
        "tool_path": ["🔎 Scanners", "📊 Timeframes", "🎯 MACD Lab", "🧱 Volume Pressure", "🛡️ Risk Manager", "🚪 EXIT Calculator"],
        "settings": {
            "volume_pressure_interval": "15m", "volume_pressure_lookback_sessions": 10, "volume_pressure_bins": 28,
            "bounce_market_timeframe": "15m", "bounce_stack_preset": "Balanced · Volume + Incentive",
            "exit_calculator_interval": "15m", "exit_calculator_sessions": 10, "exit_calculator_use_gex": True,
            "risk_manager_default_risk_pct": 1.0, "risk_manager_default_desired_rr": 2.0,
            "scanner_momentum_timing_mode": "EARLY ENTRY", "scanner_early_alert_only": True,
            "live_macd_timeframes": ["15m", "30m", "1h", "4h"], "inverse_chart_timeframe": "15m",
        },
        "macd_suggestion": "Pullback Reset",
    },
    "Momentum Breakout": {
        "description": "Find accelerating price/volume, confirm momentum across lower/intermediate timeframes, then manage extension risk aggressively.",
        "best_for": "High-RVOL stocks approaching or clearing resistance.",
        "risk_label": "Medium-high",
        "tool_path": ["🔎 Scanners", "🎯 MACD Lab", "🟩🟥 Candle Volume", "🧱 Volume Pressure", "🛡️ Risk Manager", "🚪 EXIT Calculator"],
        "settings": {
            "volume_pressure_interval": "5m", "volume_pressure_lookback_sessions": 5, "volume_pressure_bins": 32,
            "bounce_market_timeframe": "5m", "bounce_stack_preset": "Squeeze · Short Stop Hunt",
            "exit_calculator_interval": "5m", "exit_calculator_sessions": 5,
            "risk_manager_default_risk_pct": 0.75, "risk_manager_default_desired_rr": 2.0,
            "scanner_momentum_timing_mode": "EARLY ENTRY", "scanner_first_pullback_min_impulse_pct": 3.0,
            "live_macd_timeframes": ["5m", "15m", "30m", "1h"], "inverse_chart_timeframe": "5m",
        },
        "macd_suggestion": "Momentum Continuation",
    },
    "Opening Drive / First Pullback": {
        "description": "Intraday setup built around the opening impulse, the first controlled retrace and live 1m/5m participation.",
        "best_for": "Liquid names with a strong opening move and clear first pullback.",
        "risk_label": "High",
        "tool_path": ["🟩🟥 Candle Volume", "🧱 Volume Pressure", "↕️ Bounce Ladder", "📊 Timeframes", "🛡️ Risk Manager"],
        "settings": {
            "volume_pressure_interval": "1m", "volume_pressure_lookback_sessions": 2, "volume_pressure_bins": 36,
            "bounce_market_timeframe": "1m", "bounce_stack_preset": "Micro · Fast Stop Chain",
            "exit_calculator_interval": "1m", "exit_calculator_sessions": 2,
            "risk_manager_default_risk_pct": 0.5, "risk_manager_default_desired_rr": 1.5,
            "volume_rr_live_timeframes": ["1m", "5m", "15m", "30m"], "volume_rr_live_refresh_seconds": 10,
            "live_macd_timeframes": ["1m", "5m", "15m", "30m"], "inverse_chart_timeframe": "1m",
        },
        "macd_suggestion": "Bullish Cross Confirmation",
    },
    "Early Reversal / Mean Reversion": {
        "description": "Research a deeply stretched selloff where momentum has stopped worsening and short/intermediate timeframes begin to turn.",
        "best_for": "Higher-risk reversal research after a sharp decline.",
        "risk_label": "High",
        "tool_path": ["🎯 MACD Lab", "📊 Timeframes", "🟩🟥 Candle Volume", "↕️ Bounce Ladder", "🛡️ Risk Manager"],
        "settings": {
            "volume_pressure_interval": "5m", "volume_pressure_lookback_sessions": 5, "volume_pressure_bins": 32,
            "bounce_market_timeframe": "5m", "bounce_stack_preset": "Fall-Off · Long Stop Hunt",
            "exit_calculator_interval": "5m", "risk_manager_default_risk_pct": 0.5, "risk_manager_default_desired_rr": 2.0,
            "live_macd_timeframes": ["5m", "15m", "30m", "1h", "4h"], "inverse_chart_timeframe": "5m",
        },
        "macd_suggestion": "Deep Oversold Turn",
    },
    "XAUUSD Intraday": {
        "description": "Spot-gold workflow using Dukascopy price/volume, 5s guide bars for stack breaches and GC/GLD options context as a labeled reference layer.",
        "best_for": "XAUUSD intraday structure and cascade/bounce analysis.",
        "risk_label": "High",
        "force_ticker": "XAUUSD",
        "tool_path": ["📊 Timeframes", "🧱 Volume Pressure", "↕️ Bounce Ladder", "🟩🟥 Candle Volume", "🧲 GEX", "🛡️ Risk Manager"],
        "settings": {
            "volume_pressure_interval": "5m", "volume_pressure_lookback_sessions": 5, "volume_pressure_bins": 36,
            "bounce_market_timeframe": "5m", "bounce_stack_preset": "Heavy Volume · Major Stacks", "bounce_show_options_walls": True,
            "exit_calculator_interval": "5m", "exit_calculator_sessions": 5, "exit_calculator_use_gex": True,
            "risk_manager_default_risk_pct": 0.5, "risk_manager_default_desired_rr": 2.0,
            "volume_rr_live_timeframes": ["1m", "5m", "15m", "30m"], "live_macd_timeframes": ["1m", "5m", "15m", "30m", "1h"],
            "inverse_chart_timeframe": "5m", "xau_gex_reference_source": "Auto: GC options then GLD proxy",
        },
        "macd_suggestion": "Bullish Cross Confirmation",
    },
    "Squeeze / Stop-Conversion": {
        "description": "Focus on short-stop conversions, volume-weighted squeeze continuation and the point where converted longs may roll back into shorts.",
        "best_for": "Range breaks with visible short-covering incentives.",
        "risk_label": "High",
        "tool_path": ["🧱 Volume Pressure", "↕️ Bounce Ladder", "🟩🟥 Candle Volume", "🧲 GEX", "🚪 EXIT Calculator"],
        "settings": {
            "volume_pressure_interval": "5m", "volume_pressure_lookback_sessions": 4, "volume_pressure_bins": 40,
            "bounce_market_timeframe": "5m", "bounce_stack_preset": "Squeeze · Short Stop Hunt", "bounce_show_options_walls": True,
            "exit_calculator_interval": "5m", "exit_calculator_use_gex": True,
            "volume_rr_live_timeframes": ["1m", "5m", "15m", "30m"], "inverse_chart_timeframe": "5m",
        },
        "macd_suggestion": "Momentum Continuation",
    },
    "Defensive Position Management": {
        "description": "Prioritize capital preservation, drawdown control and staged exits over finding a new entry.",
        "best_for": "Existing positions with increasing volatility or weakening structure.",
        "risk_label": "Defensive",
        "tool_path": ["⚡ Dashboard", "🛡️ Risk Manager", "🚪 EXIT Calculator", "🧠 Context", "🎯 MACD Lab"],
        "settings": {
            "exit_calculator_interval": "15m", "exit_calculator_sessions": 10, "exit_calculator_use_gex": True,
            "risk_manager_default_risk_pct": 0.5, "risk_manager_default_desired_rr": 1.5,
            "volume_pressure_interval": "15m", "volume_pressure_lookback_sessions": 10,
            "bounce_market_timeframe": "15m", "bounce_stack_preset": "Heavy Volume · Major Stacks",
            "live_macd_timeframes": ["15m", "30m", "1h", "4h"], "inverse_chart_timeframe": "15m",
        },
        "macd_suggestion": "Bearish Momentum Warning",
    },
}


def workspace_for_tool(tool: str) -> str:
    for workspace, meta in WORKSPACES.items():
        if tool in meta["tools"]:
            return workspace
    return "🏠 Home"


def tool_info(tool: str) -> dict:
    return deepcopy(TOOL_CATALOG.get(tool, {"title": tool, "summary": "", "best_for": [], "inputs": [], "outputs": [], "workflow": [], "caution": ""}))


def strategy_names() -> list[str]:
    return list(STRATEGY_PRESETS)


def strategy_info(name: str) -> dict:
    return deepcopy(STRATEGY_PRESETS.get(name, {}))


def apply_strategy_to_config(config: dict, name: str, ticker: str | None = None) -> tuple[dict, list[str]]:
    preset = STRATEGY_PRESETS.get(name)
    if not preset:
        return dict(config or {}), []
    out = dict(config or {})
    chosen = str(preset.get("force_ticker") or ticker or out.get("volume_pressure_ticker") or "ORCL").strip().upper()
    changed: list[str] = []
    for key, value in preset.get("settings", {}).items():
        if out.get(key) != value:
            out[key] = deepcopy(value)
            changed.append(key)
    for key in (
        "volume_pressure_ticker", "bounce_market_ticker", "bounce_cascade_ticker", "exit_calculator_ticker",
        "volume_rr_live_ticker", "live_macd_ticker", "inverse_chart_ticker",
    ):
        if out.get(key) != chosen:
            out[key] = chosen
            changed.append(key)
    out["active_strategy_preset"] = name
    out["active_strategy_ticker"] = chosen
    out["strategy_macd_suggestion"] = str(preset.get("macd_suggestion") or "")
    changed.extend([k for k in ("active_strategy_preset", "active_strategy_ticker", "strategy_macd_suggestion") if k not in changed])
    return out, changed

_TOOL_SETTING_PREFIXES = {
    "🔎 Scanners": ("scanner_", "pullback_"),
    "🎯 MACD Lab": ("live_macd_", "macd_"),
    "📊 Timeframes": ("timeframe_",),
    "🧲 GEX": ("gex_", "xau_gex_"),
    "🧱 Volume Pressure": ("volume_pressure_", "pressure_"),
    "🟩🟥 Candle Volume": ("candle_volume_", "volume_rr_", "pattern_"),
    "↕️ Bounce Ladder": ("bounce_",),
    "🔃 Inverse Chart": ("inverse_chart_",),
    "🧠 Context": ("macro_", "earnings_", "optimizer_"),
    "🛡️ Risk Manager": ("risk_manager_", "position_"),
    "🚪 EXIT Calculator": ("exit_calculator_",),
    "🏦 Sabio Risk": ("sabio_",),
}


def strategy_settings_for_tool(strategy_name: str, tool_name: str) -> dict:
    preset = STRATEGY_PRESETS.get(strategy_name, {})
    prefixes = _TOOL_SETTING_PREFIXES.get(tool_name, ())
    settings = preset.get("settings", {})
    return {k: deepcopy(v) for k, v in settings.items() if any(k.startswith(p) for p in prefixes)}
