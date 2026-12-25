import csv
import io
import json
import os
import shutil
import subprocess
import tempfile
import pandas as pd
from dotenv import load_dotenv

# Load local .env if available
load_dotenv()

HTML_CACHE_DIR = os.environ.get("STOCKS_HTML_DIR", os.path.join(tempfile.gettempdir(), "stocks_html"))
LOCAL_STOCKS_PARQUET = os.environ.get("LOCAL_STOCKS_PARQUET", os.path.join(tempfile.gettempdir(), "stocks.parquet"))
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
}

FOLDER_MIME_TYPE = 'application/vnd.google-apps.folder'
SPREADSHEET_MIME_TYPE = 'application/vnd.google-apps.spreadsheet'


class _CliService:
    """Lightweight marker representing a pre-authenticated Antigravity CLI backend."""

    def __init__(self, binary_name):
        self.binary_name = binary_name

    def __repr__(self):
        return f"<_CliService {self.binary_name}>"


def _run_cli(args):
    """Runs an Antigravity plugin CLI command and returns stdout."""
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"Command failed ({' '.join(args)}): {detail}")
    return result.stdout


def _parse_json_list(output):
    """Parses CLI JSON output that may be a list or a dict wrapping a list."""
    raw = output.strip()
    if not raw:
        return []
    data = json.loads(raw)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ('files', 'items', 'sheets', 'results', 'data'):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def get_services():
    """Validates gdrive and gsheets CLIs are available and returns service markers."""
    for binary in ('gdrive', 'gsheets'):
        if not shutil.which(binary):
            raise RuntimeError(
                f"Required CLI '{binary}' not found on PATH. "
                f"Connect the '{binary}' plugin in Antigravity before running."
            )
    return _CliService('gdrive'), _CliService('gsheets')


def _list_raw_children(folder_id):
    """Lists all non-trashed children inside a Drive folder using gdrive CLI."""
    output = _run_cli(['gdrive', 'readonly', 'ls', folder_id, '--max', '0', '--json'])
    return _parse_json_list(output)


def get_folder_id(drive_service, parent_id, folder_name):
    """Finds a folder ID by exact name within a parent folder."""
    for item in _list_raw_children(parent_id):
        if item.get('name') == folder_name and item.get('mimeType') == FOLDER_MIME_TYPE:
            return item['id']
    raise FileNotFoundError(f"Folder '{folder_name}' not found inside parent {parent_id}")


def get_file_id(drive_service, parent_id, file_name):
    """Finds a file ID by exact name within a parent folder."""
    for item in _list_raw_children(parent_id):
        if item.get('name') == file_name and item.get('mimeType') != FOLDER_MIME_TYPE:
            return item['id']
    raise FileNotFoundError(f"File '{file_name}' not found inside parent {parent_id}")


def list_files_in_folder(drive_service, folder_id):
    """Returns a list of files (id, name, mimeType) in a folder."""
    return [
        {'id': item['id'], 'name': item.get('name', ''), 'mimeType': item.get('mimeType', '')}
        for item in _list_raw_children(folder_id)
        if 'id' in item
    ]


def download_file_content(drive_service, file_id):
    """Downloads file content to a BytesIO object via gdrive CLI."""
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        tmp_path = tmp.name
    try:
        _run_cli(['gdrive', 'readonly', 'download', file_id, '--out', tmp_path])
        with open(tmp_path, 'rb') as f:
            return io.BytesIO(f.read())
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def upload_or_update_file(drive_service, parent_id, file_name, content_bytes, mime_type='application/octet-stream'):
    """Uploads a new file or updates an existing file with the given name in a folder."""
    existing_id = None
    for item in _list_raw_children(parent_id):
        if item.get('name') == file_name and item.get('mimeType') != FOLDER_MIME_TYPE:
            existing_id = item['id']
            break

    suffix = os.path.splitext(file_name)[1]
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(content_bytes)
        tmp_path = tmp.name

    try:
        if existing_id:
            _run_cli(['gdrive', 'mutate', 'update', existing_id, tmp_path])
            return existing_id
        output = _run_cli(['gdrive', 'mutate', 'upload', tmp_path, '--parent', parent_id, '--name', file_name, '--json'])
        data = json.loads(output) if output.strip() else {}
        return data.get('id')
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def get_screener_folder_id(drive_service=None):
    """Optionally finds the 'Screener' folder in Google Drive if it exists, otherwise returns None."""
    try:
        output = _run_cli([
            'gdrive', 'readonly', 'search',
            '--name-exact', 'Screener',
            '--type', 'folder',
            '--max', '1',
            '--json'
        ])
        files = _parse_json_list(output)
        return files[0]['id'] if files else None
    except Exception:
        return None


def get_finance_folder_id(drive_service=None):
    """Returns the account's 'Finance' folder ID from FINANCE_FOLDER_ID or Drive search."""
    env_id = os.environ.get('FINANCE_FOLDER_ID', '').strip()
    if env_id:
        return env_id

    output = _run_cli([
        'gdrive', 'readonly', 'search',
        '--name-exact', 'Finance',
        '--type', 'folder',
        '--max', '5',
        '--json'
    ])
    files = _parse_json_list(output)
    if not files:
        raise FileNotFoundError(
            "Could not find 'Finance' folder in Google Drive. "
            "Attach it as a project resource or set FINANCE_FOLDER_ID."
        )
    return files[0]['id']


def get_or_create_spreadsheet(drive_service, parent_id, title):
    """Finds a Google Sheet by title in parent_id, or creates and moves it there if missing."""
    for item in _list_raw_children(parent_id):
        if item.get('name') == title and item.get('mimeType') == SPREADSHEET_MIME_TYPE:
            return item['id']

    output = _run_cli(['gsheets', 'mutate', 'create', '--title', title, '--json'])
    data = json.loads(output)
    spreadsheet_id = data.get('spreadsheetId') or data.get('id')
    if not spreadsheet_id:
        raise RuntimeError(f"Failed to parse spreadsheet ID after creating '{title}': {output}")

    _run_cli(['gdrive', 'mutate', 'mv', spreadsheet_id, parent_id])
    print(f"Created Google Sheet '{title}' ({spreadsheet_id}) in folder {parent_id}.")
    return spreadsheet_id


def ensure_worksheet(spreadsheet_id, sheet_name):
    """Ensures a worksheet tab with sheet_name exists in the given spreadsheet."""
    output = _run_cli(['gsheets', 'readonly', 'list-sheets', spreadsheet_id, '--json'])
    sheets = _parse_json_list(output)
    titles = set()
    for s in sheets:
        if isinstance(s, str):
            titles.add(s)
        elif isinstance(s, dict):
            title = s.get('title') or (s.get('properties') or {}).get('title')
            if title:
                titles.add(title)

    if sheet_name not in titles:
        _run_cli(['gsheets', 'mutate', 'add-sheet', spreadsheet_id, '--title', sheet_name])


def read_worksheet_values(spreadsheet_id, sheet_name):
    """Reads all cell values from a worksheet tab as a list of rows."""
    output = _run_cli(['gsheets', 'readonly', 'read', spreadsheet_id, sheet_name, '--json'])
    raw = output.strip()
    if not raw:
        return []
    data = json.loads(raw)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if isinstance(data.get('values'), list):
            return data['values']
    return []


def write_worksheet_values(spreadsheet_id, sheet_name, rows):
    """Clears a worksheet tab and writes rows (list of lists) starting at A1 via CSV import."""
    ensure_worksheet(spreadsheet_id, sheet_name)
    _run_cli(['gsheets', 'mutate', 'clear', spreadsheet_id, sheet_name])

    if not rows:
        return

    with tempfile.NamedTemporaryFile('w', newline='', encoding='utf-8', delete=False, suffix='.csv') as tmp:
        writer = csv.writer(tmp)
        for row in rows:
            writer.writerow(['' if v is None else v for v in row])
        tmp_path = tmp.name

    try:
        _run_cli(['gsheets', 'mutate', 'import-csv', spreadsheet_id, tmp_path, '--sheet', sheet_name])
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def load_stocks_parquet(drive_service=None, folder_id=None, force_drive=False, gc=None):
    """Loads stocks DataFrame from local runner disk if available, else from 'Screener Tracker' -> 'All Stocks'."""
    # 1. First check local runner disk cache
    if not force_drive and os.path.exists(LOCAL_STOCKS_PARQUET):
        try:
            df = pd.read_parquet(LOCAL_STOCKS_PARQUET)
            if not df.empty:
                print(f"Loaded stocks cache from local disk ({len(df)} rows).")
                return df
        except Exception as e:
            print(f"Warning: Failed to load local stocks.parquet ({e}), falling back to Google Sheets.")

    # 2. Fallback to Google Sheet 'Screener Tracker' -> 'All Stocks' inside Finance/
    print("Checking Google Sheet 'Screener Tracker' -> 'All Stocks' for persistent stocks...")
    try:
        finance_id = folder_id or get_finance_folder_id(drive_service)
        spreadsheet_id = None
        for item in _list_raw_children(finance_id):
            if item.get('name') == 'Screener Tracker' and item.get('mimeType') == SPREADSHEET_MIME_TYPE:
                spreadsheet_id = item['id']
                break

        if not spreadsheet_id:
            print("Google Sheet 'Screener Tracker' does not exist yet in Finance/. Starting fresh.")
            return pd.DataFrame()

        all_values = read_worksheet_values(spreadsheet_id, 'All Stocks')
        if all_values and len(all_values) > 1:
            df = pd.DataFrame(all_values[1:], columns=all_values[0])
            for c in df.columns:
                if c not in ['Symbol', 'Name', 'URL', 'Industry', 'Reported_Upto', 'Upcoming_Date']:
                    df[c] = pd.to_numeric(df[c], errors='ignore')
            try:
                df.to_parquet(LOCAL_STOCKS_PARQUET, index=False)
            except Exception:
                pass
            print(f"Successfully loaded {len(df)} stocks from Google Sheet 'All Stocks'.")
            return df
    except Exception as e:
        print(f"Notice: Could not load from Google Sheet: {e}. Starting fresh.")

    return pd.DataFrame()


def save_stocks_parquet(drive_service=None, folder_id=None, df=None, upload_drive=True, gc=None):
    """Caches stocks locally on disk and persists to 'Screener Tracker' -> 'All Stocks' in Finance/."""
    if df is None or df.empty:
        return

    # 1. Always cache locally on runner disk
    try:
        df.to_parquet(LOCAL_STOCKS_PARQUET, index=False)
        print(f"Cached stocks.parquet ({len(df)} rows) locally.")
    except Exception as e:
        print(f"Warning: Failed to cache stocks.parquet locally: {e}")

    # 2. Persist to Google Sheet 'All Stocks'
    if upload_drive:
        print(f"Syncing {len(df)} stocks to Google Sheet 'Screener Tracker' -> 'All Stocks'...")
        try:
            finance_id = folder_id or get_finance_folder_id(drive_service)
            spreadsheet_id = get_or_create_spreadsheet(drive_service, finance_id, 'Screener Tracker')
            header = df.columns.tolist()
            clean_df = df.fillna('')
            data = [header] + clean_df.values.tolist()
            write_worksheet_values(spreadsheet_id, 'All Stocks', data)
            print(f"Successfully saved {len(df)} stocks to Google Sheet 'All Stocks'.")
        except Exception as e:
            print(f"Warning: Could not save to Google Sheet 'All Stocks': {e}")
