import asyncio
import os
from datetime import datetime

from dotenv import load_dotenv
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from odta.broker.indmoney import login as indmoney_login
from odta.broker.indmoney.session import IndmoneyError
from odta.broker.paytm import session as paytm_session
from odta import companions
from odta.agents.root_agent import build_root_agent
from odta.models.config import load_config
from odta.monitor.trade_chart import TradeMonitor
from odta.db.schema import initialize_database
from odta.market_data import MarketDataError, refresh as refresh_market_data
from odta.risk.instruments import largest_lot_size
from odta.risk.stop_watcher import StopWatcher
from odta.stock_signals import StockSignals
from odta.utils.logger import setup_logger
from odta.constants import IST, StateKeys, DEFAULT_MONITORING_INTERVAL


async def main():
    load_dotenv()
    config = load_config()
    if config.broker.name == "paytm_money":
        try:
            paytm_session.load()
        except paytm_session.LoginRequired as e:
            raise SystemExit(str(e))
    elif config.broker.name == "indmoney":
        try:
            indmoney_login.start_check()
        except IndmoneyError as e:
            raise SystemExit(str(e))

    # Setup logger with timestamped log file
    timestamp = datetime.now(IST).strftime("%Y-%m-%d_%H%M%S")
    log_file = f"logs/run_{timestamp}.log"
    logger = setup_logger(log_file=log_file)

    print(f"{'='*80}")
    print(f"ODTA Session Started: {datetime.now(IST).strftime('%Y-%m-%d %H:%M:%S IST')}")
    print(f"Log File: {log_file}")
    print(f"Mode: {config.mode.upper()}")
    print(f"{'='*80}\n")

    opened = {}
    if config.mode == "paper" and config.universe == "nifty":
        opened = companions.start(config.companions)

    # Add the latest prices, lot sizes and ban list from NSE
    try:
        result = refresh_market_data(config.database.path)
        logger.info(f"Market data up to {result['last']}, ban list for {result['ban_date']}")
        if result["ban_date"] != datetime.now(IST).date():
            logger.warning("The F&O ban list is not for today. Banned stocks may not be rejected.")
    except MarketDataError as e:
        logger.warning(f"Market data was not refreshed, using what is stored: {e}")

    # Initialize database (create new tables if needed)
    initialize_database(config.database.path)
    logger.info(f"Database initialized: {config.database.path}")

    companions.warn_about_stopped(opened)

    if largest_lot_size() == 0:
        logger.warning("No lot sizes in the database: every order will be rejected.")

    # Build agent tree
    root_agent = build_root_agent()
    logger.info("Agent tree built successfully")

    # Setup ADK runner
    session_service = InMemorySessionService()
    runner = Runner(
        agent=root_agent,
        app_name="odta",
        session_service=session_service,
    )

    # Create session with initial state
    today = datetime.now(IST).strftime("%Y-%m-%d")

    session = await session_service.create_session(
        app_name="odta",
        user_id="trader",
        state={
            StateKeys.TRADE_DATE: today,
            StateKeys.APP_MODE: config.mode,
            StateKeys.APP_MAX_DAILY_LOSS: config.guardrails.max_daily_loss,
            StateKeys.APP_MAX_OPEN_POSITIONS: config.guardrails.max_open_positions,
            StateKeys.APP_MAX_LOTS_PER_ORDER: config.guardrails.max_lots_per_order,
            StateKeys.APP_SQUARE_OFF_TIME: config.guardrails.square_off_time,
            StateKeys.DAILY_PNL: 0,
            StateKeys.OPEN_POSITIONS_COUNT: 0,
            StateKeys.MONITORING_INTERVAL: DEFAULT_MONITORING_INTERVAL,
            StateKeys.PHASE: "pre_market",
        },
    )

    print(f"=== ODTA Starting | {today} | Mode: {config.mode.upper()} ===")
    logger.info(f"Session created: {session.id} | Mode: {config.mode}")

    async def read_watchlist():
        current = await session_service.get_session(
            app_name="odta", user_id="trader", session_id=session.id
        )
        return current.state.get(StateKeys.WATCHLIST)

    stop_watcher = None
    if config.mode == "paper":
        stop_watcher = StopWatcher(root_agent.find_agent("square_off").book)
        stop_watcher.start()

    signal_task = None
    if signals := root_agent.find_agent("square_off").nifty_signals:
        # The agent opens the broker connection, as for the stop watcher.
        book = root_agent.find_agent("square_off").book
        signal_task = asyncio.create_task(signals.run(ready=lambda: book.is_connected))

    stock_task = None
    if config.stock_signals.enabled and config.mode == "paper" and config.broker.name == "indmoney":
        stock_book = root_agent.find_agent("square_off").book
        stock_signals = StockSignals(stock_book.call, config.stock_signals.capital)
        stock_task = asyncio.create_task(stock_signals.run(ready=lambda: stock_book.is_connected))

    monitor = None
    if config.monitor.enabled and config.mode == "paper":
        monitor = TradeMonitor(root_agent.find_agent("square_off").book, config, read_watchlist)
        monitor.start()

    # Kick off the trading day
    content = types.Content(
        role="user",
        parts=[
            types.Part(
                text=f"Begin trading day. Date: {today}. Time: {datetime.now(IST).strftime('%H:%M')} IST."
            )
        ],
    )

    try:
        async for event in runner.run_async(
            user_id="trader",
            session_id=session.id,
            new_message=content,
        ):
            # Debug: log all events
            logger.debug(f"Event: author={event.author}, is_final={event.is_final_response()}, has_content={bool(event.content)}")

            # Log all agent outputs
            if event.content and event.content.parts:
                for part in event.content.parts:
                    if hasattr(part, "text") and part.text:
                        full_text = part.text
                        # Print full text to console
                        print(f"\n{'='*80}\n[{event.author}]\n{'='*80}")
                        print(full_text)
                        print('='*80 + '\n')
                        # Log full text to file for complete audit trail
                        logger.info(f"[{event.author}] {full_text}")

            # Only break when the root agent (daily_session) completes
            # Not when individual sub-agents finish
            if event.is_final_response():
                if event.author == "daily_session":
                    print(f"\n=== ODTA Day Complete | Final output from: {event.author} ===")
                    if event.content and event.content.parts:
                        final_text = event.content.parts[0].text
                        print(final_text)
                        logger.info(f"Final: {final_text}")
                    break
                else:
                    logger.info(f"Sub-agent {event.author} completed, continuing to next agent...")
    except Exception:
        # An LLM or network error must not leave positions open for the rest of the day.
        logger.exception("Session failed. Squaring off open positions.")
        result = await root_agent.find_agent("square_off").book.square_off_all()
        logger.info(f"Square-off after failure: {result}")
        raise
    finally:
        if stop_watcher:
            await stop_watcher.stop()
        if stock_task:
            stock_task.cancel()
            await asyncio.gather(stock_task, return_exceptions=True)
        if signal_task:
            signal_task.cancel()
            await asyncio.gather(signal_task, return_exceptions=True)
            try:  # so that the 15:00 exits are in the signal file
                await asyncio.wait_for(signals.check(), 30)
            except Exception as e:
                logger.warning(f"Last NIFTY signal check failed: {e}")
        if monitor:
            await monitor.stop()

    print(f"=== ODTA Shutdown | {today} ===")
    logger.info("ODTA shutdown complete")


if __name__ == "__main__":
    asyncio.run(main())
