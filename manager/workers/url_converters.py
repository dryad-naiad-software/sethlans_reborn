# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Path converters for the Blender build routes (BS-MGR-12).

Django embeds a converter's ``regex`` in the route's pattern, which is
anchored at both ends, so anything but a full ``X.Y.Z`` version (one to
three digits each) or one of the six platform ids is a 404 before any view
runs.
"""

import re

from shared.blender_sources import PLATFORM_EXTENSIONS
from shared.unreal.builds import SUPPORTED_SERIES


class BlenderVersionConverter:
    regex = r'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}'

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


class BlenderPlatformConverter:
    regex = '|'.join(re.escape(platform) for platform in sorted(PLATFORM_EXTENSIONS))

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


class UnrealSeriesConverter:
    """An Unreal engine series such as ``5.8``; only the supported ones match (UP-MGR-8)."""
    regex = '|'.join(re.escape(f"{major}.{minor}") for major, minor in sorted(SUPPORTED_SERIES))

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


class UnrealOsConverter:
    """The operating system of an Unreal plugin download (UP-MGR-8)."""
    regex = 'windows|linux|macos'

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value
