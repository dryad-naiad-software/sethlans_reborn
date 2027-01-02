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

> **Status: alpha.** Nothing has been released yet. The Blender pipeline is implemented and under active testing. Unreal Engine rendering (stills and Level Sequences through Movie Render Queue) is implemented on Windows and Linux workers with Unreal Engine 5.8 and is under testing; Unreal workers on macOS are not implemented yet. See [Project Direction](#project-direction-blender-and-unreal-engine).

---

## Project Direction: Blender and Unreal Engine

Sethlans started as a Blender render farm. It is becoming a farm for **both Blender and Unreal Engine**, with neither treated as an add-on to the other. Both renderers share one job core: projects, the job lifecycle, claiming, heartbeats, output upload, thumbnails, animation tracking, and FFmpeg video assembly. What differs per renderer sits behind a renderer field on each project and job, per-renderer validated settings, and a per-renderer executor on the worker.

### How the two renderers differ

| | Blender | Unreal Engine |
|---|---|---|
| **Project delivery** | Upload a `.blend` file, or a `.zip` with the `.blend` and its linked assets (both implemented; see [Scene uploads](#scene-uploads)) | The project is kept as a `.zip` on a shared network path (UNC). Workers copy it locally, extract it, and render from the local copy. Nothing is uploaded to the manager, since Unreal projects run to many gigabytes |
| **Engine versions** | Workers install the registered Blender versions, from the manager first (see [Blender from the manager](#blender-from-the-manager)) | Unreal Engine 5.8 to start. Workers use a local install that must match the job's **exact** engine build (version and changelist) |
| **Rendering** | Blender in background mode | `UnrealEditor-Cmd` running Movie Render Queue headless, one process per GPU (Windows and Linux workers for now) |
| **Animations** | One job per frame (optionally tiled) | Whole shots packed into jobs balanced by frame count; long shots are split and short ones grouped |
| **Audio** | n/a | Rendered by a separate audio job for each unbroken run of shots, then muxed into the assembled video |
| **Tiled stills** | Tiles spread across workers, assembled with Pillow | Not implemented yet (planned: Movie Render Queue high-resolution tiling on a single worker) |
| **Settings** | JSON overrides for any `bpy` property | The artist's Movie Render Queue preset, plus farm default console variables and per-project overrides |

### Unreal Engine design points

- **Local project cache.** Workers copy the project archive from the share, extract it to fast local storage, and reuse that copy until the archive changes. Rendering directly from the share is not supported, because it is too slow on networks below about 10 Gbit. A worker that cannot reach a project's share does not claim its jobs.
- **The artist's project is never modified.** Sethlans never changes the archive on the share or anything in it. Everything the farm needs (render queue settings, console variables, warm-up, file overlays) is applied to the worker's local copy, and each job's changes stay separate from every other job's.
- **Automatic warm-up.** The first render of each sequence on a node (on a machine with several cards, once for each job it runs at the same time) runs a warm-up pass over the shots of the sequence. When a sequence has many shots (more than about 60), a part of it warms up only its own shots, so a later part with other shots runs its own. The warm-up runs again after the sequence's console variables change, or when the last warm-up (or the last render of the whole sequence in one piece) is more than ten days old (Unreal forgets unused cache entries after two weeks), so that shaders and kernels are compiled before the render. A warm-up ends only when Unreal has finished preparing the meshes, textures and shaders it was asked for, so the first one of a big project can take long (up to an hour; the worker setting `warmup_timeout_seconds` changes that); when everything is already prepared, it waits about a minute after the last shot. A warm-up that has finished also counts when Unreal then crashes while it closes; the job's summary has a warning about it.
- **Validation beyond exit codes.** Workers check render logs for cancelled compilations, memory-budget warnings, and GPU driver errors, and confirm the expected frame count before reporting success.
- **Any GPU vendor.** Nodes render with whatever GPU they have; only on Linux, Unreal work goes to NVIDIA and AMD cards alone for now (see [Unreal on Linux](#unreal-on-linux)). The cards a machine renders on must all be of one brand.
- **Several Unreal jobs on one computer.** A worker with more than one graphics card can run one Unreal job on each. It takes a further job only when the computer's main memory is enough for it beside the ones that run. If main memory runs low all the same, the worker stops the job it took last and gives it back to the queue, where it starts again from the beginning, here later or on another machine. This does not count as a failure. The worker then runs one Unreal job at a time for a while: at least half an hour, and until the job that stayed has ended. A job that runs alone is never stopped for this.
- **Memory test before the first render.** Before a project renders on a card, a short test measures its peak graphics memory. The biggest card of each brand tests first; a smaller card of that brand skips its own test when the measured peak is under 60% of its memory. When a shot does not fit a card and texture streaming is off in its preset, the worker tests it once more with streaming on, which needs less graphics memory. This second test is shorter when the first one has just warmed up the whole sequence. If it then fits, that card renders the shot that way; the first frame after a cut can look slightly soft, and the render can be somewhat slower on some cards. The project's own settings are never changed, and this works for Movie Render Queue presets only. If a render turns out not to fit its card after all, Sethlans corrects the result and, where streaming can help, tests the shot once more with streaming on. The test looks at the first picture of each shot, of at most 256 shots spread over the sequence; when there are more, the result says so, for example "256 of 800 shots tested".
- **Waiting for materials and loading.** With a Movie Render Graph preset, the farm lets Unreal finish the materials and other assets it is still preparing, and the levels, textures and grass it is still loading, before it goes on rendering, unless the preset itself sets this otherwise. Movie Render Queue presets do this by default. This can need more graphics memory; the memory test measures with the same settings.
- **Preview pictures.** Each finished piece of an Unreal sequence gets a small preview picture, made from its last frame (PNG frames only; EXR frames get none).
- **Sounds that start in the middle of their file.** Before the sound of a video is rendered, the worker prepares the sounds that the sequence and its map use, in its own copy of the project, so that trimmed clips, and music that goes on in a later shot, start in time to within about one picture, on a very busy computer two, and do not fall silent there. Sounds that come with Unreal Engine itself, and sounds that a Blueprint only picks while the video plays, are not prepared. When the worker could not prepare a sound, or Unreal reports that one was not loaded in time, the job shows a warning with the name of the sound: it may start about 0.1 to 0.2 seconds late. A MetaSound can start a little later than the other sounds, without a warning, because Unreal builds it only when it starts to play.
- **Sound that could not be lined up automatically.** The worker measures how far the sound of a part lies beside its picture, and the farm corrects it. When that measurement is not certain, the farm still takes back what it knows: with a Movie Render Graph preset, Unreal leaves out the first 7 frames of sound of every sound job that begins in the middle of a scene, for example when you render only a later shot. The version then shows a warning with what was applied. A sound may still start a few hundredths of a second late. A sound offset that you set for the preset (the project's `unreal_sound_offsets` in the API) is added to this, so one number fits every part. It must not include the 7 frames. If you set a number earlier for such a part and it included the 7 frames, take them out.
- **Failures sorted by cause.** A worker reports whether a failed Unreal job was the machine's fault or the project's (for example a project that does not turn on Movie Render Queue). Only a machine failure is retried on another machine.
- **No crash reports to Epic.** The worker starts Unreal with its automatic crash reports to Epic Games switched off. The log stays on the worker. Only a crash in the first moments of Unreal's start, before it has read its settings, can still be reported. The Unreal editor people use on the same computer keeps its own crash report setting.
- **Per-shot timing records.** Render time per shot, node and GPU is recorded so later versions can balance jobs by measured cost instead of frame count.
- **Who may send Unreal work.** Admins, and users an admin has given the Unreal permission (see [Users and roles](#users-and-roles)).
- **What it needs for now.** The worker needs Windows or Linux and its own Unreal Engine 5.8 install; Linux needs a few more steps (see [Unreal on Linux](#unreal-on-linux)). Unreal rendering is off on a new worker: turn it on at setup or on the worker's page, tick a graphics card, and restart the worker. Unreal jobs do not need Blender: the worker takes them even while no Blender version is installed on it, with at most a pause to install one. Set the share twice, to the same path: on the manager under **Shared folder** on the Settings page (or through the API, `PUT /api/sethlans-share/`), and on each worker with `SETHLANS_UNREAL_SHARE`. Unreal projects are created through the API; the web app cannot create them yet. Movie Render Graph presets that contain a Branch node, a Select node or a subgraph are refused for now; send a copy of the preset without them. If renders on Windows fail with a lost graphics device, see [Longer graphics timeout](#longer-graphics-timeout-windows).

### Unreal on Linux

A Linux worker renders the same project archives as a Windows worker, and both can work in one farm. Projects need no change for it unless they are among the cases below.

**Setting it up**

1. **Unreal Engine.** Download Unreal Engine 5.8 for Linux from Epic and unpack it on a disk of this computer. It must be the same build as the one the project was sent for. The folder, the folders above it and its programs must belong to root or to the account the worker runs under, and no other account may be able to change them.
2. **The shared folder.** Connect ("mount") the share that holds the project archives as an SMB share for the whole system (type `cifs`, for example in `/etc/fstab`), under the same server name as in `share` below, so that the worker's account can read it. The worker then finds it by itself. A folder opened only in the file manager is not found. In every other case (NFS, another server name, mounting on demand, or this computer holds the share) name its folder in `share_folder`.
3. **The worker's settings.** Add this to the worker's `config.json` (`~/.local/share/sethlans/worker/config.json`), inside the outer braces, with your own folder and address:

   ```json
   "unreal": {
     "engine_paths": "/opt/UE_5.8",
     "share": "\\\\server.example\\unreal",
     "share_folder": "/mnt/unreal"
   }
   ```

   If the file already has an `"unreal"` part (it has one once Unreal was turned on or off at setup or on the worker's page), add these lines to that part instead of adding a second one. Every entry but the last ends with a comma.

   `share` is the same address as on the manager, with every backslash written twice. Leave `share_folder` out when the worker finds the share by itself. Put `:` between several engine folders. The environment variables `SETHLANS_UNREAL_ENGINE_PATHS`, `SETHLANS_UNREAL_SHARE` and `SETHLANS_UNREAL_SHARE_FOLDER` do the same.
4. **One tick.** On the worker's page, tick an NVIDIA or AMD graphics card and turn on "Render Unreal jobs on the ticked card", then restart the worker. The page then says whether the shared folder was found and, if Unreal is off, why and what to do.

**What to know**

- **Which cards were tested.** On Linux so far two models. The NVIDIA GeForce RTX 5080 with driver 615.71.10 rendered small test scenes and, from one complete sample project, the memory test and several shots with their sound; the pictures look the same as those from Windows. The AMD Radeon RX 7900 XT with the Mesa driver 26.2.4 rendered small test scenes and, from the same sample project, with ray tracing, the memory test and several shots; for some of them it also rendered the sound, which was complete. Eight pictures were compared with those from the NVIDIA card and look the same. A project can need more graphics memory on one make than on the other (this sample project: about 13 GB on the NVIDIA card, about 16 GB on the AMD card), so a result from one make is never used for the other (see "Memory test before the first render" under [Unreal Engine design points](#unreal-engine-design-points)). The renders of the sample project used a classic Movie Render Queue preset. Presets of the newer Movie Render Graph were rendered on both cards too, on the NVIDIA card on 2026-12-29 and on the AMD card on 2026-12-30, but only in small test scenes, not yet in everyday work. Two of the NVIDIA cards in one computer, and two of the AMD cards in another, also rendered at the same time, without a fault, for about a minute and a half and about two minutes; the second job started while the first one was rendering and did not disturb it. Longer renders on two cards have not been tested yet. Cards of other makes, such as Intel, have not been tested with Unreal on Linux yet, so a Linux worker takes no Unreal work on them for now, nor on graphics built into a processor, and its page says so. Blender renders on them as before.
- **Not as root.** Unreal Engine refuses to run as root. Run the worker under an ordinary user account.
- **Memory size.** `SETHLANS_UNREAL_VRAM_MB` cannot be used on Linux. The worker needs the measured memory to show that a render ran on the ticked card; with the setting, Unreal stays off.
- **Network.** While it runs, Unreal Engine opens a network port without a password (1985/tcp, or another one when that is taken), on Windows too. Keep it closed to other networks with the computer's firewall; the worker itself needs only the ports listed under [Linux](#linux). On Windows the Sethlans installer adds a rule that lets this port in, so that Windows does not ask; limit the rule "Sethlans Unreal Editor (...)" to your local network, as shown for the other rules under [Windows](#windows).
- **Signing out.** On many systems, signing out ends the programs you started, the worker and its render included. So stay signed in; a worker with nobody signed in has not been tested with Unreal.
- **One account for Unreal.** If somebody also works in Unreal on this computer, run Sethlans under the same account. Two accounts cannot both use Unreal's cache until the computer restarts.
- **Rights on the graphics card.** A worker that runs with nobody signed in may need its account in the groups `render` and `video`.
- **A graphics card that stops answering.** The render ends, and another computer takes it. If the card hung, or this happened three times in a row, this computer stops using that card for Unreal, refuses that project, or both, until the worker restarts, and the worker's page says so. Restart the worker to try again, and the computer if that does not help. When two computers refuse the same uploaded version of a project for this reason, the manager gives out no more of its jobs, and the project's page says so. Change the project and send it again, or let an admin press **Let it go on** there; the computers that refused it still need their worker restarted.
- **A full graphics card.** When a render fills the graphics card's memory and texture streaming can help, it goes back to the queue, once per computer, and waits for a new memory test with streaming on. Otherwise it counts as a failed try, and another computer takes it.
- **Plugins that need Python packages.** When a project turns on such plugins, Unreal downloads the packages again for every job, on Windows too, so the computer needs internet; on Linux a proxy is not used. Without a connection the plugin may not work. The job then shows a warning, and when it fails, the reason mentions the missing packages too.
- **Disk space and first render.** Project copies may use up to 200 GB, and 20 GB stay free (`SETHLANS_UNREAL_CACHE_MAX_GB`, `SETHLANS_UNREAL_MIN_FREE_GB`). The first render of a project takes longer, because Unreal prepares its shaders for this computer.

**What is different from Windows**

- **The pictures can differ slightly.** So all frames of one shot are rendered on one system, Windows or Linux; different shots of a video may come from different systems. If no computer of a shot's system can go on, the others finish the shot after about 10 minutes, and the version carries a note that names it, so that you can look at it.
- **Most videos inside a project do not play.** Unreal's usual video player exists on Windows only. The render finishes, and a warning names the first few files. Use an image sequence instead if it matters.
- **A Linux computer leaves some projects to others, mostly to Windows:** those that use only the older shader model 5, those with their own code or a plugin that has no Linux build or is not installed in this computer's Unreal Engine, and those with a setting for Windows alone that changes the picture or the sound and cannot be carried over. The worker carries over the Windows settings it knows to matter, and warns about the others.
- **Ray tracing** needs a graphics driver that has it in Unreal; on AMD cards that support it, that is Mesa 26 or newer, not AMD's own driver. A computer whose driver does not have it leaves such projects to others.

**When a computer cannot do a job.** The worker checks a project before it renders it. If the picture or the sound would not be as on Windows, it hands the job back with the reason, and another computer takes it. That does not count as a failed try. A render that no other computer can take stays in the queue or ends in `ERROR`; the project's page shows the reason under "Memory tests". Once the cause is gone, restart that worker; an admin can then have the project tested again through the API (`POST /api/projects/<id>/unreal-measurement/retry/` with `{"job_id": <id of one of its render jobs>}`, once for each sequence and preset). A sound job or a search for shots that no computer can take ends in `ERROR` with the reason.

### Rollout

Done so far:

1. **Proof of concept on Windows:** a local Unreal install renders a single still from a shared project, end to end through the manager.
2. **Data model and API:** renderer field, Unreal job settings, shared-project delivery, exact-build routing, farm and per-project console variables.
3. **Sequences:** shot discovery, shot-aware job packing, the audio job and muxing, and multiple GPUs per node.
4. **Linux workers:** engine, graphics card and driver detection, and the share through the mount table (see [Unreal on Linux](#unreal-on-linux)).

Still to come:

5. **macOS workers.**
6. **Tiled Unreal stills.**
7. **Project archives:** Blender `.zip` project uploads are implemented; the manager packaging an Unreal project folder into a `.zip` on the right share is planned.
8. **Dashboard:** sequence submissions, versions, downloads, memory-test status and the share setting are in the web app; the renderer picker for new projects and per-project console variables are not yet.
9. **Documentation and helper scripts:** node setup, warm-up.

Later: Unreal workers in Docker, cost-based job balancing, splitting Unreal tiled stills across workers, Unreal versions other than 5.8, and other ways to deliver Unreal projects (live project directories, source control).

---

## Core Features

The features below describe what is implemented so far (alpha), mostly for Blender. The shared machinery (distribution, enrollment, worker approval, priorities, scheduling, setup, tray, installers, dashboard) serves Unreal Engine too.

- **Distributed Rendering** — Deploy worker agents on any machine (Windows, macOS, Linux) to process render jobs in parallel across your network.
- **Tiled Rendering** — Split high-resolution frames into a grid of tiles (2x2 up to 5x5) for parallel rendering, with automatic assembly of the final image.
- **Animation Support** — Render animation sequences frame-by-frame across workers, with optional per-frame tiling, FFmpeg video assembly and a zip of the finished frames (see [Videos and frames](#videos-and-frames)).
- **Automatic Blender Management** — Each worker's version sync installs the Blender versions the manager requires, from the manager first and from the configured Blender sources otherwise (see [Blender from the manager](#blender-from-the-manager)). A job runs only with its exact installed version; a job whose version is missing goes back to the queue. Admins choose the supported Blender versions and the default one on the Blender versions page; a new manager starts with Blender 4.5 LTS.
- **Job Priorities and Retries** — Low, Normal, High and Urgent priorities; a failed job is retried on other machines; whole projects can be paused (see [Job assignment](#job-assignment)).
- **Device Benchmarks** — Each render device of a worker is benchmarked before it takes Blender jobs; the speed is shown in the details of a machine on the Machines page and keeps the last frames of a job off much slower devices.
- **Worker Approval** — A newly enrolled worker waits until an admin accepts it on the Machines page; admins can also turn off, rename and remove workers, and get alerts when one goes offline (see [Managing workers](#managing-workers)).
- **Users and Roles** — Admins and users; users see only their own projects, and sign-up with admin approval is available. Anyone can protect their own account with a code from their phone (see [Users and roles](#users-and-roles)).
- **Scene Checks** — Scenes of users who are not admins are checked on the manager and the worker before they render (see [Scene checks](#scene-checks)).
- **GPU-Aware Job Routing** — Jobs requiring GPU rendering are only offered to workers with GPU capabilities. Supports CUDA, OptiX, HIP, Metal, and oneAPI backends.
- **GPU Split Mode** — Workers can run GPU and CPU renders simultaneously, with thread-safe resource locking and automatic CPU thread scaling.
- **HTTPS Transport** — All communication is encrypted via TLS. Caddy serves the manager over HTTPS; the manager auto-generates a self-signed certificate at first run, or uses your own (see [TLS certificate](#tls-certificate)).
- **HMAC Enrollment** — Workers discover the manager via UDP multicast and enroll using an HMAC-signed handshake that exchanges a shared key for an API token and TLS certificate fingerprint.
- **Idle Detection & Scheduling** — Workers detect when a machine is idle before claiming jobs, yield mid-render when the artist returns, and honor configurable time windows for rendering (see [When a worker takes jobs](#when-a-worker-takes-jobs)).
- **First-Run Setup** — A page in the browser, served by the manager, asks a few questions one after the other: what this computer shall do (manage, render or both), which graphics cards may render, your account. The last step shows your choices; its closed section "More settings" has the data folder, the computer's name, network and database. Run it again with Reset setup, which keeps all data. Setup downloads nothing.
- **Tray Helper** — The tray menu follows the launcher: Open Setup and Copy Setup Token during setup; the status, Open Sethlans, Open worker page, a More submenu for everything else and one Quit while running; the reason, View Logs, Restart and Reset setup after an error while setting up, starting or running. Cross-platform (Windows, macOS, Linux) via Qt.
- **Running Unattended** — Sethlans starts when you log in (installed builds; on by default, with a setup checkbox and a tray item), and the launcher restarts a manager, worker or Caddy that stops on its own (see [Running unattended](#running-unattended)).
- **Native Installers** — PyInstaller-based installers for Windows, macOS, and Linux bundle the launcher, manager, worker, and tray helper into a single app.
- **Docker Deployment** — Dockerfiles and compose files for containerized manager and worker deployments, with NVIDIA and ROCm GPU support.
- **Web App** — Angular 21 + Angular Material frontend with project/job/worker/animation management, live status, and file upload. Single jobs, tiled jobs and animations are created from the project page. It comes in light and dark: it follows the system's setting until you pick one in the menu. The pages need no internet connection, fonts and icons included, and fit a phone.
- **Project Management** — Organize jobs and assets into projects with pause/resume control over all associated work.
- **RESTful API** — Full API built with Django REST Framework, with interactive Swagger documentation for admins.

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

Starts Sethlans on each machine, together with the tray helper. If setup is not finished, it opens setup mode with a new setup token. Once setup is saved in `sethlans.ini`, it starts what you chose: manager, worker or both. Caddy starts in front of the manager only once the manager is listening. If one of these parts stops on its own, the launcher starts it again (see [Running unattended](#running-unattended)). Only one launcher can run per settings folder. The tray's Restart, Reset setup and Quit reach the launcher through small marker files.

### Django Manager (`manager/`)

The central hub. Serves the REST API and the Angular dashboard, or, in setup mode, only the setup page; creates the first admin account on its first start; manages accounts, projects, assets, jobs, animations, tiled jobs, and worker enrollment and approval; spawns child jobs for animations and tiled renders; assembles final output images from completed tiles; generates video from animation frames; and keeps a cache of Blender builds for its workers.

**Tech:** Django 5.2, Django REST Framework, django-filter, drf-spectacular, Waitress (WSGI on loopback) behind Caddy (TLS on port 8080), Pillow, SQLite / PostgreSQL / MySQL, Angular 21 + Angular Material

### Worker Agent (`worker/`)

A standalone Python application that runs on each rendering machine. It enrolls with the manager via HMAC handshake, pins the manager's TLS certificate fingerprint, polls for available jobs once an admin has accepted it, benchmarks its render devices, manages local Blender installations, executes renders via subprocess, and uploads results. Supports idle detection, artist-return yielding, and scheduled rendering windows. An Unreal Engine executor sits beside the Blender one (Windows and Linux workers for now); the worker picks an executor by the job's renderer. Its own page (HTTPS on port 8081, behind the worker's own Caddy) shows its state and what it works on, and lets you control the worker, with the page password (see [Managing workers](#managing-workers)).

**Tech:** Python, Requests, psutil, cryptography

### Tray Helper (`shared/tray/`)

System-tray indicator whose menu follows the launcher's state:

- **During setup:** Open Setup, Copy Setup Token and View Logs.
- **While running:** the status on top, then Open Sethlans (the web app), Open worker page, the More submenu and Quit Sethlans, which stops everything on this computer. More holds Restart manager, Restart worker, Logs (Manager, Worker and Launcher), Start when I log in, Reset setup and About with the version. A computer that runs only the manager or only a worker shows only the lines that apply to it. The status gives the manager's state with its workers online, jobs rendering and jobs queued, and "This computer" says whether its worker is idle, rendering, paused, not enrolled, waiting for approval, disabled on the manager or not answering.
- **After an error:** the title "Sethlans stopped on an error", the reason, View Logs, Restart and Reset setup. This covers any unexpected error while setting up, starting or running, not only a failed start. Restart, Reset setup or Quit leaves this state.
- **Start when I log in:** a check item, under More while running and in the menu after an error, that turns the login start on or off (installed builds).
- **Restarts paused:** when a part keeps stopping and its restarts are paused (see [Running unattended](#running-unattended)) while the rest still runs, the menu's top line says so, for example "The worker kept stopping; restarts are paused".

It also shows state-change notifications ("Sethlans is running", "Sethlans stopped on an error"); a start gives none, only the menu says "Sethlans is starting...". There is no splash window. Built on **PySide6** (Qt) for unified cross-platform support; it is the only part of Sethlans that uses Qt.

#### Platform notes

- **Linux (GNOME):** GNOME 46+ on Wayland does not render tray icons natively. Install the [**AppIndicator and KStatusNotifierItem Support**](https://extensions.gnome.org/extension/615/appindicator-support/) GNOME Shell extension and enable it; the Sethlans tray icon will then appear in the top-right panel. KDE Plasma works out of the box — no extension required. X11 sessions (including XRDP) also work out of the box.
- **Windows 11:** by default, tray icons are hidden in the overflow flyout (the caret/chevron to the left of the clock). To keep Sethlans always visible, drag the icon from the flyout onto the taskbar tray, or toggle it on under **Settings → Personalization → Taskbar → Other system tray icons**.
- **macOS:** the launcher app (`Sethlans.app`) runs in the menu bar only (`LSUIElement=true` in its `Info.plist`): no Dock icon, no App Switcher entry and no window on launch. The tray helper behaves the same.
- **Headless Linux:** with no display (neither `DISPLAY` nor `WAYLAND_DISPLAY` set) there is no tray; the launcher logs one line saying so and carries on. Stop Sethlans with a stop signal (SIGTERM, or Ctrl+C / SIGINT in its terminal). To reset setup, stop it first, then run `sethlans --reset-setup`. The setup page and the worker page stay reachable on the LAN.

---

## Key Workflows

**First-run setup (single-workstation install):**
No finished setup in `sethlans.ini` → the launcher starts setup mode with a fresh setup token (printed in the terminal, and in the tray under Copy Setup Token) → the setup page asks for the token, then step by step for the mode (manager / worker / both), the cards and the admin account → one submit writes `sethlans.ini` → setup mode ends and the launcher starts the chosen mode → the manager creates the admin account on its first start.

**Enrollment:**
Worker discovers manager via UDP multicast (or manual URL) → HMAC-signed enrollment exchanges shared key for API token + cert fingerprint → worker pins the manager's TLS certificate → the worker waits for approval until an admin accepts it on the Machines page (the worker on the manager's own machine, set up together with it, is accepted at once) → each render device is benchmarked → the worker takes jobs.

**Job lifecycle:**
`QUEUED` → worker polls & claims (`RENDERING`) → render → upload output → `DONE` / `ERROR` (a failed job goes back to `QUEUED` for another machine, up to two times; see [Job assignment](#job-assignment))

**Tiled rendering:**
Parent TiledJob spawns an NxN grid of child Jobs → each tile rendered independently → signal auto-assembles final image → tile cleanup.

Tiled renders can be saved as PNG, JPEG, TIFF, BMP or Targa, not as EXR or HDR; 16-bit PNG and TIFF tiles are joined in full 16 bits. Large pictures are joined with little memory, one row of tiles at a time; only a JPEG is held in memory as a whole. The whole picture can have at most 65,536 x 32,768 pixels, a JPEG 32,768 x 32,768, or as many in another shape. A single tile can have at most about 178 million pixels, and one row of tiles 32,768 x 16,384 or as many in another shape: if the manager refuses a size for that reason, use more tiles. JPEG and Targa pictures can be at most about 65,500 pixels wide and high, and TIFF and BMP files must stay below 4 GiB (a 16-bit TIFF: about 713 million pixels, 535 million with transparency; the manager refuses a larger one at the start only when the render settings name the 16 bits and the colour mode, otherwise it can still fail when it is put together). A picture with more than about 178 million pixels is joined as usual, but has no preview in the web app. Each tile is rendered on its own, so effects that look at nearby pixels (many Eevee effects, denoising, compositor glare or blur) can show seams.

**Animations:**
Spawns one Job per frame (or NxN tile Jobs per frame if tiling is enabled) → tracks per-frame progress → `DONE` when all frames complete → optional FFmpeg video assembly, and more videos later, one at a time (see [Videos and frames](#videos-and-frames)).

**Estimates:** the API gives an estimated time left (`estimated_seconds_left`) for animations, tiled jobs and Unreal sequences, and an estimated progress (`estimated_percent`) for each frame, tile or sequence piece that renders right now. Both come from the time the finished pieces of the same render took, so there is no estimate before the first piece is finished, while nothing of it renders, or while a paused project or queue holds back waiting pieces. Failed, canceled and paused pieces do not count until they wait in the queue again. The estimates cover the pictures, not joining tiles, sound or video. For admins, the worker list also names the jobs each machine renders right now (`running_jobs`), with their project, the frame, tile or shot, the estimated progress and the newest finished picture of the same render.

**Render history:** the API keeps one line for each finished try of an image, frame, tile or Unreal sequence piece (`render-history/`): when it started and ended, whether it was done, failed, handed back or canceled, and for a failed try whether it was tried again. Users see the tries of their own projects, admins those of every project with the machine and the graphics card. Names stay as they were when the try ended, also after a project, render or machine is renamed or deleted; a user no longer sees the tries of a deleted project. Lines are kept for 90 days. Memory tests, speed tests and sound are not in it. Admins read it in the web app under **History**: the newest first, by default the last 7 days, with a search and choices for the project, the machine, the result and the period. These stay in the address of the page. The list does not move while you read it; a button above it says when something newer has ended.

**Logs:** admins read the manager's log and the log of each machine in the web app under **Logs** (`manager-log/` and `heartbeat/<uuid>/log/` in the API), at most the newest 700 lines. A machine sends its lines only when an admin asks, with its next contact to the manager, usually within seconds; the manager never connects to a machine, and the machine notes in its own log for which user it was sent. Passwords, keys, tokens, account names in folder paths and the names of file servers are left out before anything is sent, and once more on the manager. The manager keeps the last copy of each machine for 24 hours, so it can also be read while the machine is offline. Users who are not admins do not see logs.

**Failed assembly:**
If the tiles of a tiled job or an animation frame cannot be joined, it ends in `ERROR` with the reason. If the manager stops while joining them, this happens at its next start. The rendered tiles are kept.

- **The cause is gone** (a full disk, for example): an admin chooses "Join the tiles again" in the "..." menu of the render on the project page, or calls `retry-assembly/`. Nothing is rendered again.
- **A tile image is missing or damaged:** requeue the tiled job or animation. Only the tiles that cannot be used are rendered again.
- **A tile's job was deleted:** create the tiled job or animation again.

**Deleting:** Deleting a render or a single job also removes its picture files and videos. Only a piece of an Unreal version leaves its frames: they belong to the version and go when the version is deleted. A job cannot be deleted while an image, video or sound is being made from it. Deleting a scene deletes its renders too, with their files. A file in use at that moment stays and is removed at a later start, once it is 30 days old.

**Deleting one piece:**
You can delete a single job of a larger render. The larger render then goes on with what is left:

- **A tile:** the image can no longer be joined. The other tiles still render, then the tiled job or the frame ends in `ERROR` with the reason.
- **A frame of an animation without tiles:** the animation is `DONE` when all the frames that are left are done. Its video needs every frame, so the video ends in `ERROR`. If you delete every frame before the animation is done, it ends in `ERROR`.
- **A piece of an Unreal version:** if its frames were not all rendered, its shots end in `ERROR`; send the sequence again. If you delete a sound render that is still needed, the sound of its shots ends in `ERROR`.

### Scene uploads

A Blender scene is uploaded when you create a project: a `.blend` file, or a `.zip` that holds one, up to 10 GiB.

- **Preparing the scene.** Workers render only what the upload holds. File > External Data > Pack Resources packs images, sounds, fonts and volumes into the `.blend`. Linked libraries, movies, image and VDB sequences, Alembic and USD caches, and simulation caches on disk go in a `.zip` with the `.blend` instead (Pack Resources keeps only one file of a VDB sequence). For a zip, keep paths relative (File > External Data > Make Paths Relative), keep every file in the `.blend`'s folder or below it, and zip that folder. Match the letter case of every file name: on Linux workers `Tex.png` and `tex.png` are different files.
- **Zip rules.** If one entry breaks a rule, the whole zip is refused and the message names the rule. Not allowed:
  - absolute paths, `..`, links and encrypted entries;
  - compression other than stored or deflate, or a zip-bomb compression ratio;
  - two names that differ only in letter case, one name used as both a file and a folder, or a folder entry that holds data;
  - names Windows cannot store, or that look like a Windows short name (`~` and a digit, as in `tex~1.png`);
  - more than 200,000 entries, 64 GiB unpacked or 100 `.blend` files.
- **Reading the scene.** The manager reads the scene at upload: engine, samples, resolution, frame range and frame rate. The job forms open with these values. Samples, resolution and similar settings are sent only when you change them; the rest come from the scene itself. A failed read never fails the upload: the forms then use fixed defaults and send every value, and the project's owner or an admin can read the scene again. For a user who is not an admin, a scene that could not be read cannot be rendered (see [Scene checks](#scene-checks)).
- **Several `.blend` files.** A zip with more than one `.blend` asks you to choose the scene to render, on the upload page or later on the project page. Jobs are refused until one is chosen.
- **A full disk.** The manager keeps 5 GiB free on the disk of its data folder. While it arrives, a scene needs twice its size. A scene that would leave less is refused with a message that says so, in the web app and the Blender add-on before anything is sent: free some space there, then upload it again. Admins get an alert before that (see [Managing workers](#managing-workers)). Finished pictures, frames and sound from the workers are still accepted until 1 GiB is left. After that a worker keeps a finished result and sends it again every minute for an hour; then its job goes back to the queue, which does not count as a failed try, and the job says why.
- **On the worker.** A worker downloads each scene once, checks its SHA-256 and keeps it in a scene cache. Each render works on its own copy; the cached files stay read-only. By default the scene cache and the Unreal project cache share one disk. When space runs short, the cache that needs room first removes its own unused entries, oldest first. If that is not enough, and removing unused entries of the other cache would cover the rest, those go too. Nothing in use is removed. Scenes unused for a number of days are also removed (see the `SETHLANS_SCENES_*` settings under [Running the worker directly](#running-the-worker-directly)).

### Job assignment

- **Priorities.** Every job, animation, tiled job and Unreal sequence has a priority: Low, Normal (the default), High or Urgent. Workers get the highest priority first, then the oldest. Changing the priority of an animation or tiled job changes all its jobs. Admins may use any level; users only Low and Normal.
- **Retry on another machine.** A failed Blender job goes back to the queue and is retried up to two times, never on a machine that already failed it; it goes to the back of its priority level. When no other machine can take it, or after the second retry, it ends in `ERROR` with the reasons. For Unreal, only failures that were the machine's fault are retried this way. Requeuing a failed job by hand clears its failure history.
- **Project pause.** Pausing a project keeps its queued jobs, including new and retried ones, from being handed out until it is resumed; jobs already rendering finish. A job paused on its own stays paused when the project resumes.
- **Queue pause.** An admin can pause the whole queue: turn off **Take new work** on the Settings page. No worker gets a new job until it is turned on again; jobs already rendering finish.
- **Cancel.** Canceling an animation or a tiled image ends what waits or renders and keeps what is finished; the frames of an animation so far can still be downloaded, and no video is made. "Try again" takes it up later and renders only what is missing. Canceling is refused once a render is finished, or when only the joining of its tiles is left.
- **Benchmarks.** Before a render device (each graphics card, and the CPU when the worker renders on it) takes Blender jobs, the worker times it on the bundled BMW27 scene with the manager's default Blender version. It runs again after a hardware or compute-setting change, and after an update that changes the test itself. On the Machines page, the details of a machine show each device's time and how it compares with the fastest online machine, and "Speed test" in its "..." menu runs it again; the worker's own page lists devices whose benchmark is waiting, with the reason.
- **The last frames of a job.** One slow device can hold up a whole job. So near the end of a Cycles animation or tiled job, a device more than twice as slow as the fastest available one of its kind (CPU or GPU) gets no more of its frames.
- **No waiting between jobs.** A worker asks for its next job at once after a claim or when a job ends.

### When a worker takes jobs

A worker can run on a computer that people also work at. It then renders only while nobody uses the computer.

- **When the computer counts as free.** Nobody has touched the keyboard or mouse for 15 minutes, and no other program keeps the graphics card or the processor busy (by default over 20% for an NVIDIA card, 50% for an AMD card and 70% for the processor). The load of an AMD card can be read on Linux only, where it needs no extra tool; in a computer that also has an NVIDIA card, only the NVIDIA card counts. On macOS no card is checked. While the worker itself renders, only the keyboard and mouse count, because its own load hides that of other programs. Until the computer is free, the Machines page shows the worker as "In use". Where the system does not tell when the last input was, which can happen on Linux, the worker takes jobs without waiting and does not notice somebody coming back.
- **When somebody comes back.** A Blender render stops when somebody uses the keyboard or mouse for about 90 seconds without a pause of 10 seconds or more. It stops at once when somebody unlocks the screen (Windows only), starts an art program such as Blender, Maya, Houdini, Nuke, Premiere, After Effects, DaVinci Resolve or Cinema 4D, or, on Linux with an NVIDIA card, starts any program that computes on the card. Programs that were open before the render do not count, and a program that starts by itself stops nothing while the keyboard and mouse have been idle for 15 minutes.
- **What happens to the render.** A Cycles frame that has 75% of its samples, and any Eevee or Workbench frame, gets up to 2 minutes to finish. Any other frame stops at once. The job of a stopped frame goes back to the queue and starts again from the beginning, here later or on another machine. This does not count as a failure.
- **Unreal renders are not stopped this way.** A running Unreal job goes on when somebody comes back.
- **Computers without a desktop.** Containers and machines with no desktop do not wait for anybody. On any other computer, `SETHLANS_IDLE_DETECTION_ENABLED=false`, or `"idle_detection": {"enabled": false}` in the worker's `config.json` (its place is given below), turns idle detection off; the worker then also renders while somebody works there. `"idle_threshold_seconds"` in the same place sets another time than 15 minutes.
- **Working hours.** To let a worker take jobs only at certain times, add this to its `config.json`:

  ```json
  {
    "scheduling": {
      "claim_window": {
        "enabled": true,
        "days": ["mon", "tue", "wed", "thu", "fri"],
        "start": "18:00",
        "end": "07:00"
      }
    }
  }
  ```

  The file is `%LOCALAPPDATA%\Sethlans\worker\config.json` on Windows, `~/Library/Application Support/Sethlans/worker/config.json` on macOS and `~/.local/share/sethlans/worker/config.json` on Linux. It already holds other settings: add only the `"scheduling"` part, inside the outer braces. The end may be earlier than the start: the hours then go over midnight and belong to the day they start on. The same start and end, such as `"00:00"` twice, mean the whole of each of the days.

  Outside these hours the worker takes no jobs and the Machines page shows "Outside its hours". When the hours end, a running Blender render stops as described above, but with idle detection turned off, as in the Docker images, it finishes. Without `days`, every day counts; `timezone` takes a name such as `Europe/Berlin` (default: the computer's own time; one that cannot be used counts as that too, and the worker's log says so). With `"overrides_idle_detection": true` the worker renders during these hours even while somebody uses the computer.
- **Changing it while the worker runs.** The easy way is "When to render" on the worker's own page. Changes to idle detection and working hours in `config.json` count within seconds, without a restart; only the list of art programs and the 90 seconds of activity count from the next render on. Changed environment variables, and an old `config.ini`, need one. Scripts can use the worker page's own address: with the page password as `Authorization: Bearer <password>`, `GET https://<worker>:8081/api/when/` shows the settings, where each comes from (`environment`, `config_file` or `default`) and the rule in one sentence, and `POST /api/control/when` saves one or more of them:

  ```json
  {"idle_detection": true, "idle_minutes": 10, "hours_enabled": true, "hours_days": ["mon", "tue"], "hours_from": "20:00", "hours_to": "07:00", "hours_override_idle": false}
  ```

  A setting that an environment variable sets cannot be changed there. When idle detection is turned on during a render, what somebody did before that does not stop the render, only what they do from then on; outside the working hours the render stops at once, because the hours stop a render only while idle detection is on. New hours that shut the worker out stop it as the end of the hours does.

### Managing workers

Admins manage workers on the **Machines** page. It has a card for each machine: its state, and for each graphics card what it renders, with the newest picture of that render and the estimated progress, or why it does nothing. Work on the processor has a row of its own. "Details" shows everything else: host name, address, processor, versions, Unreal, speed test and the list of the graphics cards. A line on the closed card says when something there needs a look, for example a missing card. Cards are shown with their model name, on Linux too, where it comes from the card's driver or the system's list of PCI devices. If a machine has two cards of the same name, the PCI address is added, for example "NVIDIA GeForce RTX 5080 (PCI 02:00.0)".

- **Accept.** A newly enrolled worker stands at the top of the page with an 8-character verify code and the address it came from. It renders nothing until accepted; "Refuse" removes it. The worker's own page shows the same code while it waits (from another computer, after its page password): compare the two before you accept. The code changes on every enrollment, and an accept with an old code is refused. The worker set up together with the manager on the same machine is accepted at once. At most 20 workers may wait at a time; one that has sent nothing for 7 days is removed.
- **Turn off and Turn on for Sethlans.** Everything but Accept and Refuse is in the "..." menu of a machine. One that is off for Sethlans (`disable/` in the API) keeps running and stays enrolled but takes no jobs; its running jobs stop and go back to the queue.
- **Remove.** Deletes the worker's record and token; its jobs go back to the queue. To bring it back, enroll it again; it then waits for approval like a new worker. "Revoke its key" and "Make it join again" make a worker enroll and be accepted again.
- **Names.** A worker's name defaults to its host name (with a number added when taken) and can be chosen at setup, with `SETHLANS_WORKER_NAME`, on the worker's own page or by an admin's Rename. Names are 1-63 letters, digits, spaces and `. _ ( ) -`, unique regardless of case. A worker that enrolls again is recognised by a machine id it keeps, not by its host name, so two machines with the same host name are two workers.
- **CPU and graphics cards.** A worker renders on the CPU, on graphics cards, or on both. A new worker uses only the CPU until someone picks GPU and ticks the cards: on the setup page, on the worker's own page, or by an admin on the Machines page (unless the worker is set to refuse changes from the manager). By default each ticked card renders its own job; Combine GPUs makes one Blender render use all of them. Cards that are ticked while the method is CPU take Unreal Engine work only.
- **AMD cards on Linux.** Blender needs two things before it offers an AMD card: AMD's HIP library, which comes with ROCm, and access to `/dev/kfd`, which the account the worker runs under usually gets through the groups `render` and `video`. When Blender does not offer such a card, the note beside it, on the Machines page and on the worker's own page, usually says which one is missing. A new group counts only after you sign in again and restart the worker.
- **Status.** Each worker shows Rendering, Working (only a memory test, sound or a list of shots), Ready, Paused, Outside its hours, In use, Offline with the time it was last heard of, or Off for Sethlans. A line on its card says when its Sethlans version differs from the manager's. A worker that has sent nothing for 90 seconds is marked Offline and its jobs go back to the queue. A job sent back this way more than three times ends in `ERROR`. A worker that finishes a render while the manager is away keeps the result and sends it again for up to ten minutes, or for an hour while the manager's disk is full. It also tries for up to ten minutes to give back a render it stopped because somebody uses the computer, so that does not count as a failed try.
- **Add a machine.** This button of the page shows the steps, the manager's address, the enrollment key and the certificate fingerprint; the key can be copied or replaced by a new one. After "Make a new key", enrolled workers keep working and new ones need the new key; you can also remove the workers still waiting for approval.
- **Alerts.** "Alerts" in the menu, or in the top bar on a narrow window (admins only), lists workers going offline and coming back, workers waiting for approval, workers that renamed themselves, people asking for an account, accounts with many wrong phone codes after the right password, a manager disk that is nearly full, and a replaced manager certificate. When somebody did not enter those wrong codes themselves, give them a new password. The disk alert comes below 10 GiB free and goes by itself above 15 GiB.
- **On the worker.** The worker's own page (`https://<worker>:8081/`) shows its state as the manager sees it (waiting, turned off for Sethlans, not enrolled). It looks like the web app (light or dark, also on a phone) and has four parts. **This machine** says in one sentence how things are, shows what each card renders and the last finished jobs, and has "Stop taking work" (a render that is running finishes); its "..." menu renames the worker, changes the page password and shuts the worker down (a running render is handed back to the farm). **Graphics cards** holds the card choice and the Unreal switch. **When to render** sets whether the worker waits until nobody uses the computer, and at which days and hours it renders. **Details** shows what the computer is and how often the worker asks for work. "Open the farm" in its menu leads to the manager. The page loads nothing from outside the computer it shows. On Linux it also says why Unreal is off and what to do about it. Every action needs the worker page password. A pause is saved and survives a restart.
- **Who sees the worker's page.** From another computer it first asks for the page password, once per browser tab. Without it a visitor sees only whether the worker is connected, paused or rendering: the page shows no machine name, no job or scene names, no Blender output, cards or addresses. The same goes for its addresses `/api/status`, `/api/cards/` and `/api/when/`; only the health check `/api/health/` is open to everybody. On the computer itself (`https://localhost:8081/`) the page is open and asks for the password only before a change. Opened there under the computer's network name or address it counts as another computer, and so does the computer that hosts a worker container. After 10 wrong passwords within a minute an address has to wait. With no page password set, nothing can be changed and other computers see only that short state. To set one, use Reset setup in the tray (under More), or stop Sethlans and run `sethlans --reset-setup` on a machine without a screen; for a container or a worker started by hand, use `SETHLANS_WORKER_UI_PASSWORD_FILE`.

### Home and Projects

- **Home** says in one sentence what renders and what waits. Below it are the projects that render now with their progress and the estimated time left, the last four that finished, and what needs a look: failed renders and, for admins, unread alerts. Admins also see their machines with the project each one works on.
- **Projects** shows each project as a card with its newest picture, what it renders, its state and its progress. You can search by name and filter by state; the project with the newest activity comes first. The "..." of a card pauses, resumes or deletes the project. An admin sees whose project it is.
- **The page of a project** shows one render large: the one that runs now, or the newest. Beside the newest picture are its progress, the estimated time left and the usual next steps, for example Pause, or the frames finished so far; "..." holds everything else, such as the priority, delete, or a new render with the same settings to change. When a part fails while the rest goes on, the reason is shown under the number of failed parts. A strip shows some of the finished pictures; a click or the arrow keys choose one, and a click on the large picture opens it in full size.
- Below it, "Show every frame" (or tile) lists each part with its state, its render time, why it failed and "Try again" (failure texts name a tile by its row and column, counted from 0: "Tile 1, 2"). Admins also see on which machine and graphics card each part rendered, or that it was the processor. Eevee and Workbench may use any card of the machine, so no card is named for them. "Videos" and "Settings" are there too. A sequence has "Shots, video and sound" instead, with the downloads of each shot and "New version" for one shot. For admins, "Show log" at a failed part, also while it is tried again, opens the end of what Blender wrote, or a summary of an Unreal render, to read, copy or download, with account names, passwords and the names of file servers left out.
- **Other renders** of the project follow. A click brings one to the top, and its address can be kept or sent. The "..." beside the project's name pauses the project, cancels all its open renders, shows the scene's details or deletes it. When the scene needs an answer, for example which `.blend` of a zip to render, the page asks for it by itself.
- **Larger pictures.** The page first shows the small preview of a finished picture, then a JPEG of at most 1,280 pixels, made when it is asked for (`large` in the pictures of a render in the API); EXR and HDR results have none, nor does a file that is built so unusually that reading it could take very long (the manager log then says why). The manager keeps up to 1 GB of them in `large-pictures` in its data folder, which you may delete at any time.
- On a phone, Home leaves the machines to their own page, and **New project** is in the menu.

### New project and new render

**New project** and **New render** are pages of their own, with two ways through the same form.

- **Guided** goes step by step: Scene, What to render, Quality, Video (for an animation) and Check and start. Steps you have passed can be chosen again, and the browser's Back goes one step back. The last step lists the settings, each with "Change", and names what was set in advanced mode.
- **Advanced mode** shows everything on one page: the scene, the name and what to render are open, the other groups show their values in one line until you choose "Change". It also holds the settings the steps leave out, such as the engine, the device, the priority, the output format and splitting each frame of an animation.
- The button at the top switches between them and keeps what you entered. **Always start here** stores the way that is shown; the Account page holds the same choice, "Start new projects in".
- Choose or drop the scene file first. A new project is named after it and is saved with the upload; if you leave after that, it stays, and the page offers to remove it. Leaving during the upload asks first. When the farm has the Blender the scene was made with, the project uses it; otherwise the page says which one renders it. A reload keeps what you entered.
- The scene shows in one line what it holds, with its warnings; the rest is under "Scene details". Size and samples are "As in the scene" until you pick another.
- A new render starts with a name the project does not have yet, such as "Lighthouse 2".
- Unreal projects cannot be made here yet.

**Render sequence**, on the page of an Unreal project, is such a page too, with everything on one page: the map, the level sequence and the Movie Render Queue preset, **Read shots** to choose single shots or a frame range, size and picture format, video and sound, a quicker draft, and the priority. "New version" of one shot opens it with that shot ticked.

### Users and roles

There are two roles. **Admins** see and manage everything. **Users** (accounts that are not admins) create and manage their own projects, scenes, jobs, tiled jobs, animations and videos, can pause and resume their own projects, and see nothing of anyone else's: another user's project answers as if it did not exist.

- **What users do not see.** Machine names, host names and graphics cards are left out of every answer to a user. The Machines, Users, Blender versions, Settings and System status pages are for admins (System status opens from the Settings page). A user's Home page shows how many machines are online and busy, about how many pictures are ahead of theirs in the queue, and whether the queue is paused.
- **Limits for users.** Priority Low or Normal only. Unreal work needs the Unreal permission an admin gives per user; without it a user cannot create Unreal projects, send sequences or download the Unreal plugin. A user may have one open Unreal shot discovery at a time. Every request, an admin's too, may create at most 100,000 jobs.
- **Scene limit.** An admin may set a limit, in GB, on the total size of the scenes a user has uploaded (no limit by default; admins are exempt). An upload over the limit is refused.
- **Managing accounts.** Admins have a **Users** page in the web app. Sign-ups that wait stand on top, each with Accept and Refuse. Below, it lists each account with its role, status, number of projects, scene size beside the scene limit, creation date, whether the phone code is on, and last sign-in. **Add a person** makes an account. The "..." menu of an account makes it an admin or a person, gives or takes the Unreal permission (admins always have it), resets the password, turns off the phone code (**Turn off phone code**, only when it is on), switches the account off or on, and deletes it (its projects move to the admin who deletes it). What takes something away asks first. You cannot take away your own admin role, or switch off or delete your own account, and the last admin cannot be removed in any of these ways.
- **Passwords.** An account created by an admin, or given a new password by one, must change it at the next sign-in. Everyone can change their own password on the Account page; their other sessions then end. After either change a phone code stays on, and every computer is asked for it again.
- **Phone code (optional).** You can add a second step to your own account. On the Account page, under **Phone code**, choose **Set up**, enter your password, scan the picture with any authenticator app (or type the key into it) and enter the 6-digit code it shows. From then on, signing in asks for your password and a code from the app. It works without internet, and nobody has to use it. Turning it on signs you out on your other computers. Blender and Unreal editors stay connected and never ask for a code. **New phone** moves it to another phone, and **Turn off** ends it; both need your password and a code.
- **Trusted computers.** Tick **Do not ask on this computer for 30 days** when you enter the code, and this browser asks only for your password until then. The Account page lists these computers, up to ten, each with **Forget**. A new password, a new phone or turning the phone code off forgets them all.
- **Paper codes.** Setting up the phone code gives you ten paper codes, shown only once. Print or save them. Each signs you in once in place of the phone: choose **Use a paper code instead** on the sign-in page. The Account page shows how many are left, and **New paper codes** replaces them all.
- **Lost phone.** Sign in with a paper code, then choose **New phone** on the Account page; a second paper code serves as the code there. Without paper codes, ask an admin to turn your phone code off on the Users page. You are then signed out everywhere and sign in with your password alone.
- **Lost phone of the only admin.** Without paper codes, use Reset setup in the tray menu (under More) on the manager's computer. Enter the same username with a new password and tick "Replace its password?"; this also turns the phone code off, and all data is kept. Or run this on the manager's computer, under the account that runs Sethlans; the password stays:

  ```bash
  bin/manager/run_manager --manage second_step_off <username>                     # installed
  python manager/run_manager.py --manage second_step_off <username>               # from source
  docker exec <manager container> python manage.py second_step_off <username>     # Docker
  ```

  On an installed Windows (`bin\manager\run_manager.exe`) the command shows nothing, not even an error, so Reset setup is the easier way there.
- **Phone code refused?** Each code works once; wait for the next one. The clocks of the phone and the manager's computer may differ by about half a minute at most, so let both set their time automatically. Paper codes do not depend on the clock.
- **Account settings.** Under Accounts on the Settings page: whether people can sign up, whether an admin accepts new accounts, and the scene space for each person. A switch there counts at once, a number once you save it. Each change is sent with the newest state of the other two, so two admins do not undo each other's changes.
- **Sign-up.** Off by default. When an admin turns it on, the sign-in page offers **Create an account** (username, password and an optional email). By default the new account then waits for approval, and admins get an alert on the bell. An unapproved account that signs in with the right password is told it is waiting for approval. With approval turned off, anyone who reaches the sign-in page can make an account and send scenes, which are checked, not sandboxed (see [Scene checks](#scene-checks)). Requests are rate limited per address and farm-wide, and pending accounts older than 30 days are removed.
- **Files.** Rendered output and other files under `/media/` are served only to a signed-in project owner and admins.

### Scene checks

A `.blend` file can name other files on the machine that renders it, so there are extra checks. The manager checks when a user who is not an admin creates a job. The worker checks every job unless an admin uploaded the scene and the project's owner is an active admin. So an admin's scene is checked in a user's project, and a user's scene is still checked when its user becomes an admin. When an account is deleted and its projects move to an admin, every scene in them is checked, whoever uploaded it. Scenes uploaded before the manager kept who uploaded them, and projects with no owner, are checked too. An admin who trusts a scene can upload it again in a project of their own. These checks are a filter, not a sandbox.

- **On the manager, when the job is created.** The job is refused if the scene has not been read, could not be checked completely, or names files outside its own folder. The message lists the paths and asks you to pack them into the `.blend` or put them in the zip.
- **On the worker, before Blender starts.** The `.blend` and its linked libraries are read without Blender. Missing, unreadable or packed libraries, and paths that are not relative or leave the scene's folder, refuse the job.
- **Inside Blender.** A check that runs as the scene loads looks at every file and folder path again, turns Open Shading Language off and keeps compositor File Output nodes inside the job's output folder. A refused scene ends Blender with exit code 88, and the job's error gives the reason.

Every Blender run, for every job, starts with `--factory-startup` and `--disable-autoexec`. Scripts in a scene never run on their own, so drivers that need Python scripts do not work, and add-ons or preferences installed on the worker's machine are not used.

### Editor plugins

The **Plugins** page of the web app is where editor add-ons are downloaded. The Blender add-on sends work to the farm from inside Blender. The Unreal plugin is not usable yet.

- **Blender add-on.** Download the zip and install it in Blender 4.2 or newer (Preferences > Get Extensions > Install from Disk). Its panel is under Output Properties > Sethlans.
- **Unreal plugin.** Not usable yet: it has no window or menu in the editor, and no build can be downloaded. For users with the Unreal permission, the page lists a row per engine version and operating system that says it is not built.
- **Pairing.** The **Connect Blender** and **Connect Unreal** pages (linked from the Plugins page) give a one-time code, valid for 10 minutes, with the manager's address and certificate fingerprint. Enter the code in the editor and connect only if the fingerprints match.
- **Connected computers.** The Account page lists your own paired computers; the Connect pages list those of their kind (an admin sees everyone's). **Revoke** ends a connection.
- **What a connection may do.** A Blender connection can list and create projects, upload scenes (`.blend` or `.zip`) and create jobs and animations. An Unreal connection can list and create Unreal projects and their assets, send sequence renders and read the Unreal share setting. Everything else is refused.

### Videos and frames

- **Videos.** Choose video settings when you create an animation, and the manager makes a video of its frames with FFmpeg when it is done. Presets: MP4 with H.264, MP4 with H.265, WebM with VP9 and MOV with ProRes, or Custom (quality as CRF 0-51). Frame rates include the exact 23.976, 29.97 and 59.94 (the API takes 1-120 frames per second, or those three exact rates). Frames saved as HDR or EXR do not make a video.
- **More than one video.** Each video is its own record. Make another video of a finished animation with other settings, retry a failed one, download or delete one. One video is built per animation at a time; a build is stopped only when FFmpeg has made no progress for 10 minutes, not after a fixed time. While a video is being built, its animation, scene and project cannot be deleted; a scene and its project also not while tiles are joined into an image. A video due while the manager still looks for FFmpeg after a start waits for the result, and one that meets a database error is tried again.
- **Frames.** The finished frames of an animation download as one zip, streamed as it is made, with no limit on the number of frames.
- **Where.** On the project page, "Download" saves the frames; "Videos" below the render plays, downloads and makes videos.
- **FFmpeg.** The Windows, macOS and Linux installers and the manager's Docker image bring FFmpeg along, so Sethlans needs no internet connection for it. The manager uses its own copy even when the computer has another FFmpeg. Only if that copy is missing or broken does it look further, as from source; installing Sethlans again (with Docker, a new container) restores the copy.
- **FFmpeg from source.** Nothing is brought along. The manager uses the FFmpeg on the `PATH` if it is version 8 or newer. Otherwise it downloads a pinned build when it starts, which needs internet, checks it by SHA-256 and keeps it in its data folder (a failed download is retried).
- **Another FFmpeg.** To use your own, for example a newer version, set `path` in the `[ffmpeg]` section of `sethlans.ini` to the full path of the program, and restart Sethlans. It must be version 8 or newer and include the encoders libx264, libx265, libvpx-vp9 and prores_ks. Then only that one is used, and videos are unavailable when it does not work. Admins see which FFmpeg is in use on the System status page, which opens from the Settings page.

---

## API Endpoints

All endpoints are under `/api/`. Interactive Swagger documentation is available at `/api/docs/`, OpenAPI schema at `/api/schema/`. Both are for signed-in admins, and the page works without internet: it loads nothing from outside the manager.

The API answers JSON. Every owned object is scoped: an admin sees everything, a user their own projects and everything in them, and another user's object answers 404.

| Endpoint | Description |
|---|---|
| `projects/` | CRUD + pause/unpause actions; `cancel_all_jobs/`; `renders/` lists the renders of a project, with their pictures and pieces below it |
| `assets/` | Scene upload (multipart): a `.blend`, or a `.zip` holding one, up to 10 GiB; the scene is read at upload. Actions: `choose-blend/` picks the `.blend` of a zip, `read-scene/` reads a failed scene again (both for the owner or an admin), `scene/` serves the scene file to a worker rendering a job on it |
| `jobs/` | Job distribution: poll, claim, update status, upload output; `cancel/`, `pause/`, `unpause/`, `requeue/`, `yield-requeue/`, `priority/`, `last-output/` (what the last try wrote, admins only) |
| `animations/` | Create animations (auto-spawns child Jobs per frame); `download/` streams the finished frames as a zip; `retry-assembly/` (POST, admins) runs failed frame assemblies again; `cancel/`, `pause/`, `unpause/`, `requeue/`, `priority/` |
| `animation-videos/` | The videos of an animation: list, make another, `retry/`, `download/`, delete |
| `tiled-jobs/` | Create tiled jobs (auto-spawns tile Jobs in NxN grid); `retry-assembly/` (POST, admins) runs a failed assembly again; `cancel/`, `pause/`, `unpause/`, `requeue/`, `priority/` |
| `sequence-submissions/`, `sequence-discoveries/` | Unreal Level Sequence renders and their shot discovery |
| `sethlans-share/` | The share that holds Unreal project archives |
| `heartbeat/` | Worker keep-alive + yield event reporting; for admins, the worker list and the `accept/`, `disable/`, `enable/`, `rename/`, `revoke_token/`, `force_reenroll/`, `card-choice/`, `rerun-benchmarks/` actions and delete (remove) |
| `enroll/` | HMAC-bootstrapped worker enrollment (anonymous) |
| `notifications/` | Admin alerts (the bell): list, unread count, acknowledge, clear |
| `health/` | Unauthenticated health check for Docker/load balancer probes |
| `supported-versions/` | Blender version registry |
| `queue-settings/` | Pause and resume the whole queue (admin) |
| `auth/` | Session auth: CSRF, login, logout, user info, the code after the password (`login/second-step/`), own password change (`password/`), own phone code (`second-step/` with `start/`, `confirm/`, `backup-codes/`, `off/` and `computers/<id>/`), sign-up (`signup/`), enrollment key rotation and notice |
| `users/` | Managing accounts (admin): list, create, change, delete, `approve/`, `reject/`, `reset-password/`, `second-step-off/` |
| `account-settings/` | Sign-up on or off, approval needed, per-user scene limit (admin) |
| `manager/summary/` | The manager's address, enrollment key and certificate fingerprint (admin) |
| `render-history/` | The render tries that ended, newest first: a user's of their own projects, an admin's of all. The last 7 days unless `since` asks for more; kept for 90 days. Filters `since`, `project`, `result`, `search` and, for admins, `machine`; pages with `limit` and `cursor` |
| `farm-summary/` | Machines online and busy, jobs ahead, queue paused (no machine names) |
| `ffmpeg-status/` | Whether video assembly is ready |
| `system/shutdown/` | Shut Sethlans down on the manager's computer (admin); refused in Docker |
| `stats/` | Dashboard statistics (admin) |
| `setup/` | Setup mode only: `auth/`, `form/`, `submit/`; 404 otherwise |
| `client-pairing/`, `client-pairing/redeem/` | Make a one-time pairing code (signed-in person); exchange it for a connection token (anonymous) |
| `client-tokens/` | Connected computers: list and revoke; `me/` for the connection itself |
| `blender-addon/` | Download the Blender add-on zip (signed-in person) |
| `unreal-plugin/` | List the Unreal plugin zips (signed-in person) and download one (needs the Unreal permission) |
| `manager-defaults/` | Default Blender version / render engine for enrolled workers |
| `blender-builds/<version>/<platform>/` | The manager's cached Blender build for enrolled workers; `archive/` serves the file |

---

## Getting Started

### Option A: Native Installer

No installers have been released yet while the project is in alpha; build one yourself (see [Building Native Installers](#building-native-installers)). Releases will appear on the [Releases](https://github.com/dryad-naiad-software/sethlans_reborn/releases) page. The installer bundles the launcher, manager, worker, tray helper and FFmpeg (for videos) into a single app.

- **Windows:** run `sethlans-<version>-windows-x64.exe`, then start Sethlans from the Start Menu.
- **Linux:** run `sudo ./sethlans-<version>-linux-x64.run`, then start Sethlans with `sethlans`. To install over an older version, quit Sethlans first: while it runs from the install folder, the installer says what runs and how to stop it, and changes nothing.
- **macOS:** open `sethlans-<version>-macos-arm64.dmg` and drag Sethlans to Applications. The app is not notarized, so macOS blocks the first start until you allow it.

On first run, Sethlans opens the setup page in your browser. Your browser warns about the certificate because Sethlans makes its own; accept it to go on. The page first asks for a setup token: choose Copy Setup Token in the tray menu, or copy it from the terminal if you started Sethlans there. Then it goes step by step: what this computer shall do (Manage and render, Only manage or Only render), which graphics cards may render, your account, and a last look before anything is saved. A computer that only renders is asked for its manager and the manager's enrollment key instead of an account. The last step also has a closed section "More settings" with the data folder, the computer's name in Sethlans, the network address and port and the database. Most people can leave it as it is; what you change there is named beside your other choices. Going back a step loses nothing, and a reload keeps your entries except passwords and the enrollment key. To set up with no page, see [Unattended install](#unattended-install).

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
| `[server] host` | manager modes | The address the manager's HTTPS port listens on: `0.0.0.0` (every address), `127.0.0.1` (this machine only) or an address of this machine (that address and `127.0.0.1`). Required. |
| `[server] port` | manager modes | The manager's HTTPS port, 1024-65535, free on those addresses. Required. |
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
- **Longer graphics timeout.** Add `/GRAPHICS_TIMEOUT=1` to raise the [Windows graphics timeout](#longer-graphics-timeout-windows) to 60 seconds, with or without `/SETUP_FILE`. The exit codes stay the same.
- **Use a local path.** The elevated installer does not see your mapped drive letters, and on a share the permissions checked are the file server's. Copy an answers file from a share to a local folder only you can change first.
- **Program Files only.** Sethlans installs only under Program Files (`C:\Program Files\Sethlans` by default, or a folder under it with `/D=`, which must come last and be unquoted, even with spaces). The data folder is a separate setup choice and can be on any drive.
- **Sethlans is not started.** Start it from the Start Menu as yourself afterwards.
- **Another account (two steps).** Install as an administrator without `/SETUP_FILE`. Then, signed in as the other account, run the launcher from `cmd`:

  ```
  start /wait "" "C:\Program Files\Sethlans\bin\launcher\run_launcher.exe" --setup-file C:\Users\<them>\answers.ini --setup-only --setup-result C:\Users\<them>\setup-result.json
  echo %ERRORLEVEL%
  ```

  `start /wait` is needed because the launcher has no console. Leave out `--setup-only` to start Sethlans right after setup.
- **Firewall.** The installer adds three inbound rules: "Sethlans Manager (Caddy)", "Sethlans Discovery (UDP 8082)" and "Sethlans Worker Page (Caddy)". They cover networks Windows classes as Private or Domain, not Public. It also adds one rule for each supported Unreal editor it finds; those cover Public networks too. An editor installed later gets its rule when you run the installer again.

  If the manager or worker cannot be reached and the network is trusted, set it to Private in Windows. Otherwise, if you must allow a Public network, change each of the three rules by hand from an elevated prompt and limit it to your local subnet, for example:

  ```
  netsh advfirewall firewall set rule name="Sethlans Manager (Caddy)" new profile=private,domain,public remoteip=localsubnet
  ```

  Public is off by default for them because Windows treats those networks as untrusted. Each install deletes and re-adds the rules, so the change is lost on the next install.

##### Linux

```bash
sudo ./sethlans-<version>-linux-x64.run -- --setup-file=/abs/path/answers.ini --user=<name>
```

- **Script options go after `--`;** the `.run` takes its own options before it. `--user` defaults to the account that ran `sudo`; root is used only as `--user=root`.
- **The account must be able to read the file;** the installer checks that before it installs anything. Paths must be plain printable ASCII.
- **Setup runs as that account through `runuser -l`,** in its own login environment, so its `XDG_DATA_HOME` decides where the settings go. `SETHLANS_SETUP_*` variables do not get through; put every answer in the file or in `*_file` secrets.
- **An account with a no-login shell** (such as `/usr/sbin/nologin`) cannot be set up, or have its data removed, this way.
- **A failed setup fails the install** with the launcher's exit code. The program stays installed; the log is `~<name>/.local/share/sethlans/logs/unattended-setup.log`. Once set up, the account starts Sethlans with `sethlans`.
- **Install folder:** `/opt/sethlans`, or `--prefix=<path>` (an absolute path, after `--`). For safety, the folder and every folder above it must belong to root and must not be writable by group or others. A standard system passes. If the installer refuses `/opt`, choose a folder that meets this rule.
- **Firewall.** Open these to your LAN only, not to everyone:
  - Manager: 8080/tcp, or your `[server] port`.
  - Worker: 8081/tcp, the worker page.
  - Worker that looks for managers by their broadcast: also 8082/udp. That is when the setup page lists managers, or when it enrolls at start from `SETHLANS_WORKER_ENROLLMENT_KEY` while `SETHLANS_MANAGER_HOST` or `SETHLANS_MANAGER_PORT` is not set. A worker set up unattended with `manager_url` does not need it.

  With ufw: `sudo ufw allow from <LAN subnet> to any port 8080 proto tcp` (the same for `8081 proto tcp` and `8082 proto udp`). With firewalld, add the ports to a zone that holds only your LAN, not the default zone: `sudo firewall-cmd --permanent --zone=<LAN zone> --add-port=8080/tcp`, then `sudo firewall-cmd --reload`.

##### macOS

```bash
/Applications/Sethlans.app/Contents/MacOS/sethlans --setup-file /path/to/answers.ini
```

Add `--setup-only` to stop after setup, and `--setup-result <file>` for the result. The log is `~/Library/Application Support/Sethlans/logs/unattended-setup.log`.

#### Running unattended

- **Start at login.** An installed Sethlans starts when you log in, with no browser window: a `Run` value for your account on Windows, a LaunchAgent on macOS, an autostart file on Linux. It is on by default; turn it off with the checkbox on the setup page, the tray's "Start when I log in" item or `[launcher] start_at_login` in an answers file. It only applies to installed builds: not from source, not in a container, and not when `SETHLANS_SETTINGS_DIR` or `SETHLANS_SETTINGS_FILE` is set. There is no system service that starts before anyone logs in.
- **Restart after a stop.** When the manager, the worker or Caddy stops on its own, the launcher starts it again after 5, 10, 20, then 40 seconds. After the fifth such stop within 10 minutes it stops trying and the tray says so; the tray's Restart worker or Restart manager (which also restarts Caddy), under More, tries again. A start that does not come up within 3 minutes counts as such a stop, and a stop keeps counting after the 10 minutes until the program has come up again. So five stops in a row without coming up in between also pause the restarts, however long they take. A stop you asked for is not restarted, nor is one that a restart cannot fix (for example a worker whose enrollment or page password failed); a manager with no admin account goes back to setup. **Shut down** on the Settings page of the web app is the same as Quit Sethlans in the tray of the manager's computer: everything of Sethlans there stops, a render of its own worker is handed back, and nothing starts again until somebody starts Sethlans on that computer (or logs in there, with start at login on). A manager started by hand stops alone. The other machines keep running and wait. In Docker the page has no such button, because the container would start again; run `docker compose stop` instead.

#### Longer graphics timeout (Windows)

**What it is.** When a graphics card does not answer for 2 seconds, Windows takes it for stuck and resets it. A program that was using the card then loses it. A single heavy Unreal frame, for example with Lumen or hardware ray tracing, can keep a card busy for longer than that. The render then fails with a message such as "GPU crashed or D3D device removed", although nothing was wrong. Sethlans can raise the limit to 60 seconds.

**When it helps.** When heavy Unreal renders fail like that. It can happen on AMD cards, but not every AMD card needs the longer limit, and other cards can run into the limit too. Epic describes [long frames running into this limit](https://dev.epicgames.com/documentation/en-us/unreal-engine/dealing-with-a-gpu-crash-when-using-unreal-engine) as a known problem and suggests the same 60 seconds. It does not cure crashes with another cause.

**Before you change it:**

- It is a setting of the whole computer, for every program and every graphics card in it.
- It works only after Windows is restarted.
- A card that really hangs can then freeze the screen for up to a minute, instead of 2 seconds, before Windows resets it.
- Microsoft made these values for people who write graphics drivers and advises everyone else not to change them, so leave them alone if your renders work.

**With the installer.** On a computer with an AMD graphics card, the page where you choose components has a box "Graphics timeout 60 s", which is not ticked. AMD graphics built into the processor count too, and so can a card you have removed. If the box is missing, install the card's driver and run the installer again, or use the switch below. At the end the installer asks whether to restart now or later.

In a silent install, `/GRAPHICS_TIMEOUT=1` does the same, on any computer. The installer never restarts Windows in a silent install, so restart it yourself:

```
sethlans-<version>-windows-x64.exe /S /GRAPHICS_TIMEOUT=1
```

The installer never lowers a value: one that is already 60 or more stays as it is. Installing a newer version keeps the setting, whether or not you tick the box again; leaving it unticked does not undo it.

**By hand.** Open Registry Editor (`regedit`) as an administrator, go to `HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\GraphicsDrivers`, and note what `TdrDelay` and `TdrDdiDelay` are now; usually neither exists. Create each as a "DWORD (32-bit) Value" and set it to `60`, with Decimal selected. Then restart Windows. Or, in a command prompt opened as an administrator:

```
reg add "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v TdrDelay /t REG_DWORD /d 60 /f
reg add "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v TdrDdiDelay /t REG_DWORD /d 60 /f
```

**To undo it.** Uninstalling Sethlans puts back what was there before the installer changed it, unless someone has changed the value since. To undo it without uninstalling, or if you set it by hand, set both values back to what they were, or delete them if they did not exist, and restart Windows. Without them Windows uses its own limits, 2 seconds for `TdrDelay` and 5 for `TdrDdiDelay`:

```
reg delete "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v TdrDelay /f
reg delete "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v TdrDdiDelay /f
```

#### Uninstall

Sethlans's settings and data stay unless you choose to remove them. Removing them is a separate choice, and only for **one account**: the account it runs as.

**Move your own files out first.** The folders `manager/` and `worker/`, and the other folders named under "What goes" below, are removed with everything inside them, files you put there yourself too. Only your files beside these folders stay.

- **Windows:** the uninstaller asks "What should happen to your projects and renders?" and goes on only when you have chosen "Keep my settings, projects and renders" or "Remove them for good (account `<account>`)". Silent, where the data is kept unless you ask: `"C:\Program Files\Sethlans\uninstall.exe" /S /REMOVE_DATA=1`. The uninstaller also removes the start-at-login `Run` value of the account and of every other loaded user, when it points into the install folder; an upgrade keeps it. Run like that, the uninstaller returns at once, so a script cannot wait for it or read its exit code. To wait, first copy `uninstall.exe` to a folder only you can write, such as your own `%TEMP%` (the copy runs elevated). Then run the copy with `/S /REMOVE_DATA=1 _?=C:\Program Files\Sethlans`; `_?=` must come last, without quotes. If the installer raised the [graphics timeout](#longer-graphics-timeout-windows), the uninstaller puts the old values back; restart Windows afterwards.
- **Linux:** `sudo /opt/sethlans/uninstall.sh`. In a terminal it shows where the projects, renders, settings and database of the account are and goes on only when you have typed `keep` or `remove`; until then nothing is stopped or removed. `--remove-data` or `--keep-data` answers beforehand. Without a terminal, for example in a script, nothing is asked and the data is kept unless you give `--remove-data`. All this is for the account that ran `sudo`, or the one in `--user=<name>`; its start-at-login entry always goes. In a terminal the program stays installed when the data removal was refused or could not start, for example because Sethlans still runs. To remove kept data later by hand, as that account: first look up `data_dir` in `~/.local/share/sethlans/sethlans.ini`; if it names another folder, delete `manager/`, `worker/` and `.sethlans-data` there, then delete `~/.local/share/sethlans`.
- **macOS:** there is no uninstaller. Moving the app to the Trash keeps all your projects, renders, settings and the start-at-login entry. To remove them too, quit Sethlans from the menu bar, run `/Applications/Sethlans.app/Contents/MacOS/sethlans --remove-data` to remove your data, then delete `/Applications/Sethlans.app`. By hand instead, first look up `data_dir` in `~/Library/Application Support/Sethlans/sethlans.ini`; if it names another folder, delete `manager/`, `worker/` and `.sethlans-data` there. Then delete `~/Library/Application Support/Sethlans` and `~/Library/LaunchAgents/com.dryadandnaiad.sethlans.plist` (the start-at-login entry).
- **Any account, any OS:** the launcher's own command, run as that account with Sethlans stopped: `sethlans --remove-data` (Windows: `start /wait "" "C:\Program Files\Sethlans\bin\launcher\run_launcher.exe" --remove-data --remove-data-result <new file>`). Use it to remove another account's data before uninstalling. It is refused while Sethlans runs and as the Windows SYSTEM account.

What goes, each folder with everything in it:

- the account's start-at-login entry (the Windows `Run` value, the macOS LaunchAgent or the Linux autostart file);
- in the data folder: `manager/`, `worker/` and the `.sethlans-data` marker;
- in the settings folder: `sethlans.ini`, the locks, `setup/`, `logs/`, `manager/`, `worker/`, the tray's marker files and an earlier setup's leftovers.

What stays, because it lies outside these folders: an SQLite database file at a path of its own, a PostgreSQL or MySQL database, and an Unreal project cache in a folder you chose with `cache_dir` (up to 200 GB unless you changed the limit). Delete these yourself. The project archives on your share stay too.

The data folder and the settings folder themselves are then removed only if they are empty. Anything else in them stays, and the command lists what it removed and what it left, with the reason. A folder that is a link, is owned or changeable by another account, or shows no sign of being Sethlans's is not touched.

`--remove-data` exits 0 when done (files that are not Sethlans's may stay), 1 when something could not be removed or was refused, and 2 when the whole run was refused. It uses `SETHLANS_SETTINGS_DIR` when set; the uninstallers clear it, so they always use the account's own settings folder. A `sethlans.ini` that `SETHLANS_SETTINGS_FILE` puts outside the settings folder is not removed.

#### Backup and restore

Sethlans has no backup function of its own. With the built-in SQLite database, a backup is a copy of its folders, made while Sethlans is stopped. Copying a stopped manager and putting it back, also at another place, was tried from source on Windows; an installed Sethlans and the other systems were not tried yet.

| | Where | What is in it |
|---|---|---|
| Settings folder | `%LOCALAPPDATA%\Sethlans` (Windows), `~/Library/Application Support/Sethlans` (macOS), `$XDG_DATA_HOME/sethlans` or `~/.local/share/sethlans` (Linux) | `sethlans.ini`, `manager/secret_key`, `manager/tls/` (the certificate that the workers trust), `worker/config.json` |
| Data folder | the settings folder, or `data_dir` under `[paths]` in `sethlans.ini` if you chose another one in setup | `manager/db.sqlite3` with `db.sqlite3-wal` and `db.sqlite3-shm`, `manager/media/` (pictures and videos), `manager/scenes/` |

**Backup:**

1. Quit Sethlans in the tray menu and wait until its icon is gone.
2. Copy the whole settings folder, and the data folder if it is another one. Always keep `db.sqlite3`, `db.sqlite3-wal` and `db.sqlite3-shm` together: the newest data can still be in the `-wal` file. Your own certificate files, if `[tls]` names any, lie outside both folders; copy them too.
3. Start Sethlans again.

The backup holds secrets in plain form: the certificate's private key, the workers' tokens, the enrollment key and the `secret_key` that protects everybody's phone codes. Store it as safely as the manager itself. Unreal project archives on your share are not part of it.

Sethlans limits the files it made itself (the database in the data folder, its own keys, and `sethlans.ini`, `setup` and `logs` in the settings folder) to the account that runs it, on Windows also to the system itself. Files you keep elsewhere keep their rights. Run a backup program as that account, or with system rights (`SYSTEM` on Windows, `root` elsewhere).

**Restore:**

1. Install the same or a newer version, and do not go through setup. Quit Sethlans if it runs.
2. Move any existing settings and data folder away; do not copy into them.
3. Before the first start, copy the folders back as the account that will run Sethlans, not as administrator or with `sudo`.
4. If the data folder is at another place now, change `data_dir` in `sethlans.ini`.
5. Start Sethlans, sign in and check that a finished picture opens and the machines come online. Workers look for the manager at the address they enrolled with, so give the computer its old name or address.

Never run the old and the restored manager at the same time.

Restore the database together with `media` and `scenes`. If you put an older database over newer files, the manager does not know those files. It keeps each of them until it is 30 days old, counts them in one warning in its log at the start, and removes them at a start after that. Keep your own copy of the newer files if any of them is older.

With an older database, phone codes are as they were at that time. The phone and the paper codes of that time count again, computers you have forgotten since may be trusted again, and a phone code turned on later is off. Check the Account page after such a restore: set the phone code up again or choose **New phone**, which also makes new paper codes and forgets all trusted computers. Keep `manager/secret_key` (with Docker, `SETHLANS_SECURITY_SECRET_KEY` in `.env`) with the database: without the same key the manager cannot check codes from a phone, and only paper codes work until the phone code is turned off or set up again.

After setup, Sethlans never makes a missing data folder anew: when the folder in `data_dir` is missing or holds no Sethlans data, it does not start, and the tray names the folder. Connect the drive, or correct `data_dir` in `sethlans.ini`. Sethlans looks for the folder every 30 seconds and goes on by itself once it is there, for example when a network drive connects late; Restart in the tray menu tries at once. When `sethlans.ini` cannot be read or belongs to another account, for example after a restore as administrator, Sethlans does not start either and says why; correct the file, then choose Restart.

With PostgreSQL or MySQL the folders do not hold the database: back it up with the database's own tools while Sethlans is stopped, and restore it before the manager's first start.

### Option B: Docker (server deployment)

See [Docker Deployment](#docker-deployment) below.

### Option C: From Source (development)

#### Prerequisites

- Python 3.14+
- Node.js 24+ (for the Angular frontend)
- Git

#### Setup

```bash
git clone https://github.com/dryad-naiad-software/sethlans_reborn.git
cd sethlans_reborn

python3.14 -m venv .venv   # Windows: py -3.14 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

pip install -r manager/requirements.txt -r worker/requirements.txt -r requirements-dev.txt

# Caddy, the HTTPS front end (a pinned version, into .venv-build/caddy)
python tools/dev_setup.py

# The web app, setup page included
cd manager/frontend
npm ci
npm run build
cd ../..
```

Both are needed: without Caddy the launcher serves no pages and a worker started directly stops; without the web app build there is no setup page and no dashboard.

#### Running via the launcher (includes tray + setup page)

```bash
python launcher/run_launcher.py
```

On first run, the launcher prints the setup page's address and a setup token in the terminal, and opens the page in your browser at `https://localhost:8080/setup/`. If that port is taken, setup uses the first free port of 8080-8087; it never picks 8088 or 8089, which are Sethlans' own loopback ports. After Reset setup, it first tries the port Sethlans used before. The page asks for the token; Copy Setup Token in the tray copies it too. Later runs start the chosen mode directly.

- `--no-browser` does not open a browser; `--print-url` prints the address instead.
- `--reset-setup` resets setup (all data is kept) and starts the setup page. It is refused while Sethlans runs; use Reset setup in the tray (under More) then.

#### Running the manager directly (no launcher, no setup page)

```bash
python manager/run_manager.py          # Production mode
python manager/run_manager.py --dev    # Dev mode (hot reload)
```

On its own, the manager serves plain HTTP on loopback at `http://127.0.0.1:8090/` (API under `/api/`, docs for admins at `/api/docs/`). HTTPS on port 8080 comes from Caddy, which the launcher starts in front of it. The manager needs an admin account: it makes one on its first start from the `SETHLANS_ADMIN_*` variables (see [Docker Deployment](#docker-deployment)), or from a finished setup.

Optional configuration via `sethlans.ini` (from source: `manager/sethlans.ini`; see `manager/sethlans.ini.example`, or set `SETHLANS_SETTINGS_FILE` or `SETHLANS_SETTINGS_DIR` to move it) or environment variables:

| Env Var | Description | Default |
|---|---|---|
| `SETHLANS_MANAGER_HOST` | The address Caddy serves the manager on over HTTPS (`[server] host`); see below | `0.0.0.0` |
| `SETHLANS_MANAGER_PORT` | Public HTTPS port, served by Caddy | `8080` |
| `SETHLANS_TLS_CERT_FILE` | Your own TLS certificate (`[tls] cert_file`); see [TLS certificate](#tls-certificate) | (auto-generated) |
| `SETHLANS_TLS_KEY_FILE` | Your own TLS private key (`[tls] key_file`) | (auto-generated) |
| `SETHLANS_SECURITY_SECRET_KEY` | Django secret key | (random, made at the first start and kept) |

`[server] host` is the address the public HTTPS port listens on. It must be an IP address, not a host name:

- `0.0.0.0` (the default): every address of the machine.
- `127.0.0.1`: only programs on the same machine reach the manager, and it is not announced to workers.
- An address of the machine: that address, plus `127.0.0.1` for the launcher and a worker on the same machine. An IPv4 address is announced to workers, an IPv6 address is not.

To announce another address, set `advertised_ip` in `[enrollment]`. If the machine no longer has the address (for example, DHCP gave it another one), the launcher waits up to 30 seconds for it, then the manager does not start; the tray and `launcher.log` name the setting. While setup is open the limit does not apply, so Reset setup can correct it: anyone who can reach the port can open the setup page, but needs the setup token. Setup also opens by itself when the settings file cannot be read or no admin account exists. `run_manager.py` run directly has no Caddy and listens on `127.0.0.1` only.

In Docker, leave the setting unset unless the container uses host networking: the addresses are the container's own. Set it in the manager's own `environment:` or in `/data/sethlans.ini`; the value in `.env` goes to the worker only.

#### TLS certificate

Caddy is the manager's front door: it serves HTTPS on the public port and passes requests to the manager's Waitress on loopback. It starts only once the manager is listening, and adds a secret header that changes at every start, so the manager believes a forwarded client address only from its own Caddy. The worker page has its own Caddy on port 8081 with the same rule.

By default the manager makes a self-signed certificate at first run. To use your own, set `cert_file` and `key_file` in the `[tls]` section of `sethlans.ini`, or `SETHLANS_TLS_CERT_FILE` and `SETHLANS_TLS_KEY_FILE` (which win over the file): absolute paths to a PEM certificate and its private key. Set both or neither: with only one set, the launcher stops with an error; the container and the manager alone warn and use the self-signed certificate. Caddy then serves your certificate, and workers pin its fingerprint when they enroll; a worker enrolled before a certificate change refuses the new certificate until it enrolls again. When a start finds another certificate than before, for example because the files were lost, admins get an alert: put the old files back from a backup and restart, or enroll the workers and connect the editors again. The worker set up together with the manager on the same computer gets the new fingerprint by itself when Sethlans restarts; after a restart of the manager alone, also choose Restart worker in the tray (under More). Sethlans never changes the permissions of your key file; on Linux and macOS it warns when other accounts can access it or its group can write it. In Docker, mount the files (the commented `./certs:/certs` line in `docker-compose.yml`) and set the two variables in `.env`.

#### Running the worker directly

```bash
python worker/run_worker.py
```

A worker that is not enrolled logs `not enrolled; run setup` and checks again every 60 s; it keeps running and its page stays up. Enroll it through the setup page (worker mode): the page finds managers by their broadcast or takes a manual URL, and the worker exchanges the enrollment key for an API token and pins the manager's TLS certificate. It then waits until an admin accepts it on the Machines page (see [Managing workers](#managing-workers)).

For unattended / Docker deployments, set environment variables instead. With `SETHLANS_WORKER_ENROLLMENT_KEY` set, the worker enrolls at start with the manager at `SETHLANS_MANAGER_HOST` and `SETHLANS_MANAGER_PORT` (set both; if either is missing, it uses the one manager it finds by its broadcast):

| Env Var | Description |
|---|---|
| `SETHLANS_MANAGER_HOST` | Manager hostname / IP |
| `SETHLANS_MANAGER_PORT` | Manager port |
| `SETHLANS_WORKER_ENROLLMENT_KEY` | Shared enrollment key |
| `SETHLANS_WORKER_NAME` | Name this worker asks for at its first enrollment only (1-63 letters, digits, spaces and `. _ ( ) -`); a later rename is never undone. A value that breaks the rule stops the worker |
| `SETHLANS_WORKER_UI_PASSWORD_FILE` | File holding the worker page password, on one line. There is no default password: with none set, the page's control actions are refused and other computers see only a short state |
| `SETHLANS_WORKER_UI_PORT` | The worker page's port (default `8081`); its HTTPS port follows it unless `SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT` is set. On a machine that runs both, a value that is not a port number stops only the worker, not the manager |

The Blender scene cache (see [Scene uploads](#scene-uploads)) has four settings, section `scenes` of the worker's config, each overridden by `SETHLANS_SCENES_<KEY>`. They are read at start, so a change needs a worker restart; a value out of range or not a whole number falls back to its default with a warning.

| Env Var | Description | Default |
|---|---|---|
| `SETHLANS_SCENES_CACHE_MAX_GB` | Most disk space the cached scenes may use, in GiB (5 to 100,000) | `50` |
| `SETHLANS_SCENES_MIN_FREE_GB` | Free disk space, in GiB, a scene download must leave (1 to 10,000) | `20` |
| `SETHLANS_SCENES_MAX_AGE_DAYS` | Days an unused scene stays cached; `0` turns this off (0 to 3,650) | `14` |
| `SETHLANS_SCENES_STALL_SECONDS` | Seconds with no data before a scene download from the manager fails (10 to 3,600) | `120` |

Worker settings are kept in `config.json`, in the `worker` folder of the settings folder (`%LOCALAPPDATA%\Sethlans\worker`, `~/Library/Application Support/Sethlans/worker` or `~/.local/share/sethlans/worker`; `/data` in a container). Environment variables named `SETHLANS_<SECTION>_<KEY>` override most of them. `worker/config.ini.example` describes most settings, idle detection included.

---

## Docker Deployment

Docker images are built from the `master` branch for containerized deployments (alpha builds).

```bash
cd deploy/docker
cp .env.example .env
mkdir -p ./secrets && chmod 700 ./secrets
# Edit .env — set SETHLANS_SECURITY_SECRET_KEY (required) and SETHLANS_ADMIN_USERNAME
# Put the first admin's password on one line in ./secrets/admin_password,
# and the worker page password on one line in ./secrets/worker_ui_password;
# then give both files, and the data folders, to uid 1000 (see below)
# To enroll the bundled worker, set SETHLANS_SECURITY_ENROLLMENT_KEY and
# SETHLANS_WORKER_ENROLLMENT_KEY to the same key (see below)

# Manager + CPU worker
docker compose up -d

# Manager + CPU worker with PostgreSQL (set SETHLANS_DB_PASSWORD in .env)
docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d

# Manager + NVIDIA GPU worker
docker compose -f docker-compose.yml -f docker-compose.gpu-nvidia.yml up -d

# Manager + ROCm GPU worker
docker compose -f docker-compose.yml -f docker-compose.gpu-rocm.yml up -d

# Manager only
docker compose up -d manager
```

If the images cannot be pulled (the registry may refuse unless you sign in), build them from the checkout before you start the containers. With Python 3.12 or newer (on Windows, `python` instead of `python3`), once `.env` is filled in, from the repository root:

```bash
python3 tools/fetch_caddy.py --target-dir .tmp/caddy --multi-arch linux-amd64,linux-arm64
cd deploy/docker && docker compose build
```

For a GPU worker, build with the same files you start it with, for example `docker compose -f docker-compose.yml -f docker-compose.gpu-nvidia.yml build`.

Images are published to GitHub Container Registry:
- `ghcr.io/dryad-naiad-software/sethlans-manager`
- `ghcr.io/dryad-naiad-software/sethlans-worker-cpu`
- `ghcr.io/dryad-naiad-software/sethlans-worker-nvidia`
- `ghcr.io/dryad-naiad-software/sethlans-worker-rocm`

The compose files use the tag `edge`, the newest build of the master branch. To update, run `docker compose pull` and then the `up -d` command again, both with the same `-f` files you started with. To stay on one build, set `SETHLANS_IMAGE_TAG` in `.env` to its tag, for example `sha-1a2b3c4` (`sha-` and the first seven characters of the commit on master).

All containers run as non-root (uid 1000). Manager and CPU worker images support `linux/amd64` and `linux/arm64`.

The compose file bind-mounts `deploy/docker/data/` and `deploy/docker/config/`. On a Linux host Docker creates missing host folders owned by root, which uid 1000 cannot write; the manager then exits with code 3 and says so. Give the folders to uid 1000 once, best before the first start, from `deploy/docker`:

```bash
mkdir -p ./data/manager ./data/worker ./config/manager ./config/worker && sudo chown -R 1000:1000 ./data ./config && sudo chmod 700 ./data/manager
```

Whichever host user has uid 1000 then has full access to the manager's state, including its database and TLS private key.

The manager keeps its state (database, media, the optional `sethlans.ini`, TLS certificate, logs) in its `/data` volume, so recreating the container (for example on an image upgrade) keeps it, including the certificate fingerprint workers have pinned.

With `docker-compose.postgres.yml` the database is not in `deploy/docker/data/` but in the Docker volume `pgdata`, so a copy of `data/` does not hold it. Back it up with `pg_dump`, for example `docker compose -f docker-compose.yml -f docker-compose.postgres.yml exec -T db pg_dump -U sethlans sethlans > sethlans.sql`; `docker compose down -v` with the same `-f` files deletes the volume, and the database with it.

For another port, add `SETHLANS_MANAGER_PORT=<port>` to the manager's `environment:` in `docker-compose.yml`, publish the same port under `ports:`, and set `SETHLANS_MANAGER_PORT=<port>` in `.env` for the bundled worker. The manager then serves and health-checks on that port inside the container.

The manager image contains FFmpeg for the videos, which makes it about 65 to 70 MB larger to download; a container without internet access can make videos too. A copy that an earlier image downloaded to `/data/bin/ffmpeg` is no longer used and is left alone; you can delete that folder.

The containers never enter setup mode. They are normally configured by their environment; the manager's `/data/sethlans.ini` is optional.

The manager needs an admin account. With none, it exits with code 12 and logs `there is no admin account`. On the first start it makes one from `SETHLANS_ADMIN_USERNAME` (optional `SETHLANS_ADMIN_EMAIL`) and the password in the file named by `SETHLANS_ADMIN_PASSWORD_FILE`. The compose file passes that file as the Docker secret `sethlans_admin_password`, from `deploy/docker/secrets/admin_password`. The password must pass the manager's password rules (at least 8 characters, not common, not all digits, not like the username); if it does not, the manager exits with code 11 and says why. The worker page password has the same rules, checked against the worker's host name; the worker stops with exit code 5 if it cannot use it. Both containers run as uid 1000 and must be able to read their file:

```bash
mkdir -p ./secrets && chmod 700 ./secrets
# write each password on one line into ./secrets/admin_password and ./secrets/worker_ui_password, then:
chmod 600 ./secrets/admin_password ./secrets/worker_ui_password && sudo chown -R 1000:1000 ./secrets
```

Once an admin exists, the admin values are ignored. You can then empty the admin password file, but it must still exist. Instead of the variables, you can create the admin after the manager has exited with code 12:

```bash
docker compose run --rm --entrypoint "" manager python manage.py createsuperuser
```

To enroll workers, set `SETHLANS_SECURITY_ENROLLMENT_KEY` on the manager and the same value as `SETHLANS_WORKER_ENROLLMENT_KEY` on the workers (both are in `.env.example`). The key is 16 Crockford base32 characters (`0-9` and `A-Z` without `I`, `L`, `O`, `U`; hyphens are ignored). While the manager variable is set, the manager takes its key from it at every start, so a new key made in the web app is replaced by it at the next start; change the key in `.env` instead. If the manager variable is unset, the manager makes a random key on first start. Generate a key and read the manager's current key with:

```bash
python -c "import secrets; print(''.join(secrets.choice('0123456789ABCDEFGHJKMNPQRSTVWXYZ') for _ in range(16)))"
docker exec <manager container> python manage.py show_enrollment_key
```

A worker that enrolls, the bundled one included, then waits until an admin accepts it on the Machines page (see [Managing workers](#managing-workers)). "Add a machine" on that page also shows the key.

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

Unreal Engine settings are not documented here yet.

| Setting | Options |
|---|---|
| Render Engine | Cycles, Eevee, Workbench |
| Device Preference | CPU, GPU, Any |
| Cycles Feature Set | The scene's own (default), Supported, Experimental |
| GPU Backends | OptiX, CUDA, HIP, Metal, oneAPI |
| Tiling Grids | None, 2x2, 3x3, 4x4, 5x5 |
| Blender Versions | Chosen by an admin on the Blender versions page (a new manager starts with 4.5 LTS) |
| Render Settings | JSON overrides for any `bpy` property path (samples, resolution, etc.) |
| Output Formats | PNG, JPEG, TIFF, BMP, OpenEXR, OpenEXR MultiLayer, HDR, Targa |
| Video Assembly | MP4 (H.264, H.265), WebM (VP9), MOV (ProRes), via FFmpeg |
| Priority | Low, Normal (default), High, Urgent; users Low or Normal only |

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

### Blender from the manager

The manager downloads each Blender build its workers need once and serves it to them over the LAN. It fetches the current release of every supported Blender series for every platform its accepted workers run on, keeps the builds in a `blender/` folder in its data folder, and checks each against the official SHA-256. A build for a platform no worker reports any more is kept for 24 hours; a version no longer supported is removed.

A worker asks the manager first and checks the build's SHA-256. While the manager is still fetching a build, the worker asks again after 5, 10, 20, 40, then 60 seconds, or after the wait the manager names (2-60 seconds) when it gives one, for up to 30 minutes. It downloads from the Blender sources itself when the manager does not have the build, cannot get it, does not answer, or after those 30 minutes.

A worker installs Blender only while it renders nothing. When a required version can be installed but jobs keep overlapping, for example on a computer with two graphics cards, the worker takes no new jobs until the running ones have ended, installs it, and goes on. It does this once per version: if the running jobs take longer than an hour or the install fails, it takes jobs again and tries the install only when no job runs.

---

## Development & Testing

Set up the checkout as in [From Source](#option-c-from-source-development). `tools/README.md` describes the development scripts.

### Running Tests

```bash
# Unit tests (fast, fully mocked)
pytest tests/unit

# Integration tests (API endpoints, signals, component interactions)
pytest tests/integration

# E2E tests (slow — downloads Blender, runs real renders)
pytest tests/e2e
```

The browser tests under `tests/integration/frontend/` need the built web app and Chromium (`python -m playwright install chromium`).

Frontend tests (Angular / Karma, in Chrome):

```bash
cd manager/frontend
npm install
npm test
```

Self-hosted CI (the self-hosted Linux GPU runner and the self-hosted Apple Silicon runner) does not run on push or pull request; start it with `bash tools/run_ci.sh` (or `tools/run_ci.ps1`). Add `--target linux-gpu` or `--target macos` (`-Target` in PowerShell) to run on one runner only; the default, `all`, runs both.

### Linting

```bash
flake8 . --max-line-length 127 --max-complexity 10 --exclude=.venv,.venv-build,node_modules,migrations,temp,.tmp,build,dist
```

### Building Native Installers

PyInstaller specs and per-platform packaging files live under `packaging/`. Build each installer on its own system, with Python 3.14, Node.js 24+ and Git. You also need NSIS 3.11+ on Windows, the Xcode Command Line Tools on macOS, or `makeself` on Linux; each script lists its requirements at the top. Once, from the repository root (on Windows, in Git Bash, with `.venv-build/Scripts/` instead of `.venv-build/bin/`):

```bash
python3.14 -m venv .venv-build   # Windows: py -3.14 -m venv .venv-build
.venv-build/bin/pip install -r manager/requirements.txt -r worker/requirements.txt -r requirements-build.txt
.venv-build/bin/python tools/dev_setup.py   # Caddy
(cd manager/frontend && npm ci)
```

Then run the script for your system. It also fetches the pinned FFmpeg, and stops when it cannot:

```bash
bash tools/build_windows_installer.sh   # packaging/windows/sethlans-<version>-windows-x64.exe
bash tools/build_macos_installer.sh     # dist/sethlans-<version>-macos-arm64.dmg
bash tools/build_linux_installer.sh     # dist/sethlans-<version>-linux-x64.run
```

---

## Project Structure

```
launcher/                                Bootstrap launcher (setup, start loop, tray, lifecycle)
  run_launcher.py                        Entry point for native installers (--reset-setup, --no-browser, --print-url)
  machine_loop.py                        The launcher's loop: setup, starting, running, failed, stopping
  setup_step.py                          The setup state: setup token, setup port, setup mode, setup banner
  reset_setup.py                         Reset setup (keeps all data)
  restart_policy.py                      When a stopped manager, worker or Caddy is started again
  login_start/                           Start at login (Windows Run value, macOS LaunchAgent, Linux autostart)
  setup_helpers.py                       Port constants and port finders
manager/                                 Django manager (server)
  sethlans_manager/                      Django settings package (settings, urls, wsgi)
    setup_mode/                          Setup mode (run_manager --setup): the setup page's API
    first_start/                         First-start step: first admin, local worker trust
  workers/                               Main Django app
    models/                              Project, Asset, Job, TiledJob, Animation, AnimationVideo, Worker, Account, etc.
    roles.py                             Who is an admin and who is a user
    ownership.py                         One scope rule for every owned object
    views/                               DRF views (one file per resource/domain)
    serializers/                         DRF serializers by domain
    services/                            Pure-function business logic (enrollment, retries, Blender cache, FFmpeg parts check)
    signals.py                           Post-save handlers (assembly, thumbnails, manifests)
    constants.py                         Enums: RenderEngine, RenderDevice, TilingConfiguration, etc.
    image_assembler.py                   Tile assembly logic (Pillow)
  frontend/                              Angular 21 SPA (Angular Material)
  run_manager.py                         Manager entry point (Waitress, fronted by Caddy)
  requirements.txt                       Manager runtime deps
worker/                                  Worker agent (client)
  sethlans_worker_agent/                 Python package
    agent.py                             Entry point & main loop
    job_processor.py                     Job polling, claiming, resource locking
    blender_executor.py                  Blender subprocess execution
    tool_manager.py                      Installed Blender versions (lookup, scan, removal)
    blender_install.py                   Blender installs: from the manager first, then online
    benchmark/                           Render device benchmarks (bundled BMW27 scene)
    scene_cache/                         Blender scene cache: download once per scene hash, a work copy per render
    unreal_executor/                     Unreal Engine rendering (Movie Render Queue)
    web_ui/                              The worker page (HTTPS 8081, behind the worker's Caddy)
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
blender_addon/                           The Blender add-on's source
unreal_plugin/                           The Unreal editor plugin's source and the list of its pinned builds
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

The licence texts of Python, the bundled packages, the web app's packages and Caddy, and in the Linux installer also of the system libraries it brings along, are in `THIRD-PARTY-LICENSES.txt`, made at build time: in the `licenses/` folder of each program in the installers (`bin/<program>/_internal/licenses/`, on macOS inside the app), and in `/app/licenses/` of the Docker images.

The worker's benchmark uses the BMW27 scene of Blender Benchmark 2.0 by Mike Pan and the Blender Foundation, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) and shipped unchanged; its notice is in `packaging/licenses/bmw27-CC-BY-4.0.txt`.

The page `/api/docs/` uses [Swagger UI](https://github.com/swagger-api/swagger-ui), Copyright 2020-2021 SmartBear Software Inc., licensed under the Apache License 2.0 and shipped unchanged with its licence text beside it (`swagger-ui-dist/LICENSE` in the manager's static files); its notice is in `packaging/licenses/swagger-ui-NOTICE.txt`.

The installers and the manager's Docker image also contain [FFmpeg](https://ffmpeg.org/), which makes the videos. It is a separate program, not a part of Sethlans, and is licensed under the GNU General Public License v3.0 or later. The licence text (`COPYING.GPLv3`) and a notice (`NOTICE.txt`) lie beside it, in `bin/manager/_internal/ffmpeg/` of the program folder (on macOS inside the app, under `Contents/Resources/`), and in `/app/ffmpeg/` of the Docker image. The notice names the exact version, how it was built, and the addresses of its source code and build scripts.

Copyright (c) 2025 Dryad and Naiad Software LLC
