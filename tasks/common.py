import csv
import io
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

HTML_CACHE_DIR = os.path.join(tempfile.gettempdir(), "stocks_html")
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
}

FOLDER_MIME_TYPE = 'application/vnd.google-apps.folder'
SPREADSHEET_MIME_TYPE = 'application/vnd.google-apps.spreadsheet'
SPREADSHEET_TITLE = 'Equities'


def create_http_session(retries=4, backoff_factor=2.0):
    """Returns a requests.Session configured with retries and exponential backoff."""
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        backoff_factor=backoff_factor,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session = requests.Session()
    session.headers.update(HEADERS)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def wait_for_host(host="www.screener.in", port=443, attempts=4, delay=5.0):
    """Checks DNS resolution for host with retry/backoff before starting scraping."""
    for attempt in range(1, attempts + 1):
        try:
            socket.getaddrinfo(host, port)
            return True
        except socket.gaierror as e:
            if attempt < attempts:
                wait_s = delay * attempt
                print(
                    f"DNS check {attempt}/{attempts} failed for {host} ({e}). "
                    f"Retrying in {wait_s:.0f}s..."
                )
                time.sleep(wait_s)
            else:
                print(f"ERROR: Could not resolve {host} after {attempts} attempts: {e}")
    return False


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


def check_clis():
    """Validates gdrive and gsheets CLIs are available on PATH."""
    for binary in ('gdrive', 'gsheets'):
        if not shutil.which(binary):
            raise RuntimeError(
                f"Required CLI '{binary}' not found on PATH. "
                f"Connect the '{binary}' plugin in Antigravity before running."
            )


def _list_raw_children(folder_id):
    """Lists all non-trashed children inside a Drive folder using gdrive CLI."""
    output = _run_cli(['gdrive', 'readonly', 'ls', folder_id, '--max', '0', '--json'])
    return _parse_json_list(output)


def get_folder_id(parent_id, folder_name):
    """Finds a folder ID by exact name within a parent folder."""
    for item in _list_raw_children(parent_id):
        if item.get('name') == folder_name and item.get('mimeType') == FOLDER_MIME_TYPE:
            return item['id']
    raise FileNotFoundError(f"Folder '{folder_name}' not found inside parent {parent_id}")


def get_file_id(parent_id, file_name):
    """Finds a file ID by exact name within a parent folder."""
    for item in _list_raw_children(parent_id):
        if item.get('name') == file_name and item.get('mimeType') != FOLDER_MIME_TYPE:
            return item['id']
    raise FileNotFoundError(f"File '{file_name}' not found inside parent {parent_id}")


def list_files_in_folder(folder_id):
    """Returns a list of files (id, name, mimeType) in a folder."""
    return [
        {'id': item['id'], 'name': item.get('name', ''), 'mimeType': item.get('mimeType', '')}
        for item in _list_raw_children(folder_id)
        if 'id' in item
    ]


def download_file_content(file_id):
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


def get_finance_folder_id():
    """Finds the account's 'Finance' folder ID in Google Drive."""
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
            "Attach it as a project resource."
        )
    return files[0]['id']


def get_or_create_spreadsheet(parent_id, title):
    """Finds a Google Sheet by title in parent_id, or creates it directly there if missing."""
    for item in _list_raw_children(parent_id):
        if item.get('name') == title and item.get('mimeType') == SPREADSHEET_MIME_TYPE:
            return item['id']

    with tempfile.TemporaryDirectory() as tmp_dir:
        # Drive requires a non-empty CSV to convert into a native Google Sheet (0-byte files become Docs).
        csv_path = os.path.join(tmp_dir, f'{title}.csv')
        with open(csv_path, 'w', encoding='utf-8', newline='') as f:
            f.write('\n')

        output = _run_cli([
            'gdrive', 'mutate', 'upload', csv_path,
            '--mime-type', SPREADSHEET_MIME_TYPE,
            '--parent', parent_id,
            '--json',
        ])

    try:
        data = json.loads(output)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"Failed to parse JSON after creating '{title}': {output.strip()}") from e

    spreadsheet_id = data.get('id')
    if not spreadsheet_id or data.get('mimeType') != SPREADSHEET_MIME_TYPE:
        raise RuntimeError(f"Unexpected response after creating '{title}': {output.strip()}")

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
    if isinstance(data, dict) and isinstance(data.get('values'), list):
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


def load_stocks(folder_id=None):
    """Loads stocks DataFrame from Google Sheet 'Equities' -> 'All Stocks' inside Finance/."""
    print(f"Loading stocks from Google Sheet '{SPREADSHEET_TITLE}' -> 'All Stocks'...")
    try:
        finance_id = folder_id or get_finance_folder_id()
        spreadsheet_id = None
        for item in _list_raw_children(finance_id):
            if item.get('name') == SPREADSHEET_TITLE and item.get('mimeType') == SPREADSHEET_MIME_TYPE:
                spreadsheet_id = item['id']
                break

        if not spreadsheet_id:
            print(f"Google Sheet '{SPREADSHEET_TITLE}' does not exist yet in Finance/. Starting fresh.")
            return pd.DataFrame()

        all_values = read_worksheet_values(spreadsheet_id, 'All Stocks')
        if all_values and len(all_values) > 1:
            df = pd.DataFrame(all_values[1:], columns=all_values[0])
            text_cols = {'Symbol', 'Name', 'URL', 'Industry', 'Reported_Upto', 'Upcoming_Date'}
            for c in df.columns:
                if c not in text_cols:
                    df[c] = pd.to_numeric(df[c], errors='coerce')
            print(f"Loaded {len(df)} stocks from Google Sheet 'All Stocks'.")
            return df
    except Exception as e:
        print(f"Notice: Could not load from Google Sheet: {e}. Starting fresh.")

    return pd.DataFrame()


def save_stocks(df, folder_id=None):
    """Persists stocks DataFrame to Google Sheet 'Equities' -> 'All Stocks' inside Finance/."""
    if df is None or df.empty:
        return

    print(f"Saving {len(df)} stocks to Google Sheet '{SPREADSHEET_TITLE}' -> 'All Stocks'...")
    try:
        finance_id = folder_id or get_finance_folder_id()
        spreadsheet_id = get_or_create_spreadsheet(finance_id, SPREADSHEET_TITLE)
        header = df.columns.tolist()
        clean_df = df.astype(object).fillna('')
        data = [header] + clean_df.values.tolist()
        write_worksheet_values(spreadsheet_id, 'All Stocks', data)
        print(f"Successfully saved {len(df)} stocks to Google Sheet 'All Stocks'.")
    except Exception as e:
        print(f"Warning: Could not save to Google Sheet 'All Stocks': {e}")
