# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether this Unreal process is an interactive editor (UP-PL-3).  Pure: the command line is read as UE 5.8.4
decides the launch mode, so the plugin starts nothing in a commandlet, a game or a server."""

NOT_EDITOR_TOKENS = ("-game", "-server")
NOT_EDITOR_PARAMS = ("unattended", "RenderOffscreen")


def _tokens(line):
    """The line split as ``FParse::Token`` does: on whitespace; a token starting with a double quote is that quoted
    text; quoted parts inside a token stay whole (their whitespace does not split)."""
    tokens, i, size = [], 0, len(line)
    while i < size:
        if line[i].isspace():
            i += 1
        elif line[i] == '"':
            end = line.find('"', i + 1)
            end = size if end < 0 else end
            tokens.append(line[i + 1:end])
            i = end + 1
        else:
            start, quoted = i, False
            while i < size and (quoted or not line[i].isspace()):
                quoted = quoted != (line[i] == '"')
                i += 1
            tokens.append(line[start:i])
    return tokens


def _has_param(line, name):
    """``FParse::Param``: ``-name`` or ``/name`` at the start of the line or after whitespace, ending at whitespace or
    the end; text inside double quotes is skipped; no case."""
    quoted, name = False, name.lower()
    for i, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif not quoted and char in "-/" and (i == 0 or line[i - 1].isspace()):
            end = i + 1 + len(name)
            if line[i + 1:end].lower() == name and (end == len(line) or line[end].isspace()):
                return True
    return False


def _not_editor_token(token):
    lowered = token.lower()
    return (lowered in NOT_EDITOR_TOKENS or lowered.startswith("-run=")
            or (not lowered.startswith("-") and lowered.endswith("commandlet")))


def interactive_editor(command_line):
    """False for a commandlet, ``-game``, ``-server``, ``-unattended`` or ``-RenderOffscreen`` anywhere in the
    line (never judged by position: the engine moves ``-game`` only when it is the first token)."""
    if any(_not_editor_token(token) for token in _tokens(command_line)):
        return False
    return not any(_has_param(command_line, name) for name in NOT_EDITOR_PARAMS)
