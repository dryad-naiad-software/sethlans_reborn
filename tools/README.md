# tools/

Developer-side scripts that wrap the project's components for local
iteration. Production entry points stay in their respective packages
(`launcher/run_launcher.py`, `manager/run_manager.py`,
`worker/run_worker.py`); these scripts are thin wrappers around them.

## Dev-mode harness scripts

Four scripts let a developer run any single component (or the full
launcher stack) against a project-local `temp/dev-data/` directory,
with credentials printed to stdout for copy-paste and `.env` for
overrides.

- `dev_manager.py` — runs the Django manager. Provisions a clean
  `<dev-data>/manager/` data dir, generates a self-signed cert, and
  forwards `--port` to the manager. Output prefixed `[manager]`.
- `dev_launcher.py` — runs the full launcher (the setup page, then the
  manager and/or worker, the tray and Caddy) with `temp/dev-data/` as
  its settings folder. Passes `--no-browser`, `--print-url` and
  `--reset-setup` through. The launcher makes its own tray IPC secret,
  so the script sets none. Output (including the setup URL and token
  while setup runs) prefixed `[launcher]`.
- `dev_worker.py` — runs the worker agent with its page turned on.
  Seeds the worker page password (`--ui-password`, default
  `sethlans-dev`; `--no-password-seed` skips it) so the page is
  testable. Optional `--manager-url`
  + `--enrollment-key` for testing enrollment against a `dev_manager`
  instance. Output prefixed `[worker]`.
- `dev_clean.py` — wipes `temp/dev-data/` (or a single component
  subdir). Confirms before deleting; `--yes` skips the prompt;
  `--dry-run` lists targets only.

All four share helpers in `_dev_common.py` (free-port picker, .env
loader, banner printer, dev cert generator) and `_dev_streamer.py`
(the subprocess streamer and its Ctrl+C handling).

### `.env` overrides

Each script reads `<project_root>/.env` if present. Shell env wins over
`.env`; `.env` is gitignored. See `.env.example` at the repo root for
the complete list of supported variables.

Common ones:

- `SETHLANS_DEV_DATA_ROOT` — relocate dev data root (default
  `temp/dev-data`).
- `SETHLANS_DEV_MANAGER_PORT` / `SETHLANS_DEV_WORKER_UI_PORT` — pin a
  specific port.
- `SETHLANS_DEV_TLS_REUSE` — `1` (default) to reuse the cached dev
  cert, `0` to regenerate.
- `SETHLANS_DEV_LOG_LEVEL` — pass-through log level.

Pre-existing `SETHLANS_*` env vars the components honour
(`SETHLANS_MANAGER_HOST`, `SETHLANS_TLS_CERT_FILE`, etc.) pass through
unchanged.

### Data dir layout

```
temp/dev-data/     # the settings folder (SETHLANS_SETTINGS_DIR)
  sethlans.ini     # written by the setup page
  setup/           # the launcher's setup files (setup token, launcher state)
  logs/            # launcher.log and the setup-mode logs
  manager/
    tls/cert.pem
    tls/key.pem
  worker/
    config.json    # the worker's config: enrollment, page password hash
```

`dev_worker.py` writes the page password as a `pbkdf2_sha256` hash to
`worker.ui_password_hash` in `temp/dev-data/worker/config.json`, beside
the enrollment the worker saves there; it touches nothing in the
source tree. `python tools/dev_clean.py --component=worker` deletes
that folder, which resets both the password and the enrollment.

### Ctrl+C semantics

Each script blocks on its child subprocess. Ctrl+C forwards `SIGTERM`
to the child and waits up to 5 s before sending `SIGKILL`. Data dirs
are NOT cleaned automatically on exit — use `dev_clean.py` for that.

## Other tools

- `_dev_bootstrap.py` — Django + Caddyfile bootstrap helpers used by
  `sethlans.sh` / `sethlans.ps1`.
- `_dev_common.py` — shared helpers for the four dev harness scripts.
- `sethlans.sh` / `sethlans.ps1` — one command for running the manager
  and worker from source with the production layout minus the launcher
  and tray: Caddy on 8080 in front of the manager's two loopback
  Waitress listeners (8090 and 8088), and the worker connecting to
  `https://127.0.0.1:8080`.
- `docker-dev.sh` / `docker-dev.ps1` — start (`up`) and stop (`down`,
  `down -v` to remove the volumes) the Docker development stack.
- `dev_setup.py` — fetches the Caddy binary pinned in `caddy.lock` into
  `.venv-build/caddy/` for local frozen builds (through `caddy_fetch/`);
  skips the download when the binary there already matches the pin.
- `bump_version.sh` — bumps the `VERSION` file (patch, minor or major),
  which all three installer build scripts read.
- `build_unreal_plugin_zip.py` — assembles the Unreal plugin zip for one
  engine series and platform, with the same readiness check and
  assembly the manager uses for its plugin download; needs a fetched,
  pinned build zip under `unreal_plugin/prebuilt/`. Exit 0 written, 1
  not ready or failed.
- `fetch_unreal_plugin_builds.py` — downloads the pinned Unreal plugin
  build zips (`unreal_plugin/prebuilt-pins.json`) from their GitHub
  Actions runs into `unreal_plugin/prebuilt/`, after provenance, hash
  and entry checks; `--pin <run_id>` prints the pin entries of one run.
- `unreal_plugin_builder/`, `unreal_plugin_fetch/` — the pieces of
  `build_unreal_plugin.py` and `fetch_unreal_plugin_builds.py`.
- `ue_api/` — checks the Unreal Python names the worker uses:
  `check_source` against the engine's source (`python -m
  tools.ue_api.check_source`), `verify_in_unreal.py` inside a real
  Unreal Editor as a PythonScript commandlet (no render, nothing
  saved).
- `manager_boot_smoke.sh`, `worker_boot_smoke.sh` — boot smokes of the
  manager and worker Docker images (health, the first admin, the setup
  routes answering 404 on the manager, its own FFmpeg making videos
  without a network; the worker waiting for setup when not enrolled).
- `run-manual-test.sh`, `run-manual-stress-test.{sh,ps1}` — scripts that
  submit a project and a set of jobs to a running manager for testing
  by hand.
- `build_blender_addon.py` — writes the Blender add-on zip
  (`blender_addon/sethlans`, the repo `LICENSE`, version from `VERSION`)
  with the build the manager serves: `python tools/build_blender_addon.py
  temp/sethlans.zip` (`--version X.Y.Z` to stamp another version).
- `build_unreal_plugin.py` — builds the Unreal editor plugin's binaries twice and checks they are
  byte-equal, then loads them in an editor commandlet; see `--help`.
- `check_ffmpeg_pins.py` — downloads every pinned FFmpeg URL in the
  manager's FFmpeg `constants.py` (HTTPS only) and checks its SHA-256
  against the pin; also fails on empty/placeholder digests or mismatched
  keys. Run `python tools/check_ffmpeg_pins.py` (`--only <platform-id>`
  for one platform); exit 0 means all pins match. The `ffmpeg-pins`
  workflow runs it weekly and when the pins change.
- `fetch_ffmpeg.py` — fetches the pinned FFmpeg for the installers and the
  manager's Docker image, with the manager's own download code, and
  writes its notice beside it:
  `python tools/fetch_ffmpeg.py --target-dir .venv-build/ffmpeg`.
- `ffmpeg_notice.py` — writes the text of that notice (version, licence,
  source addresses) from the pins and the program's `-version` output.
- `check_bundled_ffmpeg.py` — checks that a built manager bundle holds the
  right FFmpeg with its licence and notice; the installer build scripts
  run it.
- `ci/check_mac_ffmpeg.py` — on a Mac: installs the pinned FFmpeg the way
  the manager does and checks that it is native, its signature is good
  and it encodes every video preset. The `ffmpeg-pins` workflow runs it on
  an Apple Silicon and an Intel Mac.
- `check_launcher_no_qt.py` — fails if the launcher's own PyInstaller
  onedir output holds Qt or the tray (AC-21): a `PySide6`/`shiboken6`
  folder, a Qt library (`Qt6*`, `libQt6*`, `QtCore*`), `shared/tray`
  files, or tray/Qt modules in the PYZ inside `run_launcher` (read with
  PyInstaller's `CArchiveReader`, so PyInstaller must be installed). Run
  `python tools/check_launcher_no_qt.py dist/launcher`; exit 0 clean,
  1 Qt found, 2 could not check. `build-installers.yml` runs it right
  after the launcher build on every OS.
- `check_tray_no_dock.py` — macOS only: starts the installed tray the way
  the launcher does, with a scratch settings folder, and fails if macOS
  (`lsappinfo`) gives it a Dock icon at any reading, if it is not menu-bar only
  once its menu is up and its event loop runs, if it ends early or if
  macOS does not list it (#368). Run `python tools/check_tray_no_dock.py
  PATH/TO/run_tray_helper --work-dir DIR`; exit 0 menu-bar only, 1 not,
  2 could not check. `build-installers.yml` runs it on the app installed
  from the DMG.
- `ci_db_tls.sh` — CI only (`python-ci.yml`, MySQL/MariaDB job): makes a
  throwaway CA and a server certificate for 127.0.0.1, turns TLS on in
  the MySQL, MariaDB and PostgreSQL service containers, and checks a
  verified TLS session with PyMySQL and psycopg. Linux runners only.
- `fetch_caddy.py` — populates `.venv-build/caddy/` with the Caddy
  binary used by frozen builds.
- `blender_addon_probe/` — the Blender add-on probe. `fetch_blender.py` downloads Blender builds from
  download.blender.org through `shared.blender_sources` (published
  SHA-256 checked, also for an archive already downloaded) and unpacks
  each into its own folder; `run_probe.py` runs every probe step on one or
  more builds in `--background --factory-startup` with scratch user
  folders, against a loopback Caddy with a throwaway manager-style
  certificate, and writes one JSON report per build plus a summary table.
  `--ui` adds a short windowed run (desktop only; it quits by itself).
  The scripts that run inside Blender are in `in_blender/`; the
  stand-in add-on that is installed into the scratch folder is in
  `probe_extension/`. `blender-addon-probe.yml` runs it on GitHub-hosted
  Linux and macOS; the self-hosted Apple Silicon runner runs it only on a
  dispatch (never on a pull request):
  `gh workflow run blender-addon-probe.yml --ref <branch> -f target=self-hosted-mac`
  (`-f target=all` runs both).
- `setup_smoke.py` — build-time smoke of the frozen setup mode. Runs
  the built `run_manager` and `run_worker` from `--bin-root` against a
  fresh scratch folder (every per-user and temp folder of the children
  points into it): writes an owner-only setup token, starts
  `run_manager --setup` and checks its health (`mode: setup`, a
  `boot_id`), gets the setup page, then authenticates and submits a
  `manager`-mode setup on SQLite. The submit must answer 200 and setup
  mode must exit 10 within 10 s, leaving an owner-only `sethlans.ini`
  with `[setup] version=1`, `mode=manager`, a `completed_at` and a
  `pbkdf2_sha256$` admin hash, and no secret in any other file. It then
  checks that `run_worker --setup-cards` answers one JSON line in the
  documented shape (on Linux also `run_worker --sethlans-vulkan-map`),
  that `run_manager --manage migrate --check` reaches Django (#191),
  and prints the launcher bundle size. A 120 s watchdog bounds the run;
  on a failure it ends every process it started and prints the logs
  with secrets redacted. Run
  `python tools/setup_smoke.py --bin-root dist [--launcher-dir DIR]`
  (default launcher dir `<bin-root>/launcher`); exit 0 passed, 1
  failed. `build-installers.yml` and the three `build_*_installer.sh`
  scripts run it.
- `_setup_smoke_proc.py` — the processes and environment of
  `setup_smoke.py`: starts each child in its own process group and ends
  its whole process tree on stop (also from the watchdog), picks free
  loopback ports, and points every per-user and temp folder of a child
  into the scratch folder.
- `_setup_smoke_answers.py` — the unattended step of `setup_smoke.py`:
  `run_manager --hash-password`, an owner-only answers file, then
  `run_manager --setup --answers <file>`, which must answer one JSON
  line and leave a finished `sethlans.ini`.
- `_setup_smoke_checks.py` — the checks of `setup_smoke.py` that need
  no running process (health, page, `sethlans.ini`, the
  `--setup-cards` answer, the leak scan). Each returns a list of
  problems, so every one is printed before the smoke fails. Stdlib
  only.
- `install_smoke.py` — build-time smoke of the frozen launcher's
  unattended setup, through to `RUNNING`. Runs the built launcher and
  `run_manager` against a fresh scratch folder that stands in for the
  per-user folders, so the launcher finds its settings folder the way
  an installed Sethlans does; every port is a free one and the real
  Sethlans folders are never touched. Step 1: `run_manager
  --hash-password` hashes the admin password, and an owner-only
  `manager_worker` answers file (SQLite, the admin by hash, the worker
  page password from a `*_file`) is written in an owner-only folder.
  Step 2: `--setup-file <answers> --setup-result <file> --no-browser`,
  without `--setup-only`: the result says saved, the launcher reaches
  `RUNNING`, the manager's health answers `mode: normal` through Caddy,
  the worker page's health answers, the admin logs in, gets the API
  documentation and begins to set up a phone code (its picture comes,
  nothing is turned on),
  `unattended-setup.log` and `setup/answers_used` are written, the
  answers file is unchanged, and no old setup file or plain password is
  left anywhere. Step 3: the same command again is skipped, setup stays
  finished, and the launcher reaches `RUNNING` again. A 900 s watchdog
  bounds the run; on a failure the logs are printed with the passwords
  redacted. Run `python tools/install_smoke.py --bin-root DIR
  [--launcher-dir DIR] [--manager-port N]` (default launcher dir
  `<bin-root>/launcher`; on macOS point it at
  `Sethlans.app/Contents/MacOS`; default port: a free one); exit 0
  passed, 1 failed. `build-installers.yml` and the three
  `build_*_installer.sh` scripts run it after the setup-mode smoke.
- `ci/install_check_*` — the real-install checks that the
  `install-check-windows` and `install-check-linux` jobs of
  `build-installers.yml` run on fresh GitHub-hosted runners. They
  install the built installer for real (Program Files, the firewall,
  `/opt/sethlans`, the runner account's own settings folder), so they
  are for throwaway CI machines only, never a workstation. Each OS has
  three parts run in order: `_install` (refusals such as SYSTEM on
  Windows and a group-writable answers file on Linux, then the
  unattended install and, on Windows, the three firewall rules),
  `_run` (the installed launcher reaches health through Caddy and the
  admin logs in; Windows also checks the listening programs against
  the firewall rules; Linux runs headless with no tray) and
  `_uninstall` (data removal keeps a foreign file and, on Windows, a
  decoy `SETHLANS_SETTINGS_DIR` folder). `_common` holds their shared
  paths and helpers; `install_check_files.py` makes the owner-only
  answers and secret files with `shared.owner_only_acl` and checks that
  setup is finished.
- `_install_smoke_files.py`, `_install_smoke_checks.py`,
  `_install_smoke_run.py`, `_install_smoke_second_step.py`,
  `_install_smoke_teardown.py` — the pieces
  of `install_smoke.py`: its scratch folders, environment and answers
  file; the checks that need no running process (each returns a list
  of problems); one launcher start with its deadlines; the phone code
  picture (also for the installed product and the Docker image); and ending the
  launcher's process tree by the PIDs it started, never by name.
- `_smoke_common.py` — general helpers shared by `setup_smoke.py` and
  the install-smoke tools (`install_smoke.py` and its `_install_smoke_*`
  helpers): HTTP calls through one opener with no proxy and no
  redirects, log dumps with secrets redacted, process-tree ends, the
  wall-clock watchdog, the bundle size, and the `--manage` (#191)
  check.
- `run_*.{sh,ps1}` — test/CI runners.
- `build_*.sh` — installer build scripts.
