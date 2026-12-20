# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Text checks: the macOS Developer ID signing signs the bundle PyInstaller writes (#237, #367).

The signing step once signed ``dist/launcher/Sethlans.app``, a path PyInstaller never writes
(``BUNDLE(name='Sethlans.app')`` lands in ``dist/``), and ``build_dmg.sh`` re-signed ad hoc after it.
Nothing here runs ``codesign``: a signed build needs a Developer ID identity and a Mac.
"""

import re

import pytest

from tests.unit._dmg_installer_helpers import DMG_SCRIPT, LAUNCHER_SPEC, REPO_ROOT, read_required

WORKFLOW = REPO_ROOT / ".github" / "workflows" / "build-installers.yml"
SIGN_SCRIPT = REPO_ROOT / "packaging" / "macos" / "sign_bundle.sh"
TRAY_SPEC = REPO_ROOT / "packaging" / "pyinstaller" / "tray_helper.spec"


def _bundle_name(spec_text: str) -> str:
    match = re.search(r"BUNDLE\(\s*[^)]*?name='([^']+\.app)'", spec_text, re.DOTALL)
    assert match, "no BUNDLE(name='....app') in the spec"
    return match.group(1)


def test_signed_bundle_is_the_one_the_spec_writes_and_the_dmg_reads():
    """#237/#367: build_dmg.sh reads dist/<BUNDLE name> and signs that bundle's staged copy."""
    spec_name = _bundle_name(read_required(LAUNCHER_SPEC, "launcher.spec"))
    dmg = read_required(DMG_SCRIPT, "build_dmg.sh")
    assert re.search(rf'^APP_NAME="{re.escape(spec_name)}"$', dmg, re.MULTILINE)
    assert '"${DIST_DIR}/${APP_NAME}"' in dmg
    signed = re.search(r'sign_bundle\.sh"\s+("[^"]+")', dmg)
    assert signed and signed.group(1) == '"${STAGING_DIR}/${APP_NAME}"'


def test_workflow_signs_no_path_of_its_own():
    """#237/#367: the workflow runs no codesign and names no dist/launcher/*.app path; build_dmg.sh signs."""
    if not WORKFLOW.is_file():
        # The Docker test image excludes .github/ (.dockerignore); the host CI has the checkout.
        pytest.skip(f"workflow not present at {WORKFLOW}")
    text = read_required(WORKFLOW, "build-installers.yml")
    assert "dist/launcher/Sethlans.app" not in text
    assert not re.search(r"^\s*codesign\b", text, re.MULTILINE)
    assert "SIGNING_IDENTITY=${SIGNING_IDENTITY}\" >> \"${GITHUB_ENV}\"" in text


def test_developer_id_signing_skips_the_ad_hoc_resign_and_signs_inside_out():
    """#237: with an identity the ad-hoc signing is not run (it would replace the signature), the nested
    helper app is signed before the outer bundle, and --deep is not used to sign."""
    dmg = read_required(DMG_SCRIPT, "build_dmg.sh")
    branch = dmg.index('if [ -n "${SIGNING_IDENTITY:-}" ]; then')
    ad_hoc = dmg.index("codesign --force --sign - {} +", branch)
    assert dmg.index("sign_bundle.sh", branch) < ad_hoc
    assert dmg.index("\nelse\n", branch) < ad_hoc
    assert dmg.index("PLIST_TEMPLATE=") < branch
    sign = read_required(SIGN_SCRIPT, "sign_bundle.sh")
    code = [line for line in sign.splitlines() if not line.lstrip().startswith("#")]
    assert not [line for line in code if "--deep" in line]
    assert sign.index("*.app") < sign.index('sign "${BUNDLE}"')
    assert _bundle_name(read_required(TRAY_SPEC, "tray_helper.spec")) == "SethlansHelper.app"
