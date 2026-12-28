# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The part of the fake engine (``_fake_ue``) that differs by system: which card switches a launch needs, what it
logs about the card, and the line of its clean exit (#778).

With the option ``vulkan`` it is the one of Unreal on Linux: it wants Linux's
card switches and logs Vulkan's device lines for ``devices`` (``[vendor,
device, driver]`` numbers) at the index it got, or at ``says``; ``silent``
logs none, and ``picture`` is a list of further lines. ``card_full``
(``{phase: lines}``) ends that phase with these raw lines after the card's own (#782).
Without ``vulkan``, ``-dx12`` and the D3D12 lines (options in ``_fake_ue``).
"""

CARD_PART = r'''
def d3d12_lines(phase):
    n = int(value('-graphicsadapter='))
    listed = list(OTHER_ADAPTERS)
    card = OPTS.get('adapters', {}).get(str(n), ('NVIDIA GeForce RTX 5090', '10de', '2b85', '00a1'))
    listed.insert(min(n, len(listed)), tuple(card))
    # The words are split so this .uproject passes the worker's project text guard (adapter_marker).
    found, chosen = 'LogD3D12RHI: Found D3D12' + ' adapter ', 'LogD3D12RHI: Chosen D3D12' + ' Adapter Id = '
    for i, (name, vendor, device, rev) in enumerate(listed):
        say(found + '%d: %s (VendorId: %s, DeviceId: %s, SubSysId: 0, Revision: %s' % (i, name, vendor, device, rev))
    if OPTS.get('chosen_phase', phase) != phase:
        say(chosen + str(n))
        return
    say(chosen + str(OPTS.get('chosen_adapter', n)))
    time.sleep(float(OPTS.get('after_chosen_sleep', 0)))


def vulkan_lines(options):
    n = int(value('-graphicsadapter='))
    vendor, device, driver = options['devices'][n]
    tag = 'LogVulkan' + 'RHI: '  # split, as above
    if not options.get('silent'):
        say(tag + 'Using device ' + 'at index %d of %d as specfified by command line...' % (
            options.get('says', n), len(options['devices'])))
        say(tag + 'Display: - API=1.4.354 (0x404162) Driver=0x%x VendorId=0x%x' % (driver, vendor))
        say(tag + 'Display: - DeviceID=0x%x Type=VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU' % device)
    for line in options.get('picture', ()):
        say(line)
    time.sleep(float(OPTS.get('after_chosen_sleep', 0)))


def card_lines(phase):
    vulkan_lines(OPTS['vulkan']) if 'vulkan' in OPTS else d3d12_lines(phase)
    if phase in OPTS.get('card_full', {}):
        log.write('\n'.join(OPTS['card_full'][phase]) + '\n')
        log.close()
        sys.exit(1)


CLEAN_EXIT = ('LogCore: FUnixPlatformMisc::RequestExit(bForce=false, ReturnCode=0, CallSite=<NoCallSiteInfo>)'
              if 'vulkan' in OPTS else 'LogCore: FPlatformMisc::RequestExitWithStatus(0, 0, <NoCallSiteInfo>)')
CARD_SWITCHES = ['-vulkan', '-sm6', '-UseGlobalVulkanLoader'] if 'vulkan' in OPTS else ['-dx12']
'''
