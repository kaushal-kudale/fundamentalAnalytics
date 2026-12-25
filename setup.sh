#!/usr/bin/env bash
set -uo pipefail

REPO_URL="${REPO_URL:-https://github.com/kaushal-kudale/fundamentalAnalytics.git}"
LOG_FILE="${PIPELINE_LOG:-/tmp/pipeline.log}"
WORK_DIR="$(mktemp -d /tmp/fundamentalAnalytics.XXXXXX)"

cleanup() {
    rm -rf "$WORK_DIR"
}
trap cleanup EXIT

if [ -n "${USE_LOCAL_DIR:-}" ] && [ -d "$USE_LOCAL_DIR" ]; then
    APP_DIR="$USE_LOCAL_DIR"
else
    if ! git clone --depth 1 "$REPO_URL" "$WORK_DIR/repo" > "$LOG_FILE" 2>&1; then
        echo "FAIL: git clone failed"
        tail -n 30 "$LOG_FILE"
        exit 1
    fi
    APP_DIR="$WORK_DIR/repo"
fi

cd "$APP_DIR"

if ! python3 -m pip install -q -r tasks/requirements.txt >> "$LOG_FILE" 2>&1; then
    echo "FAIL: pip install failed"
    tail -n 30 "$LOG_FILE"
    exit 1
fi

START_TS=$(date +%s)
python3 run_pipeline.py >> "$LOG_FILE" 2>&1
RC=$?
ELAPSED=$(( $(date +%s) - START_TS ))

if [ "$RC" -ne 0 ]; then
    echo "FAIL: pipeline exited with code $RC (${ELAPSED}s)"
    tail -n 30 "$LOG_FILE"
    exit "$RC"
fi

if grep -qE "^(CRITICAL ERROR|ERROR in |ERROR: )" "$LOG_FILE"; then
    echo "FAIL: pipeline completed with task errors (${ELAPSED}s)"
    grep -E "^(CRITICAL ERROR|ERROR in |ERROR: )" "$LOG_FILE" | tail -n 20
    exit 1
fi

SUMMARY=$(grep -m1 "Pipeline finished successfully" "$LOG_FILE" || echo "Pipeline finished")
echo "OK: $SUMMARY (wall: ${ELAPSED}s)"
