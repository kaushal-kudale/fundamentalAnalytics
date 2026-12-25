#!/usr/bin/env python3
"""
Main entry point for running the Finance Daily Pipeline.
Designed for execution via Antigravity automations or environments with gdrive/gsheets CLIs.
"""

import sys
import time
from datetime import datetime

from tasks.common import check_clis, load_stocks
from tasks import Bronze1, Bronze2, Bronze3, screener, zerodha


def main():
    start_time = time.time()
    print("==================================================")
    print(f"Starting Finance Pipeline Run at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("==================================================")

    # 1. Verify Antigravity Google CLIs are available
    try:
        check_clis()
        print("gdrive and gsheets CLIs verified.")
    except Exception as e:
        print(f"CRITICAL ERROR: Failed to connect to Google Services: {e}", file=sys.stderr)
        sys.exit(1)

    # 2. Load existing stocks database from Google Sheet
    stocks_df = load_stocks()

    # 3. Bronze1: Ingest & deduplicate market category stocks
    try:
        t0 = time.time()
        stocks_df = Bronze1.run(df=stocks_df)
        print(f"Bronze1 completed in {round(time.time() - t0, 2)}s.")
    except Exception as e:
        print(f"ERROR in Bronze1: {e}", file=sys.stderr)

    # 4. Bronze2: Fetch HTML pages for stocks due for updates
    try:
        t0 = time.time()
        Bronze2.run(df=stocks_df)
        print(f"Bronze2 completed in {round(time.time() - t0, 2)}s.")
    except Exception as e:
        print(f"ERROR in Bronze2: {e}", file=sys.stderr)

    # 5. Bronze3: Parse fundamentals, quarters, P&L, margins, FII trends
    try:
        t0 = time.time()
        stocks_df = Bronze3.run(df=stocks_df)
        print(f"Bronze3 completed in {round(time.time() - t0, 2)}s.")
    except Exception as e:
        print(f"ERROR in Bronze3: {e}", file=sys.stderr)

    # 6. Screener: Compute WAGR, PEG, Normal_Score & Publish to Google Sheets
    try:
        t0 = time.time()
        stocks_df = screener.run(df=stocks_df)
        print(f"Screener completed in {round(time.time() - t0, 2)}s.")
    except Exception as e:
        print(f"ERROR in Screener: {e}", file=sys.stderr)

    # 7. Zerodha: Portfolio, contract notes, dividends, capital gains, XIRR
    try:
        t0 = time.time()
        zerodha.run(stocks_df=stocks_df)
        print(f"Zerodha completed in {round(time.time() - t0, 2)}s.")
    except Exception as e:
        print(f"ERROR in Zerodha: {e}", file=sys.stderr)

    total_duration = round(time.time() - start_time, 2)
    print("==================================================")
    print(f"Pipeline finished successfully in {total_duration}s.")
    print("==================================================")


if __name__ == '__main__':
    main()
