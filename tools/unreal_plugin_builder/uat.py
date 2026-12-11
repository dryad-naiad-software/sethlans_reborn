# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``RunUAT BuildPlugin`` (UP-BLD-3): its command line, its isolated environment and one logged run."""
from pathlib import Path

from sethlans_worker_agent import env_cleanup
from sethlans_worker_agent.unreal_executor import user_state

from tools.unreal_plugin_builder import linux_env, procs
from tools.unreal_plugin_builder.errors import BuildRefused

BUILD_TIMEOUT_SECONDS = 2400
DETERMINISTIC_VAR = "UnrealBuildTool_BuildConfiguration__bDeterministic"  # UP-BLD-5
CLANG_CHOICE_VARS = ("LINUX_MULTIARCH_ROOT", "LINUX_ROOT")
SCRIPTS = {"Win64": "RunUAT.bat", "Linux": "RunUAT.sh", "Mac": "RunUAT.sh"}


def runuat_path(engine_root, platform) -> Path:
    return Path(engine_root) / "Engine" / "Build" / "BatchFiles" / SCRIPTS[platform]


def uat_argv(engine_root, platform, uplugin, package_dir, uat_args) -> list:
    return [str(runuat_path(engine_root, platform)), "BuildPlugin", f"-Plugin={uplugin}", f"-Package={package_dir}",
            *uat_args]


def build_env(profile, uba_root, platform, base_env=None) -> dict:
    """The worker's Unreal environment (scrubbed, per-user folders redirected and checked) plus the build's own
    variables: deterministic UBT, the accelerator root in scratch, no .NET telemetry, no MSBuild node reuse."""
    env = {k: v for k, v in env_cleanup.clean_env_for_unreal(None, base_env=base_env).items()
           if not k.casefold().startswith("unrealbuildtool_")}  # UBT turns each one into a build setting
    if platform == "Win64":
        env.update(user_state.isolation_env(profile))
        user_state.check_isolated_env(env, profile)
    elif platform == "Linux":
        for name in CLANG_CHOICE_VARS:  # UBT uses them to choose a clang install
            env.pop(name, None)
        linux_env.prepare(profile)
        env.update(linux_env.isolation_env(profile))
        linux_env.check_env(env, profile)
    else:
        raise BuildRefused(f"no isolation for {platform} yet")
    env.update({DETERMINISTIC_VAR: "true", "UBA_ROOT": str(uba_root), "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
                "DOTNET_NOLOGO": "1", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1", "MSBUILDDISABLENODEREUSE": "1"})
    return env


def run_build(engine_root, platform, uplugin, package_dir, uat_args, env, work, log_path,
              timeout=BUILD_TIMEOUT_SECONDS) -> procs.RunResult:
    """One clean build; stdout and stderr go to ``log_path``, ``cwd`` is the work folder."""
    argv = uat_argv(engine_root, platform, uplugin, package_dir, uat_args)
    return procs.run_logged(argv, env, work, log_path, timeout, work)
