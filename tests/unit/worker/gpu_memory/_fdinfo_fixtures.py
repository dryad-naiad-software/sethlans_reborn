# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Hand-made ``/proc/<pid>/fdinfo`` texts and a fake process folder for the per-process graphics memory tests.

The texts follow what the Linux kernel's ``amdgpu`` driver prints (``amdgpu_fdinfo.c`` and ``drm_file.c``):
``amdgpu`` as kernels from 6.13 on, ``amdgpu_twice`` as 6.5 and 6.6, ``amdgpu_older`` as the others from 5.19 to
6.12, ``amdgpu_oldest`` as 5.14 to 5.18.
Every address, id and size is made up. The folder is plain files, so it works on every OS.
"""
CARD_A, CARD_B = '0000:03:00.0', '0000:23:00.0'
KEY_A, KEY_B = 'pci:' + CARD_A, 'pci:' + CARD_B
HEAD = "pos:\t0\nflags:\t02100002\nmnt_id:\t26\nino:\t1034\n"
PLAIN_FILE = HEAD + "lock:\t1: POSIX  ADVISORY  WRITE 4100 00:19:1034 0 EOF\n"


def amdgpu(address=CARD_A, client=41, vram='1024 MiB', gtt='64 MiB', driver='amdgpu'):
    """One open device; ``None`` leaves the size's lines out."""
    lines = [f"drm-driver:\t{driver}", f"drm-client-id:\t{client}", f"drm-pdev:\t{address}", "pasid:\t32771"]
    for region, size in (('vram', vram), ('gtt', gtt)):
        if size is not None:
            lines += [f"drm-total-{region}:\t9999 MiB", f"drm-shared-{region}:\t0", f"drm-resident-{region}:\t{size}",
                      f"drm-memory-{region}:\t1 KiB"]  # told apart on purpose: the resident figure is the one used
    return HEAD + '\n'.join(lines) + "\ndrm-engine-gfx:\t123456 ns\n"


def amdgpu_older(address=CARD_A, client=41, vram_kib=1048576, gtt_kib=65536):
    return HEAD + (f"drm-driver:\tamdgpu\ndrm-client-id:\t{client}\ndrm-pdev:\t{address}\npasid:\t32771\n"
                   f"drm-memory-vram:\t{vram_kib} KiB\ndrm-memory-gtt: \t{gtt_kib} KiB\ndrm-memory-cpu: \t0 KiB\n")


def amdgpu_twice(address=CARD_A, client=41, vram_kib=1048576, gtt_kib=65536):
    """Both the common code and the driver name the device; the driver's client id is another number."""
    return HEAD + (f"drm-driver:\tamdgpu\ndrm-client-id:\t{client}\ndrm-pdev:\t{address}\npasid:\t32771\n"
                   f"drm-driver:\tamdgpu\ndrm-pdev:\t{address}\ndrm-client-id:\t{client + 5000}\n"
                   f"drm-memory-vram:\t{vram_kib} KiB\ndrm-memory-gtt: \t{gtt_kib} KiB\ndrm-memory-cpu: \t0 KiB\n"
                   f"amd-memory-visible-vram:\t{vram_kib} KiB\namd-evicted-vram:\t0 KiB\n")


def amdgpu_oldest(address=CARD_A):
    return HEAD + f"pdev:\t{address}\npasid:\t32771\nvram mem:\t1048576 kB\ngtt mem:\t65536 kB\ncpu mem:\t0 kB\n"


def make_proc(root, processes=None):
    """A process folder under ``root``: pid -> the texts of its open files."""
    (root / 'self').mkdir(parents=True)
    for pid, texts in (processes or {}).items():
        folder = root / str(pid) / 'fdinfo'
        folder.mkdir(parents=True)
        for number, text in enumerate(texts):
            (folder / str(number)).write_bytes(text.encode())
    return root
