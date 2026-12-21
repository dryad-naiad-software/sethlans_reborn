# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one text rule for a file or folder path in a scene (UR-SC-3, UR-SC-4).

``lexical_parts(path, base)`` looks at the path **text** only and never
touches a file system, so checking a path cannot open an outside one (on
Windows a UNC path would make a network connection). A path is acceptable
only when it starts with Blender's relative mark ``//``, is not followed by
``/`` or ``\\``, holds no ``:`` or control character, has no part made only
of dots (other than ``.`` and ``..``) and, joined to ``base`` (the parts of
the folder of the file that holds the path, below the scene's root), does not
climb past the root. Everything else is refused: absolute paths, drive
letters, ``\\\\host`` network paths, ``\\\\?\\`` and ``\\\\.\\`` device paths,
paths with another scheme (``http://x``) and relative paths without ``//``.
A ``\\`` counts as ``/`` after the start check, as Blender reads it.

The rule is source text, ``SOURCE``, because the worker's guard embeds the
same text in the script that runs inside Blender, which cannot import this
package. Python code here uses the same text through ``lexical_parts``.
"""

SOURCE = r'''
def sg_lexical_parts(path, base=()):
    """The parts of ``path`` below the root, or ``ValueError`` with the reason."""
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise ValueError("it holds a control character")
    if not path.startswith('//'):
        raise ValueError("it is not relative to the scene (it must start with //)")
    rest = path[2:]
    if rest[:1] in ('/', '\\'):
        raise ValueError("it is an absolute or network path")
    if ':' in rest:
        raise ValueError("it holds a ':' (a drive or another scheme)")
    parts = list(base)
    for part in rest.replace('\\', '/').split('/'):
        if part in ('', '.'):
            continue
        if part == '..':
            if not parts:
                raise ValueError("it leaves the scene's folder")
            parts.pop()
        elif not part.strip('.'):
            raise ValueError("it holds a part made only of dots")
        else:
            parts.append(part)
    return tuple(parts)
'''

_namespace = {}
exec(SOURCE, _namespace)
lexical_parts = _namespace['sg_lexical_parts']
