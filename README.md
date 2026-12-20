# Swing Score Pro Mobile V67.2

[Open the hosted app](https://swing-trading-pro.onrender.com/) on a phone. Render runs the data and analysis service, so the PC can stay off.

## Android

Open the link in Chrome and choose **⋮ → Add to Home screen → Install**. If you already installed this address, reopen it while online and reload if prompted. Look for **V67.2** in the header or under **Tools**.

The V33 settings key and app identity are preserved. **Tools → Backup & restore → Export settings JSON** saves a local copy of preferences, saved levels and profiles. Keep exported files private. Clearing site data can delete local work. A PC Wi-Fi installation and a Render installation have separate storage.

## Hyperliquid volume

[Open live volume](https://swing-trading-pro.onrender.com/#volume) or expand **Hyperliquid volume** beneath the Desk shortcuts. The same panel is available from **Perps** and **Tools**. Choose a contract and a 1m, 5m or 15m interval. The contract follows the analyzed ticker where there is a match. You can choose a different market without changing your chart. No wallet, key or PC is required.

**Streaming** indicates a direct connection from the device to Hyperliquid. The bright bar, current volume and trade count cover the unfinished candle. **Last / avg** compares the last closed candle with the average of the previous 12 closed candles. Missing data appears as a dash. **Snapshot** means the exchange was reachable over HTTP while streaming was unavailable. The buy/sell split is hidden until trades stream again.

The split measures buyer- and seller-initiated volume since connection, up to 60 seconds. Switching, reconnecting or returning from the background restarts that window. Close the panel or leave the Desk to stop the connection. These are perpetual contract units. They cannot identify stock volume, open interest or trapped positions. Scores, charts, the opening journal and saved trades remain independent.

## Watchlist opens

Tap **Watchlist opens** directly beneath the Desk ticker, at the top of Watchlist or Tools, or under Workspace in the menu. [Open your cloud journal](https://swing-trading-pro.onrender.com/#watch-opens) from the device with the watchlist you want to track. In the Render service's Environment page, reveal and copy the value of OPENING_OWNER_KEY into the app once. Keep it private. Tap **Enable watchlist opens**. The app copies the current watchlist and Desk reward/risk. Watchlist edits and changes to that ratio sync from the paired device. Check for **Automatic watchlist sync is on** before leaving. The latest successfully synced list is used while the app is closed. The PC edition has separate settings.

On US trading days the worker tries to freeze one set of maps per supported symbol from 8:30 to 9:30 Eastern. It checks the daily open at the bell and confirmed bars after 9:45 and 10:00. Data can be delayed or unavailable. Incomplete candles and openings outside the grid are not counted as losses. Missed forecasts are never created retroactively. Unsupported markets such as gold and perpetuals are flagged. The schedule uses the displayed automatic assumptions. Adjusting a slider on a manual map does not change them.

The free web service can sleep. Scheduled requests can run late or be missed. Free Key Value keeps up to 45 days of score summaries and about 30 hours of interactive maps. Restarting Key Value can erase the cloud journal. After a reset, open the app from the paired phone to restore its list. Open **Watchlist opens** to archive completed scores on your phone. Clearing site data removes the local copy. Locking the device ends access on this browser. Pause monitoring to stop future processing.

## Opening scenarios

Tap **Opening scenarios** on the Desk or use [this shortcut](https://swing-trading-pro.onrender.com/#opening). Enter a US stock or ETF. Slide the opening price, type a price or select a range. **Model assumptions** changes the customer side, exit share, price span, inferred volatility, time remaining and minimum reward/risk. The listed-chain calculation requires usable standard contracts. Inference uses estimated levels and relative pressure. Both can reuse the same signals.

When the listed feed supplies no usable expirations, the app checks the [OCC series report](https://www.theocc.com/market-data/market-data-reports/other-market-data-info/batch-processing/series-search-batch-processing). **OCC · estimated IV** uses settlement open interest and one volatility assumption based on up to 20 completed daily stock returns. This estimate cannot reproduce a quoted volatility surface. The fetch time is separate from the age of the underlying positions. The OCC calculation uses a 4% rate assumption, unadjusted symbol roots and a standard 100-share convention. Its scores get less weight than the chain with quoted IV.

The six scores describe conditional support out of 100. Several outcomes can occur together. Dealer positions and unwinds are assumptions. The expanding historical test uses stock bars only. Support scores are not calibrated probabilities. The app routes no trades.

**Saved opens** stores eligible price ladders locally in IndexedDB before 9:30 Eastern. In-session analysis can show a preview until a complete regular close is available. Checks use completed five-minute candles while you use the opening page or revisit saved maps. They cannot run with the browser closed. Reopen while the stock history is still available, typically within 60 calendar days. Charts can be delayed, missing, or affected by corporate actions. The settings JSON does not include the opening journal. Keep site data to retain it.

**Timing** lists events in separate rows, with Eastern times when available. Coverage varies by feed. Scroll wider charts horizontally or expand **Chart values** to read individual observations.

## Desk

- Opening the app online requests the last selected ticker. Tap **Analyze** to refresh. Check the snapshot time and data source before interpreting the chart. The synthetic example is available separately if history is unavailable.
- Use **Compare plays** to display up to six scenarios on one price scale. Each column marks an entry, stop and target. Tap columns and candles to inspect them. **Save** records selected levels on this device. Compare up to four saved plays with current ones using the same ticker.
- **Plan** sets the unit value, risk per scenario, entry percentages, stop buffer, target capture and minimum reward to risk. Each setup uses a separate budget. Sizing excludes fees and slippage. Check actual contract rules and increments.
- Use **Layers** for moving averages, volume, entry guides and pressure zones. The tabs below the chart compare intervals, modeled zones, cascades and strategy fit. Missing inputs stay blank.
- Turn on **Perps** to see public Hyperliquid perpetual bid, ask and midpoint references. Pin up to four contracts and follow supported symbols. Quotes refresh about every five seconds while visible. A stale or unavailable quote shows a status instead of a price. Tap a quote to open the separate contract chart, or enter `HL:XYZ:GOLD` on Desk. The contract and underlying keep separate charts and saved plays. The spot gold screen also offers this choice when history is unavailable. Weekend contract prices can differ from the underlying market.
- Use **Tools** for SOXL / SOXS comparison, MACD, volume pressure, candles, GEX, inverse charts, position risk, exits, data health and backup.

## Data and availability

Saved plays and the installed interface can be viewed offline after a successful online load. New analysis and quotes need internet and a responding provider. A sleeping host can delay startup. Chart levels and scores are estimates based on observed bars. They cannot reveal actual stop orders or predict a win rate. This is a research app with no brokerage execution.

Preferences and saved research live in this browser. The hosted API receives ticker requests and the inputs required by the calculators you use. Watchlist opens uses a separate owner-only journal when enabled. Keep tokens and account credentials out of the repository and browser. See [deployment notes](DEPLOY_MOBILE.txt) for local tests and rollout.
