#!/bin/zsh
# Weekly snapshot of macOS Screen Time / knowledgeC.db.
# Triggered by the com.alexmiller.screentime-backup LaunchAgent.
# Requires Full Disk Access for the executing code identity.

set -euo pipefail

BACKUP_DIR="${STB_BACKUP_DIR:-$HOME/Library/Application Support/screentime-backup/snapshots}"
SOURCE_DB="$HOME/Library/Application Support/Knowledge/knowledgeC.db"
LOG_FILE="$HOME/Library/Logs/screentime-backup.log"
DATE="$(/bin/date +%Y-%m-%d)"
TS="$(/bin/date '+%Y-%m-%d %H:%M:%S')"
# One folder per run, named by date; filenames drop the (now-redundant) date.
# STB_DIR_SUFFIX (e.g. "-macbook") says which Mac a folder came from when several
# upload to the same archive.
RUN_DIR="$BACKUP_DIR/${DATE}${STB_DIR_SUFFIX:-}"
DEST="$RUN_DIR/knowledgeC.db"

mkdir -p "$RUN_DIR" "$(/usr/bin/dirname "$LOG_FILE")"

log() { print -r -- "[$(/bin/date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG_FILE"; }

# Every part that fails says so here; the run then exits 1 without a heartbeat.
failed=0
fail() { log "ERROR: $*"; failed=1; }

ping_heartbeat() {
  local url status_code
  if ! url="$("$STB_HEALTHCHECK_URL_COMMAND" 2>/dev/null)" ||
    [[ ! "$url" =~ '^https://[A-Za-z0-9.-]+(:[0-9]+)?/[A-Za-z0-9_/-]+$' ]]; then
    log "heartbeat URL unavailable"
    return 0
  fi
  if ! status_code="$(print -r -- "url = \"$url\"" | /usr/bin/curl --disable --silent \
      --proto '=https' --request POST --max-time 30 --output /dev/null \
      --write-out '%{http_code}' --config - 2>/dev/null)" ||
    [[ "$status_code" != 2[0-9][0-9] ]]; then
    log "heartbeat ping failed"
  fi
}

log "=== run start ==="

if [[ ! -r "$SOURCE_DB" ]]; then
  log "ERROR: cannot read $SOURCE_DB — grant Full Disk Access to the app bundle (see README)."
  exit 1
fi

# Nudge usageeventsd so it re-registers with CloudKit and pulls any pending iPhone events.
# Undocumented and best-effort: not a true 'sync now' trigger, but commonly used.
if /usr/bin/pkill -x usageeventsd 2>/dev/null; then
  log "bounced usageeventsd, sleeping 30s to let it respawn and reconcile"
  /bin/sleep 30
else
  log "usageeventsd was not running, skipping bounce"
  /bin/sleep 5
fi

# Online consistent snapshot of the live SQLite DB (handles WAL correctly).
if /usr/bin/sqlite3 "$SOURCE_DB" ".backup '$DEST'"; then
  /bin/rm -f "${DEST}-wal" "${DEST}-shm"  # drop WAL/SHM sidecars left beside the .backup copy
  /usr/bin/gzip -f "$DEST"
  SIZE=$(/usr/bin/du -h "${DEST}.gz" | /usr/bin/awk '{print $1}')
  log "backup OK: ${DEST}.gz (${SIZE})"
else
  log "ERROR: sqlite3 .backup failed for knowledgeC"
  exit 1
fi

# ScreenTimeAgent's RMAdminStore — the real per-app/device aggregation, including
# data synced from iPhone via 'Share Across Devices'. Path uses the per-user
# darwin temp folder hash, resolved dynamically.
USER_DIR="$(/usr/bin/getconf DARWIN_USER_DIR)"
ST_STORE="${USER_DIR}com.apple.ScreenTimeAgent/Store"

for VARIANT in Local Cloud; do
  SRC="${ST_STORE}/RMAdminStore-${VARIANT}.sqlite"
  DST="$RUN_DIR/rmadmin-$(/usr/bin/tr '[:upper:]' '[:lower:]' <<<"$VARIANT").db"
  if [[ ! -r "$SRC" ]]; then
    log "WARN: ${VARIANT} store not readable at $SRC — skipping"
    continue
  fi
  if /usr/bin/sqlite3 "$SRC" ".backup '$DST'"; then
    /usr/bin/gzip -f "$DST"
    SIZE=$(/usr/bin/du -h "${DST}.gz" | /usr/bin/awk '{print $1}')
    log "backup OK: ${DST}.gz (${SIZE})"
  else
    fail "sqlite3 .backup failed for RMAdminStore-${VARIANT}"
  fi
done

# DeviceActivity summaries — Apple's official per-device usage rollups (Daily/
# Hourly/Weekly plists): total screen time incl. home-screen dwell, per-app
# durations, pickups, notification counts, and web-domain usage. This is the
# data the Settings → Screen Time pane renders; retention is only ~4 weeks,
# so the weekly snapshot is what preserves history.
DA_DIR="${ST_STORE}/Library/com.apple.DeviceActivity"
DA_OUT="$RUN_DIR/device-activity.tar.gz"
if [[ -d "$DA_DIR" ]]; then
  if /usr/bin/tar -czf "$DA_OUT" -C "${ST_STORE}/Library" com.apple.DeviceActivity 2>/dev/null; then
    SIZE=$(/usr/bin/du -h "$DA_OUT" | /usr/bin/awk '{print $1}')
    log "backup OK: $DA_OUT ($SIZE)"
  else
    fail "tar failed for device activity"
  fi
else
  log "WARN: DeviceActivity dir not found at $DA_DIR, skipping"
fi

# Biome streams — the actual modern home of cross-device event data. Each stream
# has local/ (Mac) and remote/<device-uuid>/ (iPhone, Watch, etc.) subdirs of
# append-only SEGB binary log files. We capture a curated 'Screen Time'-shaped
# subset; full ~/Library/Biome/streams is ~1GB and mostly Siri analytics noise.
BIOME_STREAMS="$HOME/Library/Biome/streams/restricted"
BIOME_OUT="$RUN_DIR/biome-streams.tar.gz"
CURATED_STREAMS=(
  App.InFocus
  App.Activity
  App.MediaUsage
  App.WebUsage
  App.Intent
  Media.NowPlaying
  Device.Wireless.Bluetooth
  Wifi.Connection
)

EXISTING_STREAMS=()
for s in "${CURATED_STREAMS[@]}"; do
  if [[ -d "$BIOME_STREAMS/$s" ]]; then
    EXISTING_STREAMS+=("$s")
  fi
done

if (( ${#EXISTING_STREAMS[@]} > 0 )); then
  if /usr/bin/tar -czf "$BIOME_OUT" -C "$BIOME_STREAMS" "${EXISTING_STREAMS[@]}" 2>/dev/null; then
    SIZE=$(/usr/bin/du -h "$BIOME_OUT" | /usr/bin/awk '{print $1}')
    log "backup OK: $BIOME_OUT ($SIZE, ${#EXISTING_STREAMS[@]} streams)"
  else
    fail "tar failed for biome streams"
  fi
else
  log "WARN: none of the curated biome streams exist, skipping"
fi

# Optional hook (STB_POST_RUN): a command run once the snapshot is written, with
# STB_BACKUP_DIR set - e.g. one that uploads the files and removes the local copies.
if [[ -n "${STB_POST_RUN:-}" ]]; then
  if STB_BACKUP_DIR="$BACKUP_DIR" /bin/sh -c "$STB_POST_RUN" >> "$LOG_FILE" 2>&1; then
    log "post-run OK"
  else
    fail "post-run failed (rc=$?)"
  fi
fi

if [[ -n "${STB_HEALTHCHECK_URL_COMMAND:-}" && "$failed" == 0 ]]; then
  ping_heartbeat
fi

log "=== run end ==="
exit "$failed"
