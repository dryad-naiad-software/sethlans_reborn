# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the worker's own page says about Unreal on a Linux worker (UL-ENG-2, UL-ENG-4, UL-SH-4)."""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import config_unreal, unreal_bridge, unreal_share
from sethlans_worker_agent.cards import unreal_cards, vulkan_map, vulkan_state
from sethlans_worker_agent.unreal_executor import (
    cache_dir, capabilities, detection, page_notes, posix_facts, refused_projects, runtime, system_gate, zen_start,
    zen_table)
from tests._unreal_system import LINUX, MACOS, WINDOWS, pin_system
from tests._unreal_worker_state import enable_unreal, reachable, unreal_runtime_reset  # noqa: F401

from ._linux_cards import open_every_make
from ._posix_fakes import ENGINE, ROOT, ROOT_DISK, STRANGER, WORKER, FakeFacts, engine_computer, mount_line

pytestmark = pytest.mark.usefixtures('unreal_runtime_reset')

SHARE = '\\\\nas.lan\\sethlans'
BINARIES = f'{ENGINE}/Engine/Binaries/Linux'
CARD = 'pci:0000:23:00.0'
TICKED = SimpleNamespace(key=CARD, name='AMD Radeon RX 7900 XT', vendor_id=0x1002)


@pytest.fixture()
def linux(monkeypatch):
    """A Linux worker with Unreal on, no fault and a share that was found; ``linux(...)`` starts it with one."""
    monkeypatch.setattr(unreal_cards, 'current_usable', lambda cached_only: ((), ''))
    monkeypatch.setattr(config_unreal, 'VRAM_MB', 0)

    def start(platform=LINUX, facts=None, **kwargs):
        calls = enable_unreal(monkeypatch, **{'share': SHARE, 'share_state': reachable(SHARE), **kwargs})
        pin_system(monkeypatch, platform)
        monkeypatch.setattr(posix_facts, 'current', facts or FakeFacts(uid=WORKER))
        capabilities.snapshot()   # as each heartbeat
        return calls
    return start


def _texts(level='warn'):
    return [note['text'] for note in unreal_bridge.page_notes() if note['level'] == level]


def _card_map(driver_id=3, version=26 << 22):
    device = vulkan_map.VulkanDevice(0, CARD, 0x1002, 0x744C, 2, 'Card', driver_id, version, '')
    vulkan_state.note(vulkan_map.VulkanMap((device,)), 0.0)


def test_a_worker_without_a_fault_only_says_that_the_share_was_found(linux):
    """UL-SH-4: found is said too, so that nobody has to guess."""
    linux()
    assert unreal_bridge.page_notes() == [{'level': 'ok', 'text': page_notes.SHARE_FOUND}]


@pytest.mark.parametrize('platform', [WINDOWS, MACOS])
def test_other_systems_get_no_notes(linux, platform):
    """UL-WIN-1: their page stays as it was, also with a fault."""
    linux(platform, card_reason=unreal_cards.NO_TICK_REASON)
    assert unreal_bridge.page_notes() == []


def test_no_notes_while_unreal_is_switched_off(linux, monkeypatch):
    """UL-ENG-2: somebody who switched it off needs no reason."""
    linux(card_reason=unreal_cards.NO_TICK_REASON)
    monkeypatch.setattr(config_unreal, 'ENABLED', False)
    assert unreal_bridge.page_notes() == []


def test_the_page_starts_no_check(linux, monkeypatch):
    """The page is readable without the password: asking for it again and again costs nothing."""
    calls = dict(linux(installs=()))
    monkeypatch.setattr(runtime, 'installs', lambda: pytest.fail('looked for engines'))
    monkeypatch.setattr(unreal_cards, 'disabled_reason', lambda: pytest.fail('looked for cards'))
    assert len(_texts()) == 1 and calls['detect'] == 1


def test_a_worker_that_runs_as_root(linux):
    """UL-ENG-4: the reason first, then what to do."""
    linux(facts=FakeFacts(uid=ROOT), share_state=unreal_share.NOT_CONFIGURED)
    text, = _texts()
    assert text.startswith('Unreal is off: Sethlans runs as root') and text.endswith('under an ordinary user account.')


def test_no_engine_folder_is_set(linux):
    """UL-ENG-2: the setting and where it is described are named."""
    linux(installs=())
    text, = _texts()
    assert 'does not know where Unreal Engine is' in text and 'engine_paths' in text and 'README' in text


@pytest.mark.parametrize('spoil, cause', [
    (lambda f: f.file(f'{BINARIES}/zenserver', mode=0o644), 'not allowed to run, which often happens when'),
    (lambda f: f.file(f'{BINARIES}/zenserver', mode=0o4755), 'special rights'),
    (lambda f: f.capabilities.add(f'{BINARIES}/zenserver'), 'special rights'),
    (lambda f: f.not_runnable.add(f'{BINARIES}/zenserver'), "the worker's account is not allowed"),
    (lambda f: f.nodes.pop(f'{BINARIES}/UnrealEditor-Cmd'), 'no complete Unreal Engine'),
    (lambda f: f.nodes.pop(f'{BINARIES}/zenserver'), 'no complete Unreal Engine'),
    (lambda f: f.folder('/opt', 0o777), 'other accounts on this computer may change it'),
    (lambda f: f.folder(BINARIES, 0o775, WORKER, 100), 'other accounts on this computer may change it'),
    (lambda f: f.folder(ENGINE, 0o755, STRANGER), 'belongs to another account'),
    (lambda f: setattr(f, 'mounts', ROOT_DISK + mount_line(9, 22, ENGINE, 'nfs4')), 'not on a disk of this computer'),
    (lambda f: f.file(f'{ENGINE}/Engine/Build/Build.version', '{"MajorVersion": 5, "MinorVersion": 7, '
                      '"PatchVersion": 1, "Changelist": 9}'), 'does not work with this version'),
], ids=['copied', 'set-id', 'capability', 'account', 'editor', 'zen', 'others', 'group', 'owner', 'network', 'version'])
def test_an_engine_folder_that_cannot_be_used(linux, monkeypatch, spoil, cause):
    """UL-ENG-2, UL-ENG-3: the cause, from the sentence the real check gives; the folder is named in the log only."""
    facts = engine_computer()
    spoil(facts)
    monkeypatch.setattr(posix_facts, 'current', facts)
    pin_system(monkeypatch, LINUX)
    linux(facts=facts, installs=detection.detect_engines(engine_paths=ENGINE))
    text, = _texts()
    assert text.startswith('Unreal is off: the Unreal Engine folder') and cause in text and '/opt' not in text


@pytest.mark.parametrize('path, spoil, cause', [
    ('/srv/ue', lambda f: f.folder('/srv', 0o777), 'cannot be used: other accounts on this computer may change it'),
    ('/srv/ue', lambda f: f.link('/srv', '/mnt'), 'cannot be used. The worker log'),
    ('/srv/my ue', lambda f: None, 'cannot be used: its path must begin with /'),
], ids=['rights', 'link', 'text'])
def test_a_work_folder_that_cannot_be_used(linux, monkeypatch, path, spoil, cause):
    """UL-ENG-3, UL-CMD-1: the folder for the farm's own Unreal files."""
    facts = FakeFacts()
    spoil(facts)
    monkeypatch.setattr(posix_facts, 'current', facts)
    pin_system(monkeypatch, LINUX)
    with pytest.raises(cache_dir.CacheDirError) as refused:
        cache_dir.resolve_cache_dir(path, env={})
    linux(facts=facts, cache_reason=str(refused.value))
    text, = _texts()
    assert "for Unreal's work files" in text and cause in text and '/srv' not in text


@pytest.mark.parametrize('why, text', [
    (vulkan_map.NO_LIBRARY, 'Unreal is off: Vulkan, a part of the system that Unreal needs, is not installed. Install'),
    (vulkan_map.OLD_LIBRARY, 'Unreal is off: Vulkan, a part of the system that Unreal needs, is too old. Install'),
    (vulkan_map.NO_DRIVER, 'Unreal is off: Unreal finds no graphics card it can use. Install or update the graphics'),
    (vulkan_state.STUCK, 'Unreal is off: a graphics driver does not answer.'),
    (vulkan_state.UNPROVEN, 'Unreal is off: it cannot use any of the ticked graphics cards. The notes at the cards'),
    (vulkan_state.NO_MAP, 'Unreal is not ready yet'),
], ids=['no-vulkan', 'old-vulkan', 'no-driver', 'stuck', 'unproven', 'first-minute'])
def test_no_ticked_card_can_be_used(linux, why, text):
    """UL-CARD-3: what holds for the whole computer is said here, what one card did stands at the card."""
    linux(card_reason=unreal_cards.VULKAN_REASON.format(why=why))
    assert [found.startswith(text) for found in _texts()] == [True]


def test_another_account_started_unreal_first(linux, monkeypatch):
    """UL-ZEN-2: without the name of the program, which means nothing to most people."""
    monkeypatch.setattr(zen_start, 'hold_reason', lambda: zen_table.FOREIGN)
    linux()
    text, = _texts()
    assert 'another account on this computer' in text and 'Restart the computer when nobody' in text and 'Zen' not in text


@pytest.mark.parametrize('reason', [
    zen_start.LOCK_HELD, zen_start.LOCK_UNREADABLE, zen_table.OLD_ENTRY, zen_table.UNREADABLE],
    ids=['held', 'lock', 'old-entry', 'list'])
def test_something_of_an_earlier_start_is_in_the_way(linux, monkeypatch, reason):
    """UL-ZEN-2: one text for all of them, for the help is the same and closing programs would not be enough."""
    monkeypatch.setattr(zen_start, 'hold_reason', lambda: reason)
    linux()
    text, = _texts()
    assert text.startswith('Unreal is off: something left over from an earlier start') and 'nobody is working' in text


def test_a_reason_without_a_text_of_its_own_is_never_passed_on(linux):
    """UL-SH-1: it could name a folder of this computer."""
    linux(card_reason='no luck with /home/someone/secret')
    assert _texts() == ['Unreal is off: something on this computer keeps it from starting. The worker log says what.']


def test_a_refused_setting_is_shown_once(linux, monkeypatch):
    """UL-CARD-6: it has its own line on the page."""
    monkeypatch.setattr(config_unreal, 'VRAM_MB', 24000)
    linux(share_state=unreal_share.NOT_CONFIGURED)
    assert unreal_bridge.setting_note() == system_gate.refused_setting() != '' and _texts() == []


def test_no_share_is_set(linux):
    """UL-SH-4."""
    linux(share='', share_state=unreal_share.NOT_CONFIGURED)
    assert _texts() == [page_notes.SHARE_NOT_SET] and _texts('ok') == []


def test_a_share_that_was_not_found(linux, monkeypatch):
    """UL-SH-4: the reason has its own line; the note says where the way to fix it is described."""
    linux(share_state=reachable(SHARE, ok=False))
    monkeypatch.setattr(unreal_share.share_folder, 'native_unc', lambda: False)
    assert unreal_bridge.share_note() and _texts() == [] == _texts('ok') and _texts('info') == [page_notes.SHARE_HELP]


def test_refused_projects_are_counted_by_cause_and_never_named(linux):
    """UL-PIC-4, UL-SH-7, UL-CARD-7."""
    linux()
    for reason, keys in ((refused_projects.SYSTEM, ('one:', 'two:')), (refused_projects.ARCHIVE, ('film.zip:abc',)),
                         (refused_projects.ADAPTER, ('three:',))):
        for key in keys:
            refused_projects.refuse(reason, key, 7)
    system, file, card = _texts()
    assert 'leaves 2 Unreal projects to other computers' in system
    assert 'files of 1 Unreal project are not' in file and 'film' not in file
    assert 'another graphics card than the ticked one for 1 Unreal project.' in card


@pytest.mark.parametrize('reason', sorted(refused_projects.REASONS))
def test_every_reason_to_refuse_a_project_has_a_text(linux, reason):
    """#783: a new reason without one would leave the page silent while the computer declines the work."""
    linux()
    refused_projects.refuse(reason, 'film.zip:abc', 7)
    text, = _texts()
    assert '1 Unreal project' in text and 'film' not in text


def test_projects_whose_starts_ended_on_a_card_fault_are_one_note(linux):
    """#783: faults and hangs mean the same to a person."""
    linux()
    refused_projects.refuse(refused_projects.CARD_FAULT, 'one:', 7)
    refused_projects.refuse(refused_projects.CARD_HANG, 'two:', 8)
    assert _texts() == ['The graphics card stopped answering while it rendered 2 Unreal projects. This computer leaves '
                        'that work to others until the worker restarts.']


def test_too_many_refused_projects_switch_unreal_off(linux):
    """UL-MGR-5: the report to the manager then says off, and so does the page."""
    linux()
    for number in range(page_notes.MAX_REFUSED_ASSETS + 1):
        refused_projects.refuse(refused_projects.ARCHIVE, f'film.zip:{number}', number + 1)
    assert _texts()[0] == page_notes.TOO_MANY


@pytest.mark.parametrize('driver_id, version, text', [
    (3, (25 << 22) + (2 << 12) + 8, 'AMD Radeon RX 7900 XT: its driver (Mesa 25.2.8) is too old for ray tracing'),
    (1, 1, "AMD Radeon RX 7900 XT: Unreal has no ray tracing with its driver (AMD's own)."),
    (3, 26 << 22, None), (4, 1, None),
], ids=['old-mesa', 'amd-own', 'new-mesa', 'nvidia'])
def test_a_driver_without_ray_tracing_is_a_note_and_unreal_stays_on(linux, monkeypatch, driver_id, version, text):
    """UL-PIC-3: only projects with ray tracing go elsewhere; two cards of one kind are said once."""
    linux()
    open_every_make(monkeypatch)
    monkeypatch.setattr(unreal_cards, 'current_usable', lambda cached_only: ((TICKED, TICKED), ''))
    _card_map(driver_id, version)
    found = _texts('info')
    assert _texts() == [] and [note.startswith(text or '-') for note in found] == ([True] if text else [])


def test_a_failing_note_never_breaks_the_page(linux, monkeypatch):
    """The page's status must come, with or without Unreal."""
    linux()
    monkeypatch.setattr(page_notes, 'notes', lambda: 1 / 0)
    assert unreal_bridge.page_notes() == []
