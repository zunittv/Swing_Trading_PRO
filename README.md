# Swing Score Pro Mobile V65

[Open the hosted app](https://swing-trading-pro.onrender.com/) on a phone. Render runs the data and analysis service, so the PC can stay off.

## Android

Open the link in Chrome and choose **⋮ → Add to Home screen → Install**. If you already installed this address, reopen it while online and reload if prompted. Look for **V65** in the header or under **Tools**.

The V33 settings key and app identity are preserved. **Tools → Backup & restore → Export settings JSON** saves a local copy of preferences, saved levels and profiles. Keep exported files private. Clearing site data can delete local work. A PC Wi-Fi installation and a Render installation have separate storage.

## Desk

- Opening the app online requests the last selected ticker. Tap **Analyze** to refresh. Check the snapshot time and data source before interpreting the chart. The synthetic example is available separately if history is unavailable.
- Use **Compare plays** to display up to six scenarios on one price scale. Each column marks an entry, stop and target. Tap columns and candles to inspect them. **Save** records selected levels on this device. Compare up to four saved plays with current ones using the same ticker.
- **Plan** sets the unit value, risk per scenario, entry percentages, stop buffer, target capture and minimum reward to risk. Each setup uses a separate budget. Sizing excludes fees and slippage. Check actual contract rules and increments.
- Use **Layers** for moving averages, volume, entry guides and pressure zones. The tabs below the chart compare intervals, modeled zones, cascades and strategy fit. Missing inputs stay blank.
- Turn on **Perps** to see public Hyperliquid perpetual bid, ask and midpoint references. Pin up to four contracts and follow supported symbols. Quotes refresh about every five seconds while visible. A stale or unavailable quote shows a status instead of a price. Tap a quote to open the separate contract chart, or enter `HL:XYZ:GOLD` on Desk. The contract and underlying keep separate charts and saved plays. The spot gold screen also offers this choice when history is unavailable. Weekend contract prices can differ from the underlying market.
- Use **Tools** for SOXL / SOXS comparison, MACD, volume pressure, candles, GEX, inverse charts, position risk, exits, Sabio, data health and backup.

## Data and availability

Saved plays and the installed interface can be viewed offline after a successful online load. New analysis and quotes need internet and a responding provider. A sleeping host can delay startup. Chart levels and scores are estimates based on observed bars. They cannot reveal actual stop orders or predict a win rate. This is a research app with no brokerage execution.

Preferences and saved research live in this browser. The hosted API receives ticker requests and the inputs required by the calculators you use. There is no cross-device sync or authenticated private workspace. Keep tokens and account credentials out of the repository and browser. See [deployment notes](DEPLOY_MOBILE.txt) for local tests and rollout.
