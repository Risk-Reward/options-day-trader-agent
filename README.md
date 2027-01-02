# Options Day Trader Agent (ODTA)

An autonomous AI agent that day-trades stock options on the Indian NSE F&O market. Built on [Google ADK](https://google.github.io/adk-docs/) with Gemini, it analyzes markets pre-open, selects high-conviction stocks, executes option trades, monitors positions in real-time, and squares off before market close.

## Architecture

```
root_agent (SequentialAgent: "daily_session")
│
├── pre_market_agent (SequentialAgent)
│     ├── diary_reader (LlmAgent)      → reads past trades, outputs learnings
│     ├── market_scanner (LlmAgent)    → queries DB, analyzes regime, shortlists
│     ├── news_agent (LlmAgent)        → NSE company filings, or Google Search
│     └── watchlist_finalizer (LlmAgent) → consolidates into 2-5 stocks
│
├── trading_loop (LoopAgent)
│     ├── trader_agent (LlmAgent)      → all tools, primary trading brain
│     │     tool callbacks: RiskManager
│     └── loop_controller (BaseAgent)  → time/P&L check, adaptive sleep
│
├── square_off (BaseAgent)           → closes every open position, no LLM
│
└── eod_agent (LlmAgent)              → diary write, summary
```

## Tech Stack

| Component | Technology |
|-----------|-----------|
| Orchestration | Google ADK |
| LLM | Configurable (any ADK-compatible model) |
| Broker | INDmoney or Paytm Money (both paper only), or Angel One, via MCP server |
| Live market context | NSE MCP server (index, India VIX, breadth) |
| Database | DuckDB |
| Indicators | pandas-ta |
| Charts | mplfinance + Gemini Vision |
| News | NSE company filings (free), or Gemini Google Search Grounding |
| Dashboard | Next.js (Phase 1d) |

## Setup

### 1. Clone and install

```bash
git clone <repo-url>
cd options-day-trader-agent
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env with your API keys
```

### 3. Connect a broker

Set `broker.name` in `config.yaml` to `indmoney`, `paytm_money` or `angel_one`.

**INDmoney** gives live prices and one-minute candle history, with simulated orders. This project has
no code that sends an INDmoney order.

1. On the [INDstocks access token page](https://www.indstocks.com/app/api-trading/access-tokens), claim API access and set up TOTP.
2. Keep the page open. The first login asks for the Client ID that it shows, and remembers it.
3. Log in once a day with the 6-digit code from your authenticator app. The first login also asks for
   your MPIN and keeps it in Windows' password store (Credential Manager):

```bash
python -m odta.broker.indmoney.login          # log in, then test the connection
python -m odta.broker.indmoney.login --check  # only test the login
python -m odta.broker.indmoney.login --forget # remove the stored MPIN, Client ID and token
```

`python main.py` asks for the same login if you have not done it. The token expires at 07:00 IST.
INDmoney has no read-only token, and accepts orders only from a static IP address registered on that
page. Prices do not need one, so leave the static IP empty.

On Windows, double-click `start-agent.bat` each morning. It asks for the login if there is none and
starts the agent. Nothing has to be copied from the website or into `.env`.

It also opens two programs beside the agent, in paper mode with `universe: nifty`. Each runs on its own, so
the agent goes on if one fails. Switch them off under `companions` in `config.yaml`.

- **The marked INDmoney chart** in Edge (`chart.bat` opens it alone).
- **Zone desk** (`zones.bat` opens it alone): order blocks, liquidity and traps on NIFTY and every F&O share,
  with the agent's signals, planned entries, option chain, 7 heaviest stocks and signal log. It is a tab of the
  chart's window, or http://localhost:8770. The agent's window shows the address and PIN for a phone on the same Wi-Fi.

**Paytm Money** gives live prices with simulated orders. It cannot place real orders.

1. Create an app in the [Paytm Money developer portal](https://developer.paytmmoney.com/). For the redirect address, use your own computer (`http://127.0.0.1:5000/`), because the login token is sent there.
2. Put the app's key and secret in `.env` as `PAYTM_API_KEY` and `PAYTM_API_SECRET`.
3. Every trading day, before 09:15, run the login and then start the agent:

```bash
python -m odta.broker.paytm.login          # log in, then test the connection
python -m odta.broker.paytm.login --check  # only test the saved login
```

Paytm Money has no candle history. The agent records its own candles from live prices, for the main
indices and every stock with options, so 5 and 15-minute candles exist only for the times it was
running. Start it before 09:15. The candles, the instrument list and the daily login are kept in
`.odta` in your home folder.

**Angel One** needs its MCP server:

```bash
git submodule update --init
```

### 4. Configure

Edit `config.yaml`:

```yaml
llm:
  model: "gemini-3.6-flash"  # Or any ADK-compatible model
database:
  path: "./data/stocks.duckdb"
broker:
  name: "indmoney"   # indmoney | paytm_money | angel_one
  mcp_server_path: "./angel-one-mcp-server"
guardrails:
  max_daily_loss: 5000
  max_open_positions: 2
  max_lots_per_order: 1
  square_off_time: "15:00"
news:
  source: "nse_filings"   # nse_filings | google_search
monitor:
  enabled: true
  host: "127.0.0.1"
  port: 8765
mode: "paper"   # paper | live
```

**News.** `nse_filings` is free and needs no key: company announcements, board meeting dates, results
filings and ex-dates, from NSE. It has no press, analyst, sector or global news. In the morning it
also misses most filings made after about 16:30 the day before, and the agent is told so.
`google_search` covers the wider news, but needs billing on the Gemini API key's project.

### 5. Build the market database

```bash
python -m odta.market_data
```

This builds `data/stocks.duckdb` from NSE's public end-of-day files: prices from January 2025
(adjusted for splits, bonuses and demergers), index levels, lot sizes per expiry month, sectors
and the F&O ban list. The first run takes several minutes. Run it again at any time to add what
is new; `main.py` also does this at the start of each trading day. Close the agent first, because
only one program can write to the database.

NSE offers this data for information and personal use, so do not commit or share the database.

## Usage

### Run the agent

```bash
python main.py
```

### Get NIFTY signals

`universe: "nifty"` in `config.yaml` limits the agent to NIFTY index options, in paper mode. Fixed
rules calculate each signal from closed candles, with its entry, stop-loss, target and exit rule. The
signals alone need only the INDmoney login, no Gemini key:

```bash
python -m odta.nifty_signals
```

Five specialist agents, all in code, answer one question each: levels, market state, fake move, entry and
exit pair, and risk. A coordinator turns the answers into one decision. The entry and exit pair at the
5-day and monthly levels is shown only, because it lost money in its test.

It prints ENTER, HOLD or NO_TRADE, and writes `~/.odta/signals/latest.json` and one line per entry or
exit in `~/.odta/signals/YYYY-MM-DD.jsonl`. It places no order. No setup has made reliable money
after costs, so use the signals for paper trading only. Do not run it next to `main.py`, which
already writes the same files.

**The 7 heaviest stocks.** In market hours, about every 5 minutes, it reads futures and option open interest
of the 7 heaviest Nifty stocks, puts each in a CALL, PUT or neutral group, and weights them into one answer
next to Nifty's own. The result is in `heavyweights.json`, and the day's readings in
`YYYY-MM-DD-heavyweights.jsonl`. It is information only: in the test it did not show Nifty's next move
(`docs/strategies/heavyweights.md`). `python -m odta.nifty_signals --top7` prints one reading at any time,
also next to `main.py`.

**When it trades.** Only at 55% confidence or more, and only if the rule made a profit on average in its test.
The limit is `LIMIT` in `odta/monitor/confidence.py`. A signal below it is shown as SKIP and recorded to its
exit, and the agent does not buy it, not even on paper. No rule reaches the limit now.

**Log of signals at 55% confidence or above.** Two tables in `~/.odta/signals` open in Excel:

- `signal-log.csv`: one row per signal at 55% or above, by date, with entry, stop-loss, exit, result, and the
  market at the entry: Nifty, trend, support, resistance, India VIX, option chain and open interest.
- `market-log.csv`: one row per day with the same market details, the number of signals and the highest
  confidence, so a day without such a signal is on record too.

Confidence is the rule's win rate in its backtest after costs. The highest is 45% now, so
`signal-log.csv` stays empty until a rule tests better. `python -m odta.signal_log` rebuilds both tables.

### Watch the paper trades on a live chart

In paper mode, `python main.py` also serves a chart page. Open <http://127.0.0.1:8765> on the same
computer. It shows, for each trade, the option's candles with the entry, every stop-loss level,
the target, the exit and the P&L before charges.

- **Stop-loss:** the agent records its stop with `set_stop_loss`. The system checks
  the price about every 10 seconds and sells the paper position at or below that level. The fill is
  the price it saw, which can be below the stop. This is for paper mode only: live mode has no
  automatic stop. The page says so when a position has no stop.
- **Support and resistance:** the nearest one of each on NIFTY 50, NIFTY BANK, the watchlist and
  the traded stocks, from today's closed 5-minute candles, so from about 09:40. The previous day's
  high and low are shown when they are near. The agent trades stock options only, so the index
  charts never show an entry, stop or exit.
- **Likely fake moves:** a small dip below the last support that recovers, or the mirror case above
  resistance, in NIFTY 50, NIFTY BANK, the watchlist and the traded stocks. Each one is
  highlighted on the page and in the agent's window for 15 minutes. **Turn on pop-ups** also shows
  it as a desktop notification. They are information only (rules and test:
  `odta/monitor/fake_moves.py`).
- **On your phone:** set `monitor.host` to `"0.0.0.0"` in `config.yaml`, allow Python through the
  firewall for private networks, and open `http://<computer's address>:8765` on the same Wi-Fi.
  The page has no password, so do not do this on a public network.
- **Later:** each day's chart is saved in `.odta/charts` in your home folder.

### Interactive debugging with ADK Web UI

```bash
adk web adk_apps
```

### Run tests

```bash
pytest tests/ -v
```

### Clean test data from database

After testing runs, clean runtime tables (trade_diary, decision_log, paper_positions) while preserving market data:

```bash
# Interactive mode (with confirmation)
python cleanup_db.py

# Preview without deleting
python cleanup_db.py --dry-run

# Force mode (skip confirmation)
python cleanup_db.py --force
```

This script deletes all test/runtime data but preserves reference tables (fno_stocks, daily_ohlcv, index_ohlcv, ban_list).

## Project Structure

```
odta/
├── agents/          # ADK agent definitions (root, trader, pre_market, news, eod, loop_controller)
├── tools/           # Native Python tools (sql, greeks, indicators, charts, sentiment, diary, logger)
├── monitor/         # Live chart page of the paper trades, and fake move warnings
├── risk/            # Risk manager callback (before_tool_callback)
├── prompts/         # System prompts (dynamic instruction functions)
├── db/              # DuckDB connection + schema
├── models/          # Pydantic models (config, trade)
└── utils/           # Time helpers, logging
```

## Risk Guardrails (Hardcoded, Non-Overridable)

| Rule | Value |
|------|-------|
| Max daily loss | Rs 5,000 |
| Max open positions | 2 |
| Max lots per order | 1 |
| Square off time | 3:00 PM IST |
| Banned securities | Enforced |

## Angel One Integration

The broker API is integrated via the [Angel One MCP Server](https://github.com/bhavesh0009/angel-one-mcp-server) as a git submodule. ADK connects to it using `McpToolset` with `StdioConnectionParams`:

- **Paper mode**: MCP server runs with `DRY_RUN_MODE=true` — real market data, simulated execution
- **Live mode**: Set `DRY_RUN_MODE=false` and `mode: "live"` in config

Available MCP tools: `place_order`, `modify_order`, `cancel_order`, `get_positions`, `get_order_book`, `get_ltp_data`, `get_candle_data`, `get_option_greek`, `search_scrip`, and more.

## Documentation

- [Product Requirements (PRD)](docs/PRD.md)
- [Technical Implementation](docs/TECHNICAL_IMPLEMENTATION.md)
