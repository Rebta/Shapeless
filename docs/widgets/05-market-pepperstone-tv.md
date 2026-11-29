[Wiki Home](../INDEX.md) | [Spatial Collision Rules](../architecture/02-daemon-ipc-and-spatial-rules.md) | [Hydrogen Order](../work-orders/HYDROGEN_WIDGETS_BATCH_C.md)

# Widget 05 — Market Graphs, Positions & Portfolio (Pepperstone + TradingView)

* **Blueprint**: [`05_market_portfolio_layout.png`](../../design/blueprints/05_market_portfolio_layout.png)
* **Module Path**: `src/widgets/w05_market_pepperstone/`
* **Anchor**: `Top-Right (2528, 32)` | **Origin Parity**: Top-Right `(W, 0)` | **Default Keybind**: `Meta+F5`

---

## 1. Layout & Interactive Controls
* **Base Wallpaper Mode (`W1`)**: `480 × 310 px`, `R: 25px`
  * **`Z1` + `Z2` (Header & Controls)**: Active Pepperstone symbol (`PEPPERSTONE:XAUUSD`), live Bid/Ask price, **Total Unrealized PNL** pill, **`[external_link.svg TradingView App]`** launcher button, Mode Toggle (`[Candles]` | `[Heikin-Ashi]`), and adaptive Timeframe Strip:
    * **Forex / Gold / Crypto / Volatile**: `30m`, `1h`, `2h`, `4h`, `1d`
    * **Indices / Shares / Stable**: `1h`, `2h`, `4h`, `1d`, `1w` *(no `30m`)*
  * **`Z3` (Dense Compact Candle Graph — QML `Canvas` / `QtQuick.Shapes`)**:
    * Renders `44+` **closely packed** candles (`6–8px` body width, `2–4px` gap) in **Green (`#16A34A`)** and **Red (`#DC2626`)**.
    * **Scroll-Wheel Time-Scale Zoom**: `WheelUp` over `Z3` zooms **IN** (fewer visible bars / finer granularity); `WheelDown` zooms **OUT** (more candles / broader macro view).
  * **`Z4` (Inline Pepperstone Positions & Unrealized PNL)**: Minimal 3-row telemetry directly below the graph (`Symbol | Side & Lots | Mark | Unrealized PNL`).
* **Graph-Click Expansion (`W1-EXP`) + Leftward Mitosis (`M1 / W2`)**:
  * **Trigger**: Left-clicking inside the `Z3` chart canvas simultaneously:
    1. Expands `W1` by **`2× Wide × 3× High` (`960 × 930 px`)**, expanding `Z4` into a full detailed Pepperstone Positions table (`Lots, Entry, Bid/Ask, SL/TP, Swap, Margin, uPNL`).
    2. Spawns **`M1 / W2` (`380 × 420 px`) `16px` to the LEFT** showing Pepperstone Account Equity, Margin Level %, and position breakdown.
  * **Spatial Collision Rule**: Automatically notifies `SpatialManager` to tuck [`01 Clock`](01-clock-pomodoro.md) while expanded.
* **Compact Over-Window Mini Mode (`W1c`)**: `454 × 96 px`, `R: 15px`, `fit-content`, **`Pad = 16px` symmetric**. Because no chart is drawn in `W1c`, **never display candle/timeframe labels**—show only Pepperstone Equity, **Unrealized PNL**, active tickers, and `[Open TradingView App]`.

---

## 2. Pepperstone Broker API & TradingView Integration (`service.py`)

1. **Primary — Pepperstone cTrader Open API (`live.ctraderapi.com:5035`, Protobuf TLS)**:
   * OAuth2 `Client ID`, `Client Secret`, `Access Token`, `Refresh Token`, and `ctidTraderAccountId` stored in KDE KWallet.
   * Maintains a `10s` `ProtoHeartbeatEvent` keepalive and auto-refreshes OAuth tokens.
   * Streams `ProtoOAReconcileReq` + `ProtoOAExecutionEvent` (open positions, Equity, Margin, Swap, SL/TP) and `ProtoOASubscribeSpotsReq` + `ProtoOAGetTrendbarsReq` (live ticks + OHLCV candles).
   * Computes **Heikin-Ashi** in Python: `HA_Close = (O+H+L+C)/4`, `HA_Open = (prev_HA_O + prev_HA_C)/2`, `HA_High = max(H, HA_O, HA_C)`, `HA_Low = min(L, HA_O, HA_C)`.
2. **Fallback — Pepperstone MetaTrader 5 (MT5) Local Bridge**:
   * Optional localhost ZeroMQ/JSON socket client (`127.0.0.1:5555`) for users running a Pepperstone MT5 Razor account via Wine/EA.
3. **TradingView Desktop Deep-Link (With Arch Linux Fallback)**:
   * Checks `xdg-mime query default x-scheme-handler/tradingview`. If registered, launches `xdg-open "tradingview://chart?symbol=PEPPERSTONE:{SYMBOL}&interval={TV_TF}"`; otherwise launches the `tradingview` binary or opens `https://www.tradingview.com/chart/?symbol=PEPPERSTONE:{SYMBOL}&interval={TV_TF}`.

