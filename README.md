# screentime-backup

Weekly snapshots of macOS Screen Time data, run by a `launchd` LaunchAgent, and a
loader that turns them into tables a chart can read.

Captures, every Sunday at 05:00:

- `knowledgeC.db` — the legacy Screen Time / device-activity store.
- `RMAdminStore-{Local,Cloud}.sqlite` — ScreenTimeAgent's device/settings
  registry (usage tables are unused on current macOS).
- `device-activity.tar.gz` — ScreenTimeAgent's DeviceActivity summaries: per-device
  Daily/Hourly/Weekly plists with total screen time (incl. home-screen dwell),
  per-app durations, pickups, notification counts, and web-domain usage. This is
  what Settings → Screen Time renders for *Share Across Devices* data; Apple only
  retains ~4 weeks, so these snapshots preserve history.
- A curated subset of `~/Library/Biome/streams` — the modern cross-device event
  data (app focus, activity, media/web usage, now-playing, wifi/bluetooth).

> **macOS ≥ 26.3:** Apple vaulted the ScreenTimeAgent store beyond Full Disk
> Access — the `RMAdminStore-*` and DeviceActivity captures are warn-skipped
> (verified on 26.3: even FDA processes get EPERM on the store directory;
> 26.1 still allows it). knowledgeC and the Biome streams remain readable.

Each run lands in `~/Library/Application Support/screentime-backup/snapshots/<YYYY-MM-DD>/`
(`backupDir`, env `STB_BACKUP_DIR`; `dirSuffix` is added to the folder name, so several
Macs can share one archive): `knowledgeC.db.gz`, `rmadmin-local.db.gz`,
`rmadmin-cloud.db.gz`, `device-activity.tar.gz`, `biome-streams.tar.gz`.

`postRun` (env `STB_POST_RUN`) runs a command after each snapshot with
`STB_BACKUP_DIR` set, e.g. to upload the files and remove the local copies. Any
failed part fails the run and withholds the heartbeat.

The run log is `~/Library/Logs/screentime-backup.log`.

## Layout

```
screentime-backup/
├── screentime-backup.sh    # the backup logic (source of truth)
├── bundle/Info.plist       # template for the .app bundle
├── nix/darwin.nix          # nix-darwin module (the installer)
├── flake.nix               # exposes darwinModules.default
├── loader/                 # snapshots to soma tables, on Modal
├── justfile                # run / status / logs
└── README.md
```

## Install (nix-darwin)

The repo is a flake exposing `darwinModules.default`:

```nix
# flake input
screentime-backup.url = "github:alexjmiller5/screentime-backup";

# module config
services.screentime-backup = {
  enable = true;
  user = "<login user>";
  # weekday = 0; hour = 5; minute = 0;   # defaults: Sunday 05:00
  # postRun = "<command>";
  # healthcheckUrlCommand = [ "<program>" "<argument>" ];  # prints the heartbeat URL
};
```

Activation builds an `.app` whose main executable is the backup script, installs
it at `/Applications/ScreenTimeBackup.app`, and signs it with a stable self-signed
cert it creates once in the System keychain. macOS grants Full Disk Access to a
code identity, and the cert keeps that identity stable, so the one manual grant
below survives every rebuild.

## Manual step: grant Full Disk Access (once)

1. Open **System Settings → Privacy & Security → Full Disk Access**.
2. Click **+**, add `/Applications/ScreenTimeBackup.app`, toggle it **on**.
3. Verify: `just run && just logs`. A healthy run logs `backup OK` lines and no
   `cannot read` error.

## Schedule

Every **Sunday at 05:00** by default. A slot missed while the Mac is asleep or off
fires once on the next wake. Change it with the module's `weekday`, `hour` and
`minute` options.

## Loader

`loader/` turns the archived snapshots into three soma tables:

- `screen_time`: minutes per app or website, device and hour. Apple's hourly
  summaries are the truth; daily summaries only add what their hours lack, and a
  day Apple stored once per time zone counts once. Rows from other records of the
  same time are kept with `counted_minutes` 0, and a
  browser's `counted_minutes` leave out the websites listed beside it.
- `screen_time_sessions`: each stretch of one app in focus, with its start and end.
- `screen_time_devices`: the devices, with a name you can edit.

It runs on Modal and has no schedule. `loader/app.py` is one endpoint: a `POST` with
`Authorization: Bearer <TRIGGER_TOKEN>` loads the snapshots of the last 21 days and
answers with the counts, or fails. Call it from `postRun` after the upload, so a
failed load fails the backup run and its heartbeat goes missing. The next load makes
up for a missed one. Reruns write only rows that changed. For older snapshots, call
`core.load.run(hub, prefix, days=None)` once.

Settings come from the environment: `SOMA_HUB_URL`, `SOMA_HUB_TOKEN` (reads the
snapshot prefix; reads and writes the three tables), `TRIGGER_TOKEN`, and optionally
`ARCHIVE_PREFIX`. Pushing to main deploys.

```bash
cd loader && uv run pytest && uv run ruff check .
```
