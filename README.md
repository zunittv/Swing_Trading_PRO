# Swing Score Pro Mobile Standalone V33

This folder is intentionally separate from the Windows/Desktop application.

It is designed to become a **hosted Progressive Web App (PWA)**:

- no home PC needs to remain running after deployment
- works on Android and iPhone
- users receive one HTTPS web address
- Android users can choose **Install app**
- iPhone users can choose **Share → Add to Home Screen**
- the installed PWA opens in its own app-style window

## Why this is separate

The Desktop app is a single-user local workstation.

A public/mobile app cannot safely reuse one shared `config.json`, because every
visitor would otherwise see the same account balance, positions, Sabio plans
and MACD settings.

The standalone mobile architecture therefore separates data:

### Hosted server

The server performs market calculations:

- Yahoo quote retrieval
- Early Momentum Top 5
- whole-account drawdown math
- buy-price KEEP/TRIM math
- Sabio structured plans
- MACD profile tests
- historical MACD replay
- historical pattern capture

### Each user's phone

Private settings are stored in the installed PWA's local device storage:

- account total / HWM
- selected DD %
- position ticker / shares / average entry
- pullback rules
- Sabio account inputs
- saved Sabio plans
- saved MACD profiles
- captured historical MACD profiles

The Settings screen includes **Export settings JSON** so users can back up or
move their private settings to another phone.

Clearing browser/app storage will remove locally stored settings unless they
were exported first.

## Current mobile screens

- Home
- Early Momentum
- Open Position Drawdown
- Sabio Planner
- MACD Lab
- Settings / backup / install help

## Deploying so no PC is required

The folder contains:

- `Dockerfile`
- `render.yaml`
- `server.py`
- `requirements.txt`

A cloud web service runs the Python backend continuously.

### Basic deployment flow

1. Create a GitHub repository.
2. Upload the contents of this folder.
3. Create a web service at a Docker-compatible host such as Render.
4. Connect the GitHub repository.
5. Deploy.
6. The host supplies an HTTPS URL such as:
   `https://your-app-name.example-host.com`
7. Share that URL.
8. Users open it on their phone and install the PWA.

The app must be hosted with HTTPS for normal PWA installation/service-worker
behavior outside localhost.

## Public deployment notes

This starter release deliberately does **not** store users' private trading
settings on the server and therefore does not require user accounts.

That makes the first public version simpler and safer, but it also means:

- settings do not automatically sync between two phones
- deleting local app/browser data deletes settings
- no server-side watchlist/account backup exists yet

A later version can add opt-in accounts/cloud sync.

## Updating Desktop and this standalone Mobile app together

This folder contains:

`sync_from_desktop.py`

When a new Desktop release changes a shared calculation engine, run:

`python sync_from_desktop.py <Desktop V33 folder-or-zip> V33`

It updates only the shared core modules:

- swing_engine.py
- scanner_engine.py
- pullback_scanner.py
- timeframe_engine.py
- trade_plan.py
- sabio_manager.py
- macd_engine.py
- position_drawdown.py
- notifier.py

It does **not** overwrite:

- the PWA interface
- server.py
- Dockerfile
- deployment files
- local-device storage behavior

For releases where the mobile UI/server itself changes, publish a matching new
Mobile Standalone folder at the same time.

Recommended release convention:

- `Swing_Score_Pro_V33.zip`
- `Swing_Score_Pro_Mobile_Standalone_V33.zip`

That keeps both editions on the same calculation-engine version.

## Easy downloading vs app stores

A PWA is the easiest initial distribution method because a user installs it
directly from the shared URL without downloading an APK manually.

It does **not** initially require Google Play or Apple's App Store.

If you later want store distribution, this PWA can be wrapped into an Android/
iOS shell (for example with Capacitor) and submitted to the stores. Store
submission introduces developer-account, signing, review and privacy-policy
requirements.

## Research-only note

Swing Score Pro is a research/education tool. Market data can be delayed,
incomplete or unavailable, and users should verify live prices, broker/prop-firm
contract specifications and risk rules before execution.


## V33 upload-hardening fix

V33 fixes the Render deployment failure:

`RuntimeError: Directory '/app/web/assets' does not exist`

The mobile PWA frontend is now also embedded in `frontend_bundle.py`.
At server startup, missing files under `web/` are automatically recreated
before FastAPI mounts `/assets`.

The Docker build also verifies that `web/assets/app.js` and `app.css` exist.
This makes GitHub browser uploads much harder to break if a nested frontend
folder is accidentally omitted.

You should still upload the complete repository, including `web/`, because
those files remain the normal source. The embedded bundle is a recovery layer.
