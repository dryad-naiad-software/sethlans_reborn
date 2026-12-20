# Sethlans Reborn - Distributed Rendering for Blender and Unreal Engine

[![Docker Tests](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/docker-test.yml/badge.svg)](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/docker-test.yml)
[![CI (Matrix)](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/python-ci.yml/badge.svg)](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/python-ci.yml)
[![CI (Self-Hosted GPU)](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/python-ci-self-hosted.yml/badge.svg)](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/python-ci-self-hosted.yml)
[![Docker Publish](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/docker-publish.yml)
[![Build Native Installers](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/build-installers.yml/badge.svg)](https://github.com/dryad-naiad-software/sethlans_reborn/actions/workflows/build-installers.yml)
![Python](https://img.shields.io/badge/Python-3.14+-blue)
![Django](https://img.shields.io/badge/Django-5.2-green)
![Angular](https://img.shields.io/badge/Angular-21-red)
![License](https://img.shields.io/badge/License-GPLv2+-blue)

Sethlans Reborn is a distributed rendering system that farms render jobs across a network of machines. It supports two renderers as equals: **Blender**, and **Unreal Engine** cinematic rendering through Movie Render Queue. A central Django manager orchestrates work while standalone Python worker agents handle the rendering. An installable launcher brings it all together on a single workstation with a first-run setup page served by the manager, a tray helper, and opinionated defaults — or you can deploy manager and workers independently across a network via Docker or native installers.

> **Status: alpha.** Nothing has been released yet. The Blender pipeline is implemented and under active testing. Unreal Engine support is in design, with a proof of concept next. See [Project Direction](#project-direction-blender-and-unreal-engine).

---

## Project Direction: Blender and Unreal Engine

Sethlans started as a Blender render farm. It is becoming a farm for **both Blender and Unreal Engine**, with neither treated as an add-on to the other. Both renderers share one job core: projects, the job lifecycle, claiming, heartbeats, output upload, thumbnails, animation tracking, and FFmpeg video assembly. What differs per renderer sits behind a renderer field on each project and job, per-renderer validated settings, and a per-renderer executor on the worker.

### How the two renderers differ

| | Blender | Unreal Engine |
|---|---|---|
| **Project delivery** | Upload a `.blend` file, or a `.zip` with the `.blend` and its linked assets (both implemented; see [Scene uploads](#scene-uploads)) | The project is kept as a `.zip` on a shared network path (UNC). Workers copy it locally, extract it, and render from the local copy. Nothing is uploaded to the manager, since Unreal projects run to many gigabytes |
| **Engine versions** | Workers download and cache any registered Blender version | Unreal Engine 5.8 to start. Workers use a local install that must match the job's **exact** engine build (version and changelist) |
| **Rendering** | Blender in background mode | `UnrealEditor-Cmd` running Movie Render Queue headless, one process per GPU |
| **Animations** | One job per frame (optionally tiled) | Whole shots packed into jobs balanced by frame count; long shots are split and short ones grouped |
| **Audio** | n/a | Rendered once by a separate audio job, then muxed into the assembled video |
| **Tiled stills** | Tiles spread across workers, assembled with Pillow | Movie Render Queue high-resolution tiling on a single worker |
| **Settings** | JSON overrides for any `bpy` property | The artist's Movie Render Queue preset, plus farm default console variables and per-project overrides |

### Unreal Engine design points

- **Local project cache.** Workers copy the project archive from the share, extract it to fast local storage, and reuse that copy until the archive changes. Rendering directly from the share is not supported, because it is too slow on networks below about 10 Gbit. A worker that cannot reach a project's share does not claim its jobs.
- **The artist's project is never modified.** Sethlans never changes the archive on the share or anything in it. Everything the farm needs (render queue settings, console variables, warm-up, file overlays) is applied to the worker's local copy, and each job's changes stay separate from every other job's.
- **Automatic warm-up.** The first render of a project on a node runs a warm-up pass so shader and kernel compilation does not happen mid-render.
- **Validation beyond exit codes.** Workers check render logs for cancelled compilations, memory-budget warnings, and GPU driver errors, and confirm the expected frame count before reporting success.
- **Any GPU vendor.** Nodes render with whatever GPU they have. AMD is supported, though Unreal's AMD support on Linux is still being tested.
- **Per-shot timing records.** Render time per shot, node, GPU, and engine build is recorded so later versions can balance jobs by measured cost instead of frame count.

### Rollout

1. **Proof of concept on Windows:** a local Unreal install renders a single still from a shared project, end to end through the manager.
2. **Data model and API:** renderer field, Unreal job settings, shared-project delivery, exact-build routing, farm and per-project console variables.
3. **Animations:** shot-aware job packing, the audio job and muxing, multiple GPUs per node, and tiled stills.
4. **Linux and macOS together:** engine and GPU detection on both, plus network-share resolution through the mount table.
5. **Project archives:** Blender `.zip` project uploads (implemented), and the manager packaging an Unreal project folder into a `.zip` on the right share (planned).
6. **Dashboard:** renderer picker, Unreal job forms, per-project console variables, worker capability display.
7. **Documentation and helper scripts:** node setup, share mounting, warm-up.

Later: Unreal workers in Docker, cost-based job balancing, splitting Unreal tiled stills across workers, Unreal versions other than 5.8, and other ways to deliver Unreal projects (live project directories, source control).

---

## Core Features

The features below describe the Blender pipeline as implemented so far (alpha). The shared machinery (distribution, enrollment, scheduling, setup, tray, installers, dashboard) will serve Unreal Engine too.

- **Distributed Rendering** — Deploy worker agents on any machine (Windows, macOS, Linux) to process render jobs in parallel across your network.
- **Tiled Rendering** — Split high-resolution frames into a grid of tiles (2x2 up to 5x5) for parallel rendering, with automatic assembly of the final image.
- **Animation Support** — Render animation sequences frame-by-frame across workers, with optional per-frame tiling and FFmpeg video assembly (MP4 / WebM / MOV).
- **Automatic Blender Management** — Each worker's version sync installs the Blender versions the manager requires, from the configured Blender sources. A job runs only with its exact installed version; a job whose version is missing goes back to the queue. Supported versions are managed via a database registry, defaulting to the latest LTS.
- **GPU-Aware Job Routing** — Jobs requiring GPU rendering are only offered to workers with GPU capabilities. Supports CUDA, OptiX, HIP, Metal, and oneAPI backends.
- **GPU Split Mode** — Workers can run GPU and CPU renders simultaneously, with thread-safe resource locking and automatic CPU thread scaling.
- **HTTPS Transport** — All communication is encrypted via TLS. The manager auto-generates a self-signed certificate at first run, with support for bring-your-own certificates.
- **HMAC Enrollment** — Workers discover the manager via UDP multicast and enroll using an HMAC-signed handshake that exchanges a shared key for an API token and TLS certificate fingerprint.
- **Idle Detection & Scheduling** — Workers detect when a machine is idle before claiming jobs, yield mid-render when the artist returns, and honor configurable time windows for rendering.
- **First-Run Setup** — One browser page, served by the manager, sets up a manager, a worker or both: the admin account, the data folder, the worker's cards and page password, and advanced network and database settings. Run it again with Reset setup, which keeps all data. Setup downloads nothing.
- **Tray Helper** — The tray menu follows the launcher: Open Setup and Copy Setup Token during setup; status, Open Dashboard, View Logs, Reset setup, Restart and Quit while running; the reason, View Logs and Reset setup after an error while setting up, starting or running. Cross-platform (Windows, macOS, Linux) via Qt.
- **Native Installers** — PyInstaller-based installers for Windows, macOS, and Linux bundle the launcher, manager, worker, and tray helper into a single app.
- **Docker Deployment** — Dockerfiles and compose files for containerized manager and worker deployments, with NVIDIA and ROCm GPU support.
- **Angular Dashboard** — Angular 21 + Material UI frontend with project/job/worker/animation management, live status, and file upload.
- **Project Management** — Organize jobs and assets into projects with pause/resume control over all associated work.
- **RESTful API** — Full API built with Django REST Framework, with interactive Swagger documentation.

---

## Architecture

```
 +----------------+   launches   +----------------+   polls via HTTPS   +----------------+
 |    Launcher    |----+-------->|    Manager     |<-------------------|  Worker Agent  |
 |  (per-station) |    |         | (Django + DRF) |                    |   (standalone) |
 +----------------+    |         +----------------+                    +----------------+
         |             |                  ^                                     ^
         |             |                  | tray IPC                            |
         v             +----------------->+                                     |
  +----------------+                      |                                     |
  |  Tray Helper   |<---------------------+                                     |
  |  (Qt / PySide6)|  (status, notifications, menu actions)                     |
  +----------------+                                                            |
                                                                                |
                                              (multiple workers across network) |
```

### Launcher (`launcher/`)

Starts Sethlans on each machine, together with the tray helper. It reads `sethlans.ini`. If setup is not finished, it starts setup mode with a fresh setup token; once setup is saved, it starts the chosen mode (manager, worker, or both), with Caddy in front of the manager. It allows one instance per settings folder and carries out the tray's Restart, Reset setup and Quit requests through IPC marker files.

### Django Manager (`manager/`)

The central hub. Serves the REST API and the Angular dashboard, or, in setup mode, only the setup page; creates the first admin account on its first start; manages projects, assets, jobs, animations, tiled jobs, and worker enrollment; spawns child jobs for animations and tiled renders; assembles final output images from completed tiles; and generates video from animation frames.

**Tech:** Django 5.2, Django REST Framework, django-filter, drf-spectacular, Waitress (WSGI on loopback) behind Caddy (TLS on port 8080), Pillow, SQLite / PostgreSQL / MySQL, Angular 21 + Material UI

### Worker Agent (`worker/`)

A standalone Python application that runs on each rendering machine. It enrolls with the manager via HMAC handshake, pins the manager's TLS certificate fingerprint, polls for available jobs, manages local Blender installations, executes renders via subprocess, and uploads results. Supports idle detection, artist-return yielding, and scheduled rendering windows. An Unreal Engine executor will sit beside the Blender one; the worker will pick an executor by the job's renderer.

**Tech:** Python, Requests, psutil, cryptography

### Tray Helper (`shared/tray/`)

System-tray indicator whose menu follows the launcher's state:

- **During setup:** Open Setup, Copy Setup Token and View Logs.
- **While running:** live status, Reset setup and Quit, plus items for what the machine runs. A manager adds Open Dashboard, Restart Manager and View Manager Logs; a worker adds Open Sethlans Status (the worker page), Restart Worker and View Worker Logs, and on a worker-only machine View Logs.
- **After an error:** the title "Sethlans stopped on an error", the reason, View Logs and Reset setup. This covers any unexpected error while setting up, starting or running, not only a failed start. Nothing is retried; Reset setup or Quit leaves this state.

It also shows state-change notifications ("Sethlans is starting", "Sethlans is running", "Sethlans stopped on an error"); there is no splash window. Built on **PySide6** (Qt) for unified cross-platform support; it is the only part of Sethlans that uses Qt.

#### Platform notes

- **Linux (GNOME):** GNOME 46+ on Wayland does not render tray icons natively. Install the [**AppIndicator and KStatusNotifierItem Support**](https://extensions.gnome.org/extension/615/appindicator-support/) GNOME Shell extension and enable it; the Sethlans tray icon will then appear in the top-right panel. KDE Plasma works out of the box — no extension required. X11 sessions (including XRDP) also work out of the box.
- **Windows 11:** by default, tray icons are hidden in the overflow flyout (the caret/chevron to the left of the clock). To keep Sethlans always visible, drag the icon from the flyout onto the taskbar tray, or toggle it on under **Settings → Personalization → Taskbar → Other system tray icons**.
- **macOS:** both the launcher app (`Sethlans.app`) and the tray helper run menu-bar-only (`LSUIElement=true` in their `Info.plist`). Sethlans appears in the right side of the menu bar and intentionally has no Dock icon, no App Switcher entry, and no window on launch.
- **Headless Linux:** with no display (neither `DISPLAY` nor `WAYLAND_DISPLAY` set) there is no tray; the launcher logs one line saying so and carries on. Stop Sethlans with a stop signal (SIGTERM, or Ctrl+C / SIGINT in its terminal). To reset setup, stop it first, then run `sethlans --reset-setup`. The setup page and the worker page stay reachable on the LAN.

---

## Key Workflows

**First-run setup (single-workstation install):**
No finished setup in `sethlans.ini` → the launcher starts setup mode with a fresh setup token (printed in the terminal, and in the tray under Copy Setup Token) → the setup page asks for the token, then for the mode (manager / worker / both), admin account, data folder and advanced settings → one submit writes `sethlans.ini` → setup mode ends and the launcher starts the chosen mode → the manager creates the admin account on its first start.

**Enrollment:**
Worker discovers manager via UDP multicast (or manual URL) → HMAC-signed enrollment exchanges shared key for API token + cert fingerprint → worker pins the manager's TLS certificate.

**Job lifecycle:**
`QUEUED` → worker polls & claims (`RENDERING`) → render → upload output → `DONE` / `ERROR`

**Tiled rendering:**
Parent TiledJob spawns an NxN grid of child Jobs → each tile rendered independently → signal auto-assembles final image → tile cleanup.

**Animations:**
Spawns one Job per frame (or NxN tile Jobs per frame if tiling is enabled) → tracks per-frame progress → optional FFmpeg video assembly → `DONE` when all frames complete.

### Scene uploads

A Blender scene is uploaded when you create a project: a `.blend` file, or a `.zip` that holds one, up to 10 GiB.

- **Preparing the scene.** Workers render only what the upload holds. File > External Data > Pack Resources packs images, sounds, fonts and volumes into the `.blend`; linked libraries need Pack Linked Libraries (same menu). Movie clips, image sequences, Alembic and USD caches, and simulation caches on disk cannot be packed: upload a `.zip` instead. For a zip, keep paths relative (File > External Data > Make Paths Relative), keep every file in the `.blend`'s folder or below it, and zip that folder. Match the letter case of every file name: on Linux workers `Tex.png` and `tex.png` are different files.
- **Zip rules.** A zip is refused as a whole, with a message naming the rule, if it holds an absolute path or `..`, a link, an encrypted entry, compression other than stored or deflate, two names that differ only in letter case, a name Windows cannot store or one that looks like a Windows short name (`~` and a digit, as in `tex~1.png`), a file name that is also a folder of another entry, a folder entry holding data, or a zip-bomb compression ratio. It may hold at most 200,000 entries, 64 GiB unpacked, and 100 `.blend` files.
- **Reading the scene.** The manager reads the scene at upload: engine, samples, resolution, frame range and frame rate. The job forms open with these values, and only the values you change are sent; the rest come from the scene itself. A failed read never fails the upload: the forms then use fixed defaults and send every value, and an admin can read the scene again.
- **Several `.blend` files.** A zip with more than one `.blend` asks you to choose the scene to render, in the upload dialog or later on the project page. Jobs are refused until one is chosen.
- **On the worker.** Each worker downloads a scene once into its scene cache, keyed by the scene's SHA-256, and checks the hash. Each render gets its own work copy; the cached files stay read-only. When the scene cache and the Unreal project cache are on the same disk (the default, both under the worker data folder), they share its free space. When space runs short, the cache that needs room evicts its own idle entries first, oldest first; if that is not enough and the other cache's idle entries can cover the rest, the other cache evicts its idle entries too, oldest first. Nothing in use is evicted. Idle scenes also go after a number of days (see the `SETHLANS_SCENES_*` settings under [Running the worker directly](#running-the-worker-directly)).

---

## API Endpoints

All endpoints are under `/api/`. Interactive Swagger documentation is available at `/api/docs/`, OpenAPI schema at `/api/schema/`.

| Endpoint | Description |
|---|---|
| `projects/` | CRUD + pause/unpause actions |
| `assets/` | Scene upload (multipart): a `.blend`, or a `.zip` holding one, up to 10 GiB; the scene is read at upload. Actions: `choose-blend/` picks the `.blend` of a zip (admin), `read-scene/` reads a failed scene again (admin), `scene/` serves the scene file to a worker rendering a job on it |
| `jobs/` | Job distribution: poll, claim, cancel, yield-requeue, update status, upload output |
| `animations/` | Create animations (auto-spawns child Jobs per frame) |
| `tiled-jobs/` | Create tiled jobs (auto-spawns tile Jobs in NxN grid) |
| `heartbeat/` | Worker keep-alive + yield event reporting |
| `enroll/` | HMAC-bootstrapped worker enrollment (anonymous) |
| `health/` | Unauthenticated health check for Docker/load balancer probes |
| `supported-versions/` | Blender version registry |
| `queue-settings/` | Queue configuration |
| `auth/` | Session auth (CSRF, login, logout, user info, enrollment key rotation) |
| `system/shutdown/` | System control |
| `stats/` | Dashboard statistics |
| `setup/` | Setup mode only: `auth/`, `form/`, `submit/`; 404 otherwise |
| `manager-defaults/` | Default Blender version / render engine for enrolled workers |

---

## Getting Started

### Option A: Native Installer

No installers have been released yet while the project is in alpha; build one yourself (see [Building Native Installers](#building-native-installers)). Releases will appear on the [Releases](https://github.com/dryad-naiad-software/sethlans_reborn/releases) page. The installer bundles the launcher, manager, worker, and tray helper into a single app. On first run, Sethlans opens the setup page in your browser, where you choose manager, worker or both, create the admin account and pick the data folder. To set up with no page, see [Unattended install](#unattended-install).

The installers build as `sethlans-<version>-windows-x64.exe`, `sethlans-<version>-linux-x64.run` and `sethlans-<version>-macos-arm64.dmg`.

#### Unattended install

Setup can run with no setup page, from an INI answers file. It applies the same checks and writes the same `sethlans.ini` as the page. It sets up the account that runs it; each account has its own settings folder (`%LOCALAPPDATA%\Sethlans`, `~/Library/Application Support/Sethlans` or `~/.local/share/sethlans`).

The launcher does it with `--setup-file <path>`. With `--setup-only` it exits after setup; without it, Sethlans starts once setup is saved. `--setup-result <file>` writes the result as one JSON object, `{"ok", "mode", "errors"}`, plus `"skipped"` when nothing was applied; the file must not exist yet. The installers below call the same command for you.

Exit codes: **0** saved, or skipped; **1** the answers, or a file they name, were refused; **2** any other failure or refusal. The reasons go to `logs/unattended-setup.log` in the settings folder. A refusal before setup itself starts (the Windows SYSTEM account, Sethlans already running for this account, a result file that cannot be created) goes only to the result file and stderr.

##### The answers file

An example for a worker-only machine:

```ini
[setup]
mode = worker

[paths]
data_dir = /home/render/sethlans-data

[worker]
manager_url = https://manager.example.lan:8080
enrollment_key_file = /home/render/sethlans-secrets/enrollment_key
ui_password_file = /home/render/sethlans-secrets/worker_page_password
compute = gpu
cards = all
```

Every section and key:

| Key | Modes | Meaning |
|---|---|---|
| `[setup] mode` | all | `manager`, `manager_worker` or `worker`. Required. |
| `[paths] data_dir` | all | The data folder, an absolute path, with the same rules as on the setup page. Required. |
| `[server] host` | manager modes | Bind address: `0.0.0.0`, `127.0.0.1` or an address of this machine. Required. |
| `[server] port` | manager modes | The manager's HTTPS port, 1024-65535, free on that address. Required. |
| `[database] engine` | manager modes | `sqlite` (default), `postgresql` or `mysql` (MySQL and MariaDB). |
| `[database] name` | manager modes | SQLite: an absolute database file path (optional; default in the data folder). PostgreSQL and MySQL: the database name (required). |
| `[database] host`, `port`, `user` | manager modes | The database server, for PostgreSQL and MySQL. `port` defaults to 5432 or 3306. |
| `[database] password` | manager modes | The database password. Empty keeps the stored one. |
| `[database] tls` | manager modes | Use TLS to the database. Default: on unless the host is this machine. |
| `[database] tls_ca_file` | manager modes | Absolute path of the CA file. Needed for MySQL with TLS, and for PostgreSQL `verify-full` or `verify-ca`. |
| `[database] tls_mode` | manager modes | PostgreSQL only: `verify-full` (default), `verify-ca` or `require`. |
| `[admin] username`, `email` | manager modes | The first admin account. `username` is required unless `keep_existing` is true; `email` is optional. |
| `[admin] password` \| `password_file` \| `password_hash` | manager modes | The admin password, inline, in a file, or as a hash from `run_manager --hash-password`. Give exactly one, unless `keep_existing` is true. |
| `[admin] keep_existing` | manager modes | `true` keeps the database's admin accounts and makes none; the database must already have one. |
| `[admin] replace_password` | manager modes | `true` when `username` already exists in the database: its password is replaced. Without it, setup is refused. |
| `[worker] compute` | worker modes | `cpu`, `gpu` or `cpu_gpu`. Required. |
| `[worker] cards` | worker modes | `none`, `all`, or a comma list of card keys (`pci:0000:01:00.0`, as the worker logs them). GPU rendering needs at least one card; cards of one brand only. |
| `[worker] combine` | worker modes | Combine GPUs; needs two or more cards. |
| `[worker] unreal_enabled` | worker modes | Turn on Unreal Engine rendering on this worker. |
| `[worker] ui_password` \| `ui_password_file` | worker modes | The worker page password. Required unless the worker already has one. |
| `[worker] manager_url` | `worker` | The manager, as `https://host` or `https://host:port` (port 8080 when none is given). |
| `[worker] enrollment_key` \| `enrollment_key_file` | `worker` | The manager's enrollment key (16 letters and digits). |
| `[manager] name` | `worker` | The manager's name, saved with the enrollment. Optional. |
| `[manager] keep_enrollment` | `worker` | `true` keeps the worker's current enrollment instead of `manager_url` and the key. |
| `[launcher] start_at_login` | all | Start Sethlans when the user logs in (default `true`); set from the setup page or the tray. |

"Manager modes" are `manager` and `manager_worker`; "worker modes" are `manager_worker` and `worker`. Keys of a section the mode does not use are ignored. True/false keys take `true`/`false`, `yes`/`no`, `on`/`off` or `1`/`0`, and default to false unless the table says otherwise.

- **Unknown names are refused**, so a misspelt key never goes unnoticed. There is no `[DEFAULT]` section, and `%` is a plain character.
- **Environment variables** `SETHLANS_SETUP_{SECTION}_{KEY}` override the file, e.g. `SETHLANS_SETUP_ADMIN_PASSWORD_FILE`. Setting one key of a group (`password`, `password_file`, `password_hash`) replaces the file's whole group. They still need an answers file to run.
- **A password hash instead of a password:** `run_manager --hash-password` reads one password line on stdin, checks it against the password rules and prints a `pbkdf2_sha256$` hash for `[admin] password_hash`. In an install it is `bin/manager/run_manager` (Windows `bin\manager\run_manager.exe`, which has no console: pipe the password in and redirect the hash out). Only the admin password has a hash form.
- **`*_file` secrets** must be absolute paths. Each holds one secret, UTF-8, at most 8 KiB; one trailing line ending is dropped. Inline values lose surrounding spaces, so a secret that starts or ends with a space needs a `*_file`.

##### File safety

The answers file and every `*_file` it names are refused unless only you, Administrators, SYSTEM or TrustedInstaller can own, change or read them (Linux and macOS: you or root). The folder holding each one must not be changeable by anyone else.

- **Linux and macOS:** the file owned by you or root with no group or other permissions (`chmod 600`), in a folder you or root own that is not group- or other-writable.
- **Windows:** a folder that lets Users or Authenticated Users add or change files is refused. That includes a file directly in `C:\` and most new folders on a second drive. A folder in your own user profile normally passes.
- **Links and cloud files are refused:** a link, junction or other reparse point at the file's path is never followed. Files in OneDrive are usually cloud placeholders (reparse points), so keep the answers file outside OneDrive. Shared folders that other accounts can write to are refused by the folder rule.

##### Running it again

- **Setup already finished:** nothing is applied, the answers file is not read, and the exit code is 0 with `"skipped"`.
- **The same file twice:** after a successful run, the file's path and SHA-256 go to `setup/answers_used`. The same file is skipped from then on, even after Reset setup and even with new `SETHLANS_SETUP_*` values, because that check runs before the variables are read. To apply answers again, run Reset setup (`--reset-setup`, with Sethlans stopped), then use an edited file.
- **Delete the answers file afterwards.** It holds secrets, and Sethlans never changes, moves or copies it; the log warns about it. Delete the `*_file` secrets too.

##### Windows

```
sethlans-<version>-windows-x64.exe /S /SETUP_FILE=C:\Users\<you>\SethlansSetup\answers.ini
```

- **Run it as the account that will use Sethlans.** The installer runs elevated, and the account running it is the one set up, so that account must be an administrator. The SYSTEM account is refused (exit 2, nothing installed), so deployment tools that install as SYSTEM need the two-step method below.
- **Exit codes:** 0 installed and set up (or setup skipped), 1 installed but the answers were refused, 2 any other failure or refusal. Exit 2 with nothing installed means the install was refused before it began: the SYSTEM account, an account that could not be checked, a bad `/SETUP_FILE` path, an install folder outside Program Files, or an install folder that is a link or junction.
- **The log** is `%LOCALAPPDATA%\Sethlans\logs\unattended-setup.log` for the account set up. Without `/S`, the installer's details list the reasons too.
- **Use a local path.** The elevated installer does not see your mapped drive letters, and on a share the permissions checked are the file server's. Copy an answers file from a share to a local folder only you can change first.
- **Program Files only.** Sethlans installs only under Program Files (`C:\Program Files\Sethlans` by default, or a folder under it with `/D=`, which must come last and be unquoted, even with spaces). The data folder is a separate setup choice and can be on any drive.
- **Sethlans is not started.** Start it from the Start Menu as yourself afterwards.
- **Another account (two steps).** Install as an administrator without `/SETUP_FILE`. Then, signed in as the other account, run the launcher from `cmd`:

  ```
  start /wait "" "C:\Program Files\Sethlans\bin\launcher\run_launcher.exe" --setup-file C:\Users\<them>\answers.ini --setup-only --setup-result C:\Users\<them>\setup-result.json
  echo %ERRORLEVEL%
  ```

  `start /wait` is needed because the launcher has no console. Leave out `--setup-only` to start Sethlans right after setup.
- **Firewall.** The installer adds three inbound rules: "Sethlans Manager (Caddy)", "Sethlans Discovery (UDP 8082)" and "Sethlans Worker Page (Caddy)". They cover networks Windows classes as Private or Domain, not Public. If the network is trusted, set it to Private in Windows. Otherwise, if you must allow a Public network, change each rule by hand from an elevated prompt and limit it to your local subnet, for example:

  ```
  netsh advfirewall firewall set rule name="Sethlans Manager (Caddy)" new profile=private,domain,public remoteip=localsubnet
  ```

  Public is off by default because Windows treats those networks as untrusted. Each install deletes and re-adds the rules, so the change is lost on the next install.

##### Linux

```bash
sudo ./sethlans-<version>-linux-x64.run -- --setup-file=/abs/path/answers.ini --user=<name>
```

- **Script options go after `--`;** the `.run` takes its own options before it. `--user` defaults to the account that ran `sudo`; root is used only as `--user=root`.
- **The account must be able to read the file;** the installer checks that before it installs anything. Paths must be plain printable ASCII.
- **Setup runs as that account through `runuser -l`,** in its own login environment, so its `XDG_DATA_HOME` decides where the settings go. `SETHLANS_SETUP_*` variables do not get through; put every answer in the file or in `*_file` secrets.
- **An account with a no-login shell** (such as `/usr/sbin/nologin`) cannot be set up, or have its data removed, this way.
- **A failed setup fails the install** with the launcher's exit code. The program stays installed; the log is `~<name>/.local/share/sethlans/logs/unattended-setup.log`. Once set up, the account starts Sethlans with `sethlans`.
- **Install folder:** `--prefix=<path>` (default `/opt/sethlans`). The folder and every parent up to `/` must be owned by root and not group- or other-writable. On a standard system the default qualifies. Where `/opt` (or any other parent) is group- or other-writable, the installer refuses it; pass an absolute `--prefix=<path>` (after `--`) to a folder whose whole chain is root-owned and not group- or other-writable.
- **Firewall:** open 8080/tcp on a manager (or your `[server] port`) and 8081/tcp (the worker page) on a worker. A worker needs 8082/udp only while it looks for managers by their broadcast: when the setup page lists managers, or when it enrolls at start from `SETHLANS_WORKER_ENROLLMENT_KEY` without `SETHLANS_MANAGER_HOST` and `SETHLANS_MANAGER_PORT`. A worker set up unattended with `manager_url` does not. Open them to your LAN only, not to everyone. With ufw: `sudo ufw allow from <LAN subnet> to any port 8080 proto tcp` (the same for `8081 proto tcp` and `8082 proto udp`). With firewalld, add the ports to a zone that holds only your LAN, not the default zone: `sudo firewall-cmd --permanent --zone=<LAN zone> --add-port=8080/tcp`, then `sudo firewall-cmd --reload`.

##### macOS

```bash
/Applications/Sethlans.app/Contents/MacOS/sethlans --setup-file /path/to/answers.ini
```

Add `--setup-only` to stop after setup, and `--setup-result <file>` for the result. The log is `~/Library/Application Support/Sethlans/logs/unattended-setup.log`.

#### Uninstall

Sethlans's settings and data are kept by default. Removing them is a separate choice, and removes only Sethlans's own files of **one account**: the account it runs as.

- **Windows:** in the uninstaller, tick "Also remove the Sethlans settings and data of `<account>`" (unticked by default). Silent: `"C:\Program Files\Sethlans\uninstall.exe" /S /REMOVE_DATA=1`. The uninstaller also removes the start-at-login `Run` value of the account and of every other loaded user, when it points into the install folder; an upgrade keeps it. Run like that, the uninstaller copies itself to `%TEMP%` and returns at once, so a script can neither wait for it nor read its exit code. To wait, copy `uninstall.exe` out of the install folder to a folder only you can write, such as your own `%TEMP%` (the copy runs elevated), and run the copy with `/S /REMOVE_DATA=1 _?=C:\Program Files\Sethlans` (`_?=` last and unquoted).
- **Linux:** `sudo /opt/sethlans/uninstall.sh --remove-data`, for the account that ran `sudo` or `--user=<name>`. Without `--remove-data` only the program files and the account's start-at-login entry go; `--user=<name>` works without `--remove-data` too.
- **macOS:** there is no uninstaller. Quit Sethlans from the menu bar, run `/Applications/Sethlans.app/Contents/MacOS/sethlans --remove-data` to remove your data, then delete `/Applications/Sethlans.app`. By hand instead, delete `~/Library/LaunchAgents/com.dryadandnaiad.sethlans.plist` (the start-at-login entry), `~/Library/Application Support/Sethlans` and, if you chose another data folder, its `manager/`, `worker/` and `.sethlans-data`.
- **Any account, any OS:** the launcher's own command, run as that account with Sethlans stopped: `sethlans --remove-data` (Windows: `start /wait "" "C:\Program Files\Sethlans\bin\launcher\run_launcher.exe" --remove-data --remove-data-result <new file>`). Use it to remove another account's data before uninstalling. It is refused while Sethlans runs and as the Windows SYSTEM account.

What goes: the account's start-at-login entry (the Windows `Run` value, the macOS LaunchAgent or the Linux autostart file); in the data folder, `manager/`, `worker/` and the `.sethlans-data` marker; in the settings folder, `sethlans.ini`, the locks, `setup/`, `logs/`, `manager/`, `worker/`, the tray's marker files and an earlier setup's leftovers. Each folder is then removed only if it is empty. Anything else stays, and the command lists what it removed and what it left, with the reason. A folder that is a link, is owned or changeable by another account, or shows no sign of being Sethlans's is not touched.

`--remove-data` exits 0 when done (files that are not Sethlans's may stay), 1 when something could not be removed or was refused, and 2 when the whole run was refused. It uses `SETHLANS_SETTINGS_DIR` when set; the uninstallers clear it, so they always use the account's own settings folder. A `sethlans.ini` that `SETHLANS_SETTINGS_FILE` puts outside the settings folder is not removed.

### Option B: Docker (server deployment)

See [Docker Deployment](#docker-deployment) below.

### Option C: From Source (development)

#### Prerequisites

- Python 3.14+
- Node.js 20+ (for the Angular frontend)
- Git

#### Setup

```bash
git clone https://github.com/dryad-naiad-software/sethlans_reborn.git
cd sethlans_reborn

python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

pip install -r manager/requirements.txt -r worker/requirements.txt -r requirements-dev.txt
```

#### Running via the launcher (includes tray + setup page)

```bash
python launcher/run_launcher.py
```

On first run, the launcher prints the setup page's address and a setup token in the terminal, and opens the page in your browser at `https://localhost:8080/setup/`. If that port is taken, setup uses the first free port of 8080-8087; it never picks 8088 or 8089, which are Sethlans' own loopback ports. After Reset setup, it first tries the port Sethlans used before. The page asks for the token; Copy Setup Token in the tray copies it too. Later runs start the chosen mode directly.

- `--no-browser` does not open a browser; `--print-url` prints the address instead.
- `--reset-setup` resets setup (all data is kept) and starts the setup page. It is refused while Sethlans runs; use Reset setup in the tray then.

#### Running the manager directly (no launcher, no setup page)

```bash
python manager/run_manager.py          # Production mode
python manager/run_manager.py --dev    # Dev mode (hot reload)
```

On its own, the manager serves plain HTTP on loopback at `http://127.0.0.1:8090/` (API under `/api/`, docs at `/api/docs/`). HTTPS on port 8080 comes from Caddy, which the launcher starts in front of it. The manager needs an admin account: it makes one on its first start from the `SETHLANS_ADMIN_*` variables (see [Docker Deployment](#docker-deployment)), or from a finished setup.

Optional configuration via `sethlans.ini` (from source: `manager/sethlans.ini`; see `manager/sethlans.ini.example`, or set `SETHLANS_SETTINGS_FILE` or `SETHLANS_SETTINGS_DIR` to move it) or environment variables:

| Env Var | Description | Default |
|---|---|---|
| `SETHLANS_MANAGER_HOST` | Public address, where Caddy serves the manager over HTTPS (Waitress stays on loopback) | `0.0.0.0` |
| `SETHLANS_MANAGER_PORT` | Public HTTPS port, served by Caddy | `8080` |
| `SETHLANS_TLS_CERT_FILE` | BYO TLS certificate path | (auto-generated) |
| `SETHLANS_TLS_KEY_FILE` | BYO TLS key path | (auto-generated) |
| `SETHLANS_SECURITY_SECRET_KEY` | Django secret key | (generated default) |

#### Running the worker directly

```bash
python worker/run_worker.py
```

A worker that is not enrolled logs `not enrolled; run setup` and checks again every 60 s; it keeps running and its page stays up. Enroll it through the setup page (worker mode): the page finds managers by their broadcast or takes a manual URL, and the worker exchanges the enrollment key for an API token and pins the manager's TLS certificate.

For unattended / Docker deployments, set environment variables instead. With `SETHLANS_WORKER_ENROLLMENT_KEY` set, the worker enrolls at start with the manager at `SETHLANS_MANAGER_HOST` and `SETHLANS_MANAGER_PORT` (without them, with the one manager it finds by its broadcast):

| Env Var | Description |
|---|---|
| `SETHLANS_MANAGER_HOST` | Manager hostname / IP |
| `SETHLANS_MANAGER_PORT` | Manager port |
| `SETHLANS_WORKER_ENROLLMENT_KEY` | Shared enrollment key |
| `SETHLANS_WORKER_NAME` | Name this worker asks for at its first enrollment only (1-63 letters, digits, spaces and `. _ ( ) -`); a later rename is never undone. A value that breaks the rule stops the worker |
| `SETHLANS_WORKER_UI_PASSWORD_FILE` | File holding the worker page password, on one line. There is no default password: with none set, the page's control actions are refused |

The Blender scene cache (see [Scene uploads](#scene-uploads)) has four settings, section `scenes` of the worker's config, each overridden by `SETHLANS_SCENES_<KEY>`. They are read at start, so a change needs a worker restart; a value out of range or not a whole number falls back to its default with a warning.

| Env Var | Description | Default |
|---|---|---|
| `SETHLANS_SCENES_CACHE_MAX_GB` | Most disk space the cached scenes may use, in GiB (5 to 100,000) | `50` |
| `SETHLANS_SCENES_MIN_FREE_GB` | Free disk space, in GiB, a scene download must leave (1 to 10,000) | `20` |
| `SETHLANS_SCENES_MAX_AGE_DAYS` | Days an unused scene stays cached; `0` turns this off (0 to 3,650) | `14` |
| `SETHLANS_SCENES_STALL_SECONDS` | Seconds with no data before a scene download from the manager fails (10 to 3,600) | `120` |

Worker configuration is stored in a JSON config file at the OS-appropriate per-user data directory.

---

## Docker Deployment

Docker images are available for containerized deployments (alpha builds).

```bash
cd deploy/docker
cp .env.example .env
# Edit .env — set SETHLANS_SECURITY_SECRET_KEY (required) and SETHLANS_ADMIN_USERNAME
# Put the first admin's password on one line in ./secrets/admin_password (see below),
# and the worker page password on one line in ./secrets/worker_ui_password

# Manager + CPU worker
docker compose up -d

# Manager + NVIDIA GPU worker
docker compose -f docker-compose.yml -f docker-compose.gpu-nvidia.yml up -d

# Manager + ROCm GPU worker
docker compose -f docker-compose.yml -f docker-compose.gpu-rocm.yml up -d

# Manager only
docker compose up -d manager
```

Images are published to GitHub Container Registry:
- `ghcr.io/dryad-naiad-software/sethlans-manager`
- `ghcr.io/dryad-naiad-software/sethlans-worker-cpu`
- `ghcr.io/dryad-naiad-software/sethlans-worker-nvidia`
- `ghcr.io/dryad-naiad-software/sethlans-worker-rocm`

All containers run as non-root (uid 1000). Manager and CPU worker images support `linux/amd64` and `linux/arm64`.

The compose file bind-mounts `deploy/docker/data/` and `deploy/docker/config/`. On a Linux host Docker creates missing host folders owned by root, which uid 1000 cannot write; the manager then exits with code 3 and says so. Give the folders to uid 1000 once, from `deploy/docker`:

```bash
mkdir -p ./data/manager ./config/manager && sudo chown -R 1000:1000 ./data ./config && sudo chmod 700 ./data/manager
```

Whichever host user has uid 1000 then has full access to the manager's state, including its database and TLS private key.

The manager keeps its state (database, media, the optional `sethlans.ini`, TLS certificate, downloaded FFmpeg, logs) in its `/data` volume, so recreating the container (for example on an image upgrade) keeps it, including the certificate fingerprint workers have pinned. If you set `SETHLANS_MANAGER_PORT`, the manager serves and health-checks on that port inside the container; publish the same port.

The containers never enter setup mode. They are normally configured by their environment; the manager's `/data/sethlans.ini` is optional.

The manager needs an admin account. With none, it exits with code 12 and logs `there is no admin account`. On the first start it makes one from `SETHLANS_ADMIN_USERNAME` (optional `SETHLANS_ADMIN_EMAIL`) and the password in the file named by `SETHLANS_ADMIN_PASSWORD_FILE`. The compose file passes that file as the Docker secret `sethlans_admin_password`, from `deploy/docker/secrets/admin_password`. The password must pass the manager's password rules (at least 8 characters, not common, not all digits, not like the username); if it does not, the manager exits with code 11 and says why. The manager runs as uid 1000 and must be able to read the file:

```bash
mkdir -p ./secrets && chmod 700 ./secrets
# write the password on one line into ./secrets/admin_password, then:
chmod 600 ./secrets/admin_password && sudo chown -R 1000:1000 ./secrets
```

Once an admin exists, these values are ignored. You can then empty the file, but it must still exist. Instead of the variables, you can create the admin after the manager has exited with code 12:

```bash
docker compose run --rm --entrypoint "" manager python manage.py createsuperuser
```

To enroll workers, set `SETHLANS_SECURITY_ENROLLMENT_KEY` on the manager and the same value as `SETHLANS_WORKER_ENROLLMENT_KEY` on the workers (both are in `.env.example`). The key is 16 Crockford base32 characters (`0-9` and `A-Z` without `I`, `L`, `O`, `U`; hyphens are ignored). If the manager variable is unset, the manager makes a random key on first start. Generate a key and read the manager's current key with:

```bash
python -c "import secrets; print(''.join(secrets.choice('0123456789ABCDEFGHJKMNPQRSTVWXYZ') for _ in range(16)))"
docker exec <manager container> python manage.py show_enrollment_key
```

A GPU worker (NVIDIA or ROCm) starts with no graphics card ticked and renders on the CPU until its card choice is made. Choose GPU (or CPU and GPU) and tick the cards from the manager or the worker page, or set `SETHLANS_COMPUTE_METHOD=gpu` and `SETHLANS_COMPUTE_CARDS` (comma-separated PCI addresses, such as `pci:0000:01:00.0`, as the worker logs them at start under `Graphics cards (operating system list ...)`) in `.env`. Setting any of `SETHLANS_COMPUTE_METHOD`, `SETHLANS_COMPUTE_GPU_MODE` or `SETHLANS_COMPUTE_CARDS` fixes the whole card choice; the manager and the worker pages cannot change it. Leave all three unset to choose from the manager. `.env.example` lists these and `SETHLANS_COMPUTE_ALLOW_MANAGER_CHANGES`.

### Finding the manager from other machines

The manager announces itself every 3 seconds (UDP multicast to `239.150.74.50:8082`), and a worker's setup page lists the managers it hears. On Docker's own network these announcements stay inside Docker, so workers on other machines do not hear them. Give those workers the manager's address instead: `https://<host>:8080`, where `<host>` is the Docker host's name or LAN address. Type it on the worker's setup page, or, for an unattended worker, set `SETHLANS_MANAGER_HOST` and `SETHLANS_MANAGER_PORT`. A worker that itself runs in a container on Docker's own network does not hear any manager's announcements either, so it always needs those two settings.

For workers to find the manager by its announcements, run the manager with host networking. This is off by default and works with Docker Engine on a Linux host only. Docker Desktop (Windows, macOS, and Docker Desktop for Linux) runs containers in a virtual machine; its host networking is an opt-in setting that works at the TCP and UDP level, and Docker's documentation does not say that multicast reaches the LAN. It has not been tested with Sethlans, so on Docker Desktop give workers the address.

To turn it on, uncomment `network_mode: host` in the `manager` service of `docker-compose.yml` and comment out its `ports:` lines (with host networking Docker ignores the port mapping and only warns). The manager then uses the host's network directly and announces the host's LAN address. Before you switch:

- **Ports.** The container's ports are now the host's ports, so these must be free on the host: 8080/tcp (the HTTPS port, on all addresses), and 8088, 8089 and 8090/tcp on 127.0.0.1 (the manager's own loopback ports). A Sethlans manager installed on the same host uses the same ports, so the two cannot run at once. The announcements are sent to UDP port 8082; the manager does not listen on it. For another HTTPS port, add `SETHLANS_MANAGER_PORT=<port>` to the manager's `environment:` (there is no port mapping any more) and give workers that port; for the bundled worker, set `SETHLANS_MANAGER_PORT=<port>` in `.env`.
- **Local users.** The manager's loopback ports (8088, 8089, 8090) are then open to every user and program on the host, as with a manager installed on the host. 8090 serves the whole manager without TLS, and a program that takes one of these ports first receives the manager's traffic, logins included. Use host networking only on a host where you trust every local account.
- **Firewall.** The host's firewall now applies to the manager as to a manager installed on the host: open 8080/tcp (or your port) to your LAN. Docker no longer opens 8080 for you; it stays closed unless your firewall allows it.
- **The bundled worker.** The `worker` service can no longer reach the manager by the name `manager`, because a host-network container is not on the compose network. Set `SETHLANS_MANAGER_HOST` in `.env` to the host's LAN address (for example `192.0.2.10`). If the host's firewall limits 8080/tcp to your LAN, also allow the compose network's subnet (shown by `docker network inspect <project>_default`), not all of Docker's addresses.
- **PostgreSQL.** The PostgreSQL overlay (`docker-compose.postgres.yml`) does not work with host networking as it stands: the manager reaches the database by the name `db`.
- **Address.** On a host with several networks, set `SETHLANS_ENROLLMENT_ADVERTISED_IP` in `.env` to the LAN address workers should use; the announcements then go out on that address's network.

The TLS certificate stays the same when you switch (it is kept in `/data`), so workers that have pinned it do not need to enroll again; only the bundled worker's address changes, as above.

---

## Supported Render Configuration (Blender)

Unreal Engine settings will be documented here once the renderer lands.

| Setting | Options |
|---|---|
| Render Engine | Cycles, Eevee, Workbench |
| Device Preference | CPU, GPU, Any |
| Cycles Feature Set | Supported, Experimental |
| GPU Backends | OptiX, CUDA, HIP, Metal, oneAPI |
| Tiling Grids | None, 2x2, 3x3, 4x4, 5x5 |
| Blender Versions | Managed via database registry (defaults to latest LTS) |
| Render Settings | JSON overrides for any `bpy` property path (samples, resolution, etc.) |
| Output Formats | PNG, JPEG, TIFF, EXR, HDR, TGA |
| Video Assembly | MP4, WebM, MOV (via FFmpeg) |

### Blender sources

The manager and the workers get Blender's release list and builds from an ordered list of download sites. The default list is the official site, then three mirrors:

```
https://download.blender.org/release/
https://mirror.clarkson.edu/blender/release/
https://ftp.halifax.rwth-aachen.de/blender/release/
https://ftp.nluug.nl/pub/graphics/blender/release/
```

The release list and its SHA-256 checksums come from the first site that answers. A download moves on to the next site after any failure, a checksum mismatch included. To use other sites, set `sources` in the `[blender]` section of `sethlans.ini`, or the `SETHLANS_BLENDER_SOURCES` environment variable (which wins over the file), to comma-separated URLs. Either one replaces the whole default list. Only `https://` URLs are accepted. For example, a farm with its own mirror:

```ini
[blender]
sources = https://mirror.example.lan/blender/release/
```

With only your own mirror listed, the checksums also come from that mirror, so trust it as you would the official site.

---

## Development & Testing

### Install Dev Dependencies

```bash
pip install -r manager/requirements.txt -r worker/requirements.txt -r requirements-dev.txt
```

### Running Tests

```bash
# Unit tests (fast, fully mocked)
pytest tests/unit

# Integration tests (API endpoints, signals, component interactions)
pytest tests/integration

# E2E tests (slow — downloads Blender, runs real renders)
pytest tests/e2e
```

Frontend tests (Angular / Karma):

```bash
cd manager/frontend
npm install
npm test
```

Self-hosted CI (the self-hosted Linux GPU runner and the self-hosted Apple Silicon runner) does not run on push or pull request; start it with `bash tools/run_ci.sh` (or `tools/run_ci.ps1`). Add `--target linux-gpu` or `--target macos` (`-Target` in PowerShell) to run on one runner only; the default, `all`, runs both.

### Linting

```bash
flake8 --max-line-length 127 --max-complexity 10
```

### Building Native Installers

PyInstaller specs and per-platform packaging scripts live under `packaging/`:

```bash
# Windows
bash tools/build_windows_installer.sh

# macOS / Linux: see packaging/macos/ and packaging/linux/
```

---

## Project Structure

```
launcher/                                Bootstrap launcher (setup, start loop, tray, lifecycle)
  run_launcher.py                        Entry point for native installers (--reset-setup, --no-browser, --print-url)
  machine_loop.py                        The launcher's loop: setup, starting, running, failed, stopping
  setup_step.py                          The setup state: setup token, setup port, setup mode, setup banner
  reset_setup.py                         Reset setup (keeps all data)
  setup_helpers.py                       Port constants and port finders
manager/                                 Django manager (server)
  sethlans_manager/                      Django settings package (settings, urls, wsgi)
    setup_mode/                          Setup mode (run_manager --setup): the setup page's API
    first_start/                         First-start step: first admin, local worker trust
  workers/                               Main Django app
    models/                              Project, Asset, Job, TiledJob, Animation, Worker, etc.
    views/                               DRF views (one file per resource/domain)
    serializers/                         DRF serializers by domain
    services/                            Pure-function business logic (enrollment, Blender cache, FFmpeg parts check)
    signals.py                           Post-save handlers (assembly, thumbnails, manifests)
    constants.py                         Enums: RenderEngine, RenderDevice, TilingConfiguration, etc.
    image_assembler.py                   Tile assembly logic (Pillow)
  frontend/                              Angular 21 SPA (Material UI)
  run_manager.py                         Manager entry point (Waitress, fronted by Caddy)
  requirements.txt                       Manager runtime deps
worker/                                  Worker agent (client)
  sethlans_worker_agent/                 Python package
    agent.py                             Entry point & main loop
    job_processor.py                     Job polling, claiming, resource locking
    blender_executor.py                  Blender subprocess execution
    tool_manager.py                      Blender download/version management
    scene_cache/                         Blender scene cache: download once per scene hash, a work copy per render
    system_monitor.py                    GPU/CPU detection, worker registration
    setup_cli/                           One-shot setup commands the setup page runs (--setup-cards, -discover, -apply)
  run_worker.py                          Worker entry point
  requirements.txt                       Worker runtime deps
shared/                                  Shared modules across launcher/manager/worker/tray
  tray/                                  System tray helper (PySide6 / Qt)
  settings_file.py                       The settings file, sethlans.ini (location, reads, writes)
  frozen_paths.py                        OS-appropriate per-user data dir resolution
  tls_utils.py                           TLS certificate helpers
  run_tray.py                            Tray entry point
packaging/                               Native installer specs + per-platform scripts
  pyinstaller/                           PyInstaller .spec files (launcher, manager, worker, tray helper)
  windows/, macos/, linux/               Per-platform build / installer helpers
deploy/                                  Docker deployment
  docker/                                Dockerfiles, compose files, .env.example
tests/                                   All tests (three-tier pipeline)
  unit/                                  Fast, mocked unit tests
  integration/                           API endpoints, signals, component interactions
  e2e/                                   Full system tests (real server + worker + Blender)
tools/                                   Project scripts (test runners, installer builds, dev utilities)
requirements-build.txt                   Build-time deps (PyInstaller, PySide6-Essentials for the tray helper, requests, psutil, Waitress)
requirements-dev.txt                     Test / dev deps (pytest, pytest-qt, flake8)
```

---

## License

This project is licensed under the [GNU General Public License v2.0 or later](https://www.gnu.org/licenses/old-licenses/gpl-2.0.en.html). See [LICENSE](LICENSE) for the full text.

The tray helper links against Qt (PySide6, LGPLv3); the launcher does not use Qt. The combined binary distribution is licensed as GPL-3.0-or-later under the "or later" clause. Project SPDX tag remains `GPL-2.0-or-later`; Qt attribution is bundled in the installer's `licenses/` directory and surfaced via the tray's "About Sethlans" menu action.

Copyright (c) 2025 Dryad and Naiad Software LLC
