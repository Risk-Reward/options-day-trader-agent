# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

An autonomous AI agent that day-trades stock options on the Indian NSE F&O market. Built on Google ADK (Agent Development Kit) with Gemini models, using a hierarchical agent architecture for market analysis, trading execution, and risk management.

## Key Commands

### Development Setup
```bash
# Initial setup
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
git submodule update --init  # Initialize Angel One MCP server

# Environment configuration
cp .env.example .env
# Edit .env with API keys (GOOGLE_API_KEY, ANGEL_ONE_*)
# Edit config.yaml with database path and preferences
```

### Database Initialization
```bash
# Build the market database from NSE files, or add the missing days
python -m odta.market_data

# Initialize or migrate database schema
python -c "from odta.db.schema import initialize_database; initialize_database('path/to/stocks.duckdb')"
```

### Running the Agent
```bash
# Production run (executes full trading day)
python main.py

# Interactive debugging with ADK Web UI
adk web adk_apps

# Direct ADK run (if adk_apps/agent.py exists)
adk run adk_apps
```

### Testing
```bash
# Run all tests
pytest tests/ -v

# Run specific test file
pytest tests/test_sql_agent.py -v

# Run with coverage
pytest tests/ -v --cov=odta --cov-report=html
```

### Code Quality
```bash
# Format and lint
ruff check odta/
ruff format odta/
```

## Architecture Overview

The system uses a hierarchical **Google ADK agent tree** with sequential and loop agents:

### Agent Hierarchy
```
daily_session (SequentialAgent)
├── pre_market_agent (SequentialAgent)
│   ├── diary_reader → Reads trade_diary, extracts learnings
│   ├── market_scanner → Queries DuckDB, analyzes market regime
│   ├── news_agent → NSE company filings, or Google Search (`news.source`)
│   └── watchlist_finalizer → Consolidates to 2-5 stocks
│
├── market_gate (BaseAgent) → Waits for 09:15
│
├── trading_loop (LoopAgent, max 400 iterations)
│   ├── loop_controller (BaseAgent) → Runs first: sleep, time check, P&L check
│   └── trader_agent (LlmAgent) → Primary trading brain
│   │   Tools: broker MCP, SQL, indicators, greeks, charts, diary, logger
│       Callbacks: RiskManager.before_tool (blocks violations), after_tool (records paper fills)
│
├── square_off (BaseAgent) → Closes every open position, no LLM
│
└── eod_agent (LlmAgent) → Write diary, summary
```

### Critical Concepts

**ADK Agent Entry Points:**
- `odta/agents/agent.py` exports `root_agent` for `adk web` and `adk run` commands
- `main.py` provides full production orchestration with ADK Runner + session management
- Both initialize database via `odta.db.schema.initialize_database()`

**Broker Integration:**
- `broker.name` in config.yaml picks the broker: `indmoney`, `paytm_money` or `angel_one`. All are MCP servers with the same tool names, and option symbols in Angel One's form (RELIANCE24FEB263000CE), which `odta/risk/instruments.py` parses

*Paytm Money* (`odta/broker/paytm/`, paper mode only):
- `login.py` is the daily browser login. `session.py` stores only the read and feed tokens, never the one that can place orders
- `server.py` is the MCP server. `place_order` is always simulated: do not add an order call here without the owner's approval
- `candles.py` records one-minute bars from the live feed, because Paytm Money has no candle history. Incomplete candles are reported as such
- Files are kept in `~/.odta` (override with `ODTA_HOME`)

*INDmoney* (`odta/broker/indmoney/`, paper mode only):
- `server.py` subclasses the Paytm Money broker and serves the same tools, so `place_order` is simulated here too. A change to the Paytm Money server changes both
- `login.py` asks for the TOTP code daily. The owner chose to keep the MPIN in the Windows password store (`keyring`). Never store the TOTP secret. That token could place orders (INDmoney has no read-only one), so never add an order call without the owner's approval
- Candles come from INDmoney's history. `symboltoken` is INDmoney's scrip code, such as `NFO_51011`

*Angel One*:
- Angel One API accessed via MCP (Model Context Protocol) server
- Git submodule: `angel-one-mcp-server/`
- Connection: `McpToolset` with `StdioConnectionParams` spawning Python subprocess
- Paper mode: `DRY_RUN_MODE=true` (real data, simulated execution)
- Live mode: `DRY_RUN_MODE=false` + `mode: "live"` in config.yaml

**What the agent trades** (`universe` in config.yaml):
- `stocks`: F&O stock options, as in the tree above
- `nifty`: NIFTY index options only. Paper mode and INDmoney only, which `AppConfig` enforces. There is no pre-market research, and the trader's model is called only while there is a new entry signal
- `odta/nifty_signals.py` calculates the signals with fixed rules and no model, and writes `latest.json` and `YYYY-MM-DD.jsonl` in `~/.odta/signals`. It also runs alone: `python -m odta.nifty_signals`. The chart and the chat alerts read these files, so keep the field names
- `odta/strategy/nifty_setups.py` holds the rules. They match the backtests in the playbook skill, so change one only with a new backtest
- `odta/strategy/nifty_team.py` holds five specialist agents: levels, market_state, fake_move, pair and risk. `nifty_signals.py` coordinates them. `odta/strategy/option_chain.py` is a sixth: it says whether the option chain is for, against or mixed, is recorded with each signal, and blocks nothing because it failed its test. `odta/strategy/heavyweights.py` is a seventh: it puts the 7 heaviest stocks in a CALL, PUT or neutral group and weights them, next to Nifty's own reading. It failed its test too, so it only informs. Update its weights from NSE's monthly factsheet. Each has a skill in `odta/skills/nifty-*`. They are plain code on purpose, so that signals do not depend on Gemini
- A signal is `tradable`, and so can be bought, only at 55% confidence or above with a positive average result (`takeable` in `odta/monitor/confidence.py`, the owner's rule for Nifty and shares). Others are recorded to their exit as `tradable: false` and never bought, also not on paper
- `entry_exit_pair` lost money in its test. It is shown with `tradable: false` and must not be bought
- `odta/signal_log.py` keeps `signal-log.csv` (signals at 55% confidence or above) and `market-log.csv` (one row per day). Both are rebuilt from the day files in `~/.odta/signals`. Never raise a confidence to fill the log: the numbers in `odta/monitor/confidence.py` change only with a new backtest
- `RiskManager` accepts a NIFTY buy only for a current signal, once per signal, and records the stop in the same step. `nifty.entries: none` shows signals and buys nothing

**NIFTY 50 shares** (`stock_signals` in config.yaml):
- `odta/stock_signals.py` runs the FADE, STACK and PIVOT rules on the 50 shares after every five-minute candle, next to the NIFTY signals. It also runs alone: `python -m odta.stock_signals`. Files: `stocks-latest.json` and `YYYY-MM-DD-stocks.jsonl` in `~/.odta/signals`
- `odta/strategy/stock_setups.py` holds the share list, the tested win rates and the INDmoney costs. Every rule lost money on shares (`docs/strategies/nifty50_stocks.md`), so nothing buys from these signals

**Risk Guardrails (Hardcoded, Non-Overridable):**
- Enforced in `odta/risk/callbacks.py` via `before_tool_callback` on trader_agent
- Blocks new entries if: daily loss >= Rs 5,000 OR 2 positions are open. A sell that closes a position is never blocked by a limit
- Positions and P&L come from `odta/risk/position_book.py` (paper table marked to the last price, or broker books), never from the LLM
- Quantity is in shares and is checked against `fno_lots` (or `fno_stocks.lot_size` if a stock has no monthly lots); a missing lot size rejects the order
- Critical: callbacks run BEFORE broker tools, not after

**Data Flow:**
- DuckDB at `config.database.path` contains: `fno_stocks`, `ban_list`, `trade_diary`, `decision_log`, `paper_positions`, `paper_stops` (every stop-loss level the trader set with `set_stop_loss`; the stop watcher sells there)
- `odta/market_data.py` builds `fno_stocks`, `fno_lots` (lot size per expiry month), `daily_ohlcv` (adjusted, rebuilt on each refresh), `index_ohlcv` and `ban_list` from NSE files. `main.py` refreshes them at startup
- `nse_daily_raw` holds prices as published. `price_adjustments` holds the split, bonus and demerger factors
- Agent reads `fno_stocks` via `sql_agent` tool for market analysis
- Agent writes to `trade_diary` (EOD), `decision_log` (throughout), `paper_positions` (paper mode only)

## Code Structure

**odta/agents/**: ADK agent definitions
- `root_agent.py` - Builds agent tree hierarchy
- `pre_market.py` - Sequential pre-market analysis (diary, scanner, news, watchlist)
- `trader.py` - Main LlmAgent with all tools + risk callback
- `loop_controller.py` - BaseAgent for time/P&L checks, adaptive sleep logic
- `eod.py` - End-of-day square off and diary writing
- `llm.py` - The Gemini model of every agent. It retries overloads (503), timeouts and per-minute quotas. If they last, or the daily quota is used up, the agent's turn is skipped, and the loop, stops and square-off go on. The trader does not trade without a watchlist
- `news.py` - Isolated LlmAgent for news. `news.source` picks `nse_filings` (default, free) or `google_search` (needs a billed Gemini key, and must be in a separate agent)

**odta/tools/**: Native Python tools (not MCP)
- `sql_agent.py` - Natural language → SQL → DuckDB query execution
- `indicators.py` - pandas-ta wrapper for technical indicators
- `greeks.py` - Option pricing (Black-Scholes, greeks calculation)
- `charts.py` - mplfinance + Gemini Vision for chart analysis
- `trade_diary.py` - Read/write trade_diary table
- `decision_logger.py` - Log all agent decisions to decision_log table
- `paper_tracker.py` - Track simulated positions in paper mode
- `market_sentiment.py` - Sentiment analysis utilities
- `company_news.py` - Company filings from NSE's daily files and feeds, no key. Hours it cannot see are returned in `not_covered`. Do not use Google News feeds here: their terms allow personal feed readers only
- `live_market.py` - Live NIFTY, BANKNIFTY, India VIX, sectors and breadth from NSE's MCP server (cash market only, no key). Values older than 5 minutes are withheld. NSE's second server (daily price history) is not used: its prices are unadjusted, and `odta/market_data.py` already loads the same files

**odta/risk/**: Risk management
- `stop_watcher.py` - Sells a paper position at its recorded stop, checked every 10 seconds next to the agent. Started by `main.py` in paper mode only, so not under `adk web`
- `callbacks.py` - `before_tool_callback` function for trader_agent (blocks violations)

**odta/monitor/**: Live chart of the paper trades (started by `main.py`, paper mode only)
- `trade_chart.py` - Reads trades and candles, serves `page.html`, saves one page per day in `~/.odta/charts`. It runs in the agent's process because DuckDB allows one, only reads, and must never stop trading
- `indmoney_chart.py` - `chart.bat`: opens INDmoney's own public Nifty chart in Edge (separate profile, not signed in) and draws levels and signals from `~/.odta/signals`. Never make it sign in or click anything
- `pair_plan.py` - Today's paper entries and exits for that chart, by the rules of `pair_all` in `docs/strategies/entry_exit_pair.md`. That test lost money, so nothing may buy from it
- `possible_entries.py`, `confidence.py` - Entries that could still come, each with the win rate of its rule's backtest. Only at `LIMIT` (55%) or above and with a profit on average is one marked TAKEABLE (the owner's rule). Change a number only with a new backtest
- `fake_moves.py` - Marks likely fake breaks of support or resistance (inducement). Information only: tested, no edge. Do not use it for entries

**odta/companions.py**: opens the INDmoney chart and Zone desk beside the agent, each as its own process. It must never raise

**odta/zones/**: Zone desk, an app with its own backend and frontend (`zones.bat`, port 8770, PIN for other devices)
- `rules.py` - Order blocks, liquidity, traps and the strength score. They failed their test (`docs/strategies/order_blocks.md`), so nothing may buy from them
- `desk.py` - Keeps 220+ shares up to date. Writes `zones.json` in `~/.odta/signals`, from which the INDmoney chart draws the same order blocks
- `agent.py` - Reads the agent's files and the chart's `plan.json`, and makes the one final conclusion. It calculates no signal
- `app/` - React source on Astryx. After a change: `npm install --ignore-scripts && npm run build` there, and commit `web/`, because the laptop has no Node

**odta/prompts/**: System prompts (dynamic instruction functions)
- Return strings that get injected into agent `instruction` parameter
- Access session state via closure over `config`

**odta/skills/**: ADK skills the trader loads at run time with `load_skill`
- `index-option-playbook/` - Tested index option setups, the cost check, and signals to log
- `nifty-*/` - What each agent behind the NIFTY signals does. Loaded with `universe: nifty` only

**odta/db/**: Database layer
- `schema.py` - DDL for sequences and tables, migration logic
- Uses DuckDB sequences for auto-increment IDs

**odta/models/**: Pydantic models
- `config.py` - AppConfig, GuardrailsConfig, etc. (loaded from config.yaml)
- `trade.py` - Trade, Position models

**odta/utils/**: Utilities
- `time_helpers.py` - IST timezone, market hours checks
- `logger.py` - Structured logging setup
- `json_helpers.py` - JSON serialization utilities

## Important Patterns

**Session State Management:**
- ADK sessions store: `trade_date`, `daily_pnl`, `open_positions_count`, `phase`, `monitoring_interval`
- `daily_pnl` and `open_positions_count` are written by the risk manager and loop controller. The LLM has no tool to write them
- BaseAgents write state through `EventActions(state_delta=...)`
- Loop controller reads state to determine sleep duration

**Tool Callback Pattern:**
```python
# In trader.py
# risk_manager is a RiskManager, built in root_agent.py

trader = LlmAgent(
    name="trader_agent",
    tools=[...],
    before_tool_callback=risk_manager.before_tool,  # Runs BEFORE tool execution
    after_tool_callback=risk_manager.after_tool,  # Records paper fills
)
```

**SQL Agent Tool:**
- Agent calls `sql_agent(question="...")` with natural language
- Tool converts to SQL, executes on DuckDB, returns results
- Understands schema: `fno_stocks`, `ban_list`, `trade_diary`, etc.
- Used heavily in pre_market_agent for market analysis

**Chart Analysis:**
- `charts.generate_chart()` creates mplfinance chart, saves to /tmp
- Returns base64-encoded PNG
- Agent can pass to Gemini Vision for analysis (multimodal)

**Paper Mode vs Live Mode:**
- Config: `mode: "paper"` or `mode: "live"`
- Paper: MCP server runs with `DRY_RUN_MODE=true`, writes to `paper_positions` table
- Live: MCP server executes real orders via Angel One API
- Risk guardrails active in both modes

## Testing Patterns

Tests use pytest with fixtures for:
- Mock DuckDB connections
- Mock ADK agent contexts
- Sample market data

Test files mirror source structure:
- `tests/test_sql_agent.py` → `odta/tools/sql_agent.py`
- `tests/test_risk_callbacks.py` → `odta/risk/callbacks.py`

## Configuration Files

**config.yaml** (user-editable):
```yaml
llm:
  model: "gemini-3.6-flash"  # Or any ADK-compatible model
database:
  path: "./data/stocks.duckdb"
broker:
  name: "indmoney"  # or "paytm_money" or "angel_one"
  mcp_server_path: "./angel-one-mcp-server"
guardrails:
  max_daily_loss: 5000
  max_open_positions: 2
  max_lots_per_order: 1
  square_off_time: "15:00"
  pre_market_start: "08:45"
universe: "nifty"  # or "stocks"
nifty:
  entries: "signals"  # or "none"
news:
  source: "nse_filings"  # or "google_search"
mode: "paper"  # or "live"
```

**.env** (secrets, never commit):
- `GOOGLE_API_KEY` - Gemini API key
- `PAYTM_API_KEY`, `PAYTM_API_SECRET` - Used by the Paytm Money login only
- `INDMONEY_CLIENT_ID` - Optional: the INDmoney login asks for it once and keeps it in `~/.odta`. `INDMONEY_ACCESS_TOKEN` is the alternative without TOTP
- `ANGEL_ONE_*` - Broker credentials (used by MCP server subprocess)
- `DRY_RUN_MODE` - "true" for paper, "false" for live (also set in config.yaml mode)

## Common Gotchas

1. **Database must exist before running**: Run `python -m odta.market_data` first. If NSE cannot be reached at startup, `main.py` continues with the stored data and logs a warning.

2. **MCP server as git submodule**: Changes to Angel One MCP server code require committing in submodule repo, then updating parent repo reference.

3. **ADK isolation for Google Search**: Due to ADK limitations, the `news_agent` must be a separate agent from `market_scanner` to use Google Search grounding.

4. **Risk callbacks are async**: ADK awaits them. It also runs the tool calls of one LLM turn in parallel, so `RiskManager` tracks orders in flight.

5. **Loop controller logic**: Must return control to LoopAgent by NOT calling any tools itself. Only updates state and returns text.

6. **Chart paths in /tmp**: Generated charts are temporary files, clean up after analysis.

7. **Session state keys**: Use namespaced keys like `app:mode` for config values to avoid collisions with agent state.

## ADK-Specific Constraints

- **Agent types**: SequentialAgent (linear), LoopAgent (repeating), LlmAgent (reasoning), BaseAgent (custom logic)
- **Tool visibility**: Tools declared on an agent are only available to that agent, not children
- **State scope**: Session state is shared across all agents in the tree
- **MCP toolsets**: Connected via stdio subprocess, must specify `cwd` and `env` correctly
- **Prompt engineering**: Use `instruction` parameter (static) and `dynamic_instruction_fn` (state-dependent)

## Dependencies

Key libraries:
- `google-adk` - Agent orchestration framework
- `google-genai` - Gemini API client
- `duckdb` - Embedded analytical database
- `pandas-ta` - Technical analysis indicators
- `mplfinance` - Financial charting
- `pydantic` - Configuration validation
- `mcp` - Model Context Protocol for tool servers

## Documentation

- [PRD](docs/PRD.md) - Product requirements
- [Technical Implementation](docs/TECHNICAL_IMPLEMENTATION.md) - Architecture details
- [Progress](docs/PROGRESS.md) - Development status
