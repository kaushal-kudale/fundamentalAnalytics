# Fundamental Analytics Pipeline & Portfolio Tracker

An automated serverless data pipeline and investment tracker running daily via **Antigravity Automations**.

The pipeline scrapes fundamental financial data for Indian equities from [Screener.in](https://www.screener.in), calculates custom growth and valuation metrics (WAGR, PEG, Normal Score), ingests trade contract notes and dividend statements from **Zerodha**, computes realized/unrealized capital gains with annualized return (**XIRR**), and syncs reporting to **Google Sheets**.

Persistent state is stored automatically in Google Sheets inside your `Finance/` Google Drive folder—requiring **zero external database or cloud compute costs**.

---

## Architecture Overview

```
                      ┌──────────────────────┐
                      │    Screener.in       │
                      └──────────┬───────────┘
                                 │
                 ┌───────────────┴───────────────┐
                 ▼                               ▼
          ┌─────────────┐                 ┌─────────────┐
          │   Bronze1   │                 │   Bronze2   │
          │ (Scrape     │                 │ (Fetch HTML │
          │  Companies) │                 │  Pages)     │
          └──────┬──────┘                 └──────┬──────┘
                 │                               │
                 │       All Stocks Sheet        ▼
                 └───►  (Google Sheets) ◄──┌─────────────┐
                                           │   Bronze3   │
                                           │ (Parse      │
                                           │  Metrics)   │
                                           └─────────────┘
                                                 │
                                                 ▼
                                          ┌─────────────┐
                                          │   screener  │
                                          │ (WAGR, PEG  │
                                          │  & Scores)  │
                                          └──────┬──────┘
                                                 │
   ┌───────────────────────┐                     ▼
   │  Google Drive Files   │             ┌───────────────┐
   │ (Zerodha Trades,      ├────────────►│    zerodha    │
   │  Dividends, Holdings) │             │ (XIRR & Gains)│
   └───────────────────────┘             └───────┬───────┘
                                                 │
                                                 ▼
                                        ┌─────────────────┐
                                        │  Google Sheets  │
                                        │  Dashboards     │
                                        └─────────────────┘
```

### Pipeline Tasks
1. **Bronze1 (`tasks/Bronze1.py`)**: Crawls market categories on Screener.in, extracts symbols, LTP, and P/E, deduplicates symbols, and merges them into the **Screener Tracker** -> `All Stocks` Google Sheet.
2. **Bronze2 (`tasks/Bronze2.py`)**: Identifies stocks due for fundamental updates (upcoming reporting dates or monthly refresh) and downloads company HTML pages into a temporary cache.
3. **Bronze3 (`tasks/Bronze3.py`)**: Parses fundamentals (Market Cap, P/E, 52W High/Low, ROCE, ROE), quarterly results, historical Profit & Loss, Net Profit Margins (NPM), and Foreign Institutional Investor (FII) holding changes.
4. **Screener (`tasks/screener.py`)**: Calculates Weighted Average Growth Rates (`WAGR_Sales`, `WAGR_Profit`), Price/Earnings to Growth (`PEG`), and Normalized Price Range scores. Filters top candidates and updates Google Sheets (**Screener Tracker** -> `Stocks`).
5. **Zerodha (`tasks/zerodha.py`)**: Ingests trade contract notes, dividend statements, and `holdings.csv` from Google Drive, calculates realized/unrealized capital gains with annualized return (`XIRR`), and updates the **Personal Finance** Google Sheet.

---

## Google Drive Structure

Attach your `Finance/` folder in Antigravity (created sheets are stored directly inside it):

```
Finance/                                    (Attached Google Drive folder)
├── Screener Tracker                        (Google Sheet - auto-created on first run)
│   ├── Worksheet: Stocks                   (Filtered top investment candidates)
│   └── Worksheet: All Stocks               (Full 5,000+ stock database - auto-created)
├── Zerodha/                                (Optional - Zerodha task skips if missing)
│   ├── Dividend Statement/                 (Zerodha dividend Excel files)
│   ├── Contract Note/                      (Zerodha trade contract note Excel files)
│   └── holdings.csv                        (Zerodha holdings export)
└── Personal Finance                        (Google Sheet for portfolio tracking - auto-created)
```

---

## Antigravity Automation Setup

Do **not** run the full scraping pipeline inside the VM setup script—keep setup strictly for fast, idempotent repo cloning and dependency installation so the VM setup step does not time out.

### 1. Connected Plugins & Resources
- **Google Drive folder:** Attach your `Finance/` folder (found automatically by name—no environment variables required)
- **Plugins:** Connect **Google Drive** (`gdrive`) and **Google Sheets** (`gsheets`) *(no GitHub plugin required; the setup script clones the public repo directly)*

### 2. Project Setup Script (`Project Settings > Environment > Setup script`)
Paste this fast, idempotent script (runs at `/home/antigravity/env-setup.sh` on every new cloud VM):

```bash
#!/usr/bin/env bash
set -euo pipefail

REPO_URL="https://github.com/kaushal-kudale/fundamentalAnalytics.git"
APP_DIR="/home/antigravity/fundamentalAnalytics"

if [ -d "$APP_DIR/.git" ]; then
    git -C "$APP_DIR" pull --ff-only
else
    rm -rf "$APP_DIR"
    git clone --depth 1 "$REPO_URL" "$APP_DIR"
fi

python3 -m pip install -q --no-input -r "$APP_DIR/tasks/requirements.txt"
```

### 3. Automation Schedule & Prompt
- **Recommended schedule:** `CRON_TZ=Asia/Kolkata 0 5 * * *` (daily at 05:00 AM IST)
- **Automation prompt:**

```text
Run the Fundamental Analytics daily pipeline in /home/antigravity/fundamentalAnalytics and log all output unbuffered to /tmp/pipeline.log.

Steps:
1. Confirm the dependencies from tasks/requirements.txt are installed and that `gdrive` and `gsheets` CLIs are available on PATH.
2. Run each task sequentially with unbuffered Python output, teeing stdout/stderr to /tmp/pipeline.log (stopping immediately only if authentication/CLI checks fail, and continuing through later tasks if an individual task logs an error):
   - python3 -u -m tasks.Bronze1
   - python3 -u -m tasks.Bronze2
   - python3 -u -m tasks.Bronze3
   - python3 -u -m tasks.screener
   - python3 -u -m tasks.zerodha
   (Running the modules individually ensures `save_stocks()` persists state to Google Sheets `Finance/ -> Screener Tracker -> All Stocks` after Bronze1, Bronze3, and screener—not just at the end of the pipeline.)
3. After all tasks finish, check /tmp/pipeline.log for any `CRITICAL ERROR`, `ERROR in `, `ERROR:`, or traceback lines.
4. Reply concisely with the per-task status and duration, total stocks saved, and either a one-line success summary or the exact error lines.
```

> **Persistence between runs:** Each Antigravity cloud automation run starts in a fresh VM, so `/tmp/stocks_html` is only a within-run cache. Stock data is read and written directly to Google Sheets (`Finance/` → `Screener Tracker` → `All Stocks`), which is created automatically on the first run if missing.

---

## Running Manually

Requires the Antigravity `gdrive` and `gsheets` CLIs to be authenticated and available on `PATH`.

1. **Clone the repository**:
   ```bash
   git clone https://github.com/kaushal-kudale/fundamentalAnalytics.git
   cd fundamentalAnalytics
   ```

2. **Install dependencies**:
   ```bash
   python3 -m pip install -r tasks/requirements.txt
   ```

3. **Run the pipeline**:
   ```bash
   python3 -u -m tasks.Bronze1
   python3 -u -m tasks.Bronze2
   python3 -u -m tasks.Bronze3
   python3 -u -m tasks.screener
   python3 -u -m tasks.zerodha
   ```

---

## License

This project is licensed under the [MIT License](LICENSE).
