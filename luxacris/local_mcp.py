# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""AI tools for the running local player: an MCP server on stdio (docs/dev/control.md).

``python -m luxacris.local_mcp`` (the optional extra ``mcp``: ``pip install -e .[mcp]``). Each tool
is one command of the player's control channel (local_control), sent over the local pipe of this
user in this Windows session; there is no network listener. A tool's result is the player's own
answer, as JSON: the rows, values and status lines as the menu draws them, the playback state as
the player reads it, or the player's reason for a refusal. So an assistant can report only what the
player said.
"""
from dataclasses import dataclass
import json
import sys

from . import local_control
from .local_pipes import PipeRefused

NAME = 'luxacris-local-player'
EXTRA = 'mcp'
NOT_INSTALLED = ('The AI tools need the optional extra "mcp": pip install -e ".[mcp]" in the player\'s '
                 'source folder.')

INSTRUCTIONS = ("Tools for the Lux Acris local player running on this PC. Each result is the player's own "
                "answer: report rows, values and status lines as the player gives them, and a refusal with "
                "the player's reason. Settings change only through the player's menu (menu_set).")
_NONE = {'type': 'object', 'properties': {}, 'additionalProperties': False}
_TIME = {'type': ['number', 'string'], 'description': 'seconds, or a clock such as "1:02:03"'}


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict
    cmd: str
    fields: tuple = ()


TOOLS = (
    Tool('player_state',
         'Read what the local player plays and how, in its own words: the file, the time, paused, Compare '
         'original, the renderer line, the display rate, the Refresh rate row, the Fit to this GPU line, '
         "Motion's row and status, the playback speed, the window's size, the subtitle track, and what "
         'owns the window if anything does.', _NONE, 'state'),
    Tool('menu_pages', "List the player's menu pages: each page's id, title and parent, and the blocks.",
         _NONE, 'pages'),
    Tool('menu_page',
         'Read one menu page as the player draws it now: its rows with title, value, kind, on or marked, '
         'enabled, the reason a greyed row gives and what a row opens beyond the menu; the page\'s status '
         'lines; and "unreachable" with the reason when the user cannot reach the page now.',
         {'type': 'object', 'properties': {'page': {'type': 'string', 'description': 'a page id (menu_pages)'}},
          'required': ['page'], 'additionalProperties': False}, 'menu', ('page',)),
    Tool('menu_set',
         "Set a menu row by clicking it in the player's own menu, so its rules hold: a switch to value "
         'true or false, a choice (value omitted or true), or a link row\'s choice by its title. A greyed '
         'row is refused with the reason the row shows; so is a page the user cannot reach now, and a row '
         'that opens a dialog, another program or the network. The result is the row and the page status '
         'as the menu draws them afterwards.',
         {'type': 'object', 'properties': {
             'page': {'type': 'string', 'description': 'the page id the row is on'},
             'row': {'type': 'string', 'description': "the row's title as the menu shows it"},
             'value': {'type': ['boolean', 'string'], 'description': 'a switch: true or false; a link: a row '
                                                                     'title on the page it opens'}},
          'required': ['page', 'row'], 'additionalProperties': False}, 'set', ('page', 'row', 'value')),
    Tool('open_file', 'Open a video file on this PC by its full path (a drive and folders), from a time when '
         'given, as a second launch opens it.',
         {'type': 'object', 'properties': {'path': {'type': 'string'}, 'time': _TIME},
          'required': ['path'], 'additionalProperties': False}, 'open', ('path', 'time')),
    Tool('seek', 'Seek the open video to a time, as the seek bar does.',
         {'type': 'object', 'properties': {'time': _TIME}, 'required': ['time'], 'additionalProperties': False},
         'seek', ('time',)),
    Tool('pause', 'Pause the open video (the media Pause key\'s path). Read player_state to see it applied.',
         _NONE, 'pause'),
    Tool('play', 'Play the open video (the media Play key\'s path). Read player_state to see it applied.',
         _NONE, 'play'),
    Tool('compare_original', 'Toggle Compare original as the B key does, or set it with "on".',
         {'type': 'object', 'properties': {'on': {'type': 'boolean'}}, 'additionalProperties': False},
         'compare', ('on',)),
    Tool('set_speed', "Set the playback speed (0.25 to 4; 1 is Normal), as the Video page's control does.",
         {'type': 'object', 'properties': {'value': {'type': 'number', 'minimum': 0.25, 'maximum': 4}},
          'required': ['value'], 'additionalProperties': False}, 'speed', ('value',)),
    Tool('size_window', "Maximize the player's window (\"maximized\"), or size it to a fraction (0.25 to 1) of "
         "the screen's free area on each side. Refused in full screen.",
         {'type': 'object', 'properties': {'size': {'type': ['string', 'number'],
                                                    'description': '"maximized", or 0.25 to 1'}},
          'required': ['size'], 'additionalProperties': False}, 'window', ('size',)),
)
BY_NAME = {tool.name: tool for tool in TOOLS}


def command_for(name, arguments):
    """The control command of tool ``name`` with ``arguments``; ValueError for an unknown tool."""
    tool = BY_NAME.get(name)
    if tool is None:
        raise ValueError(f'unknown tool {name!r}')
    arguments = arguments or {}
    unknown = sorted(set(arguments) - set(tool.fields))
    if unknown:
        raise ValueError(f'{name} takes no {", ".join(unknown)}')
    if tool.cmd == 'open':
        problem = local_control.path_problem(arguments.get('path'))
        if problem:
            raise ValueError(f'Refused: {problem}')
    return {'cmd': tool.cmd, **{key: arguments[key] for key in tool.fields if key in arguments}}


def call_tool(name, arguments, channel=local_control.request):
    """(text, is_error): the player's answer as JSON text, refused or not; or why it could not be asked."""
    try:
        command = command_for(name, arguments)
    except ValueError as error:
        return str(error), True
    try:
        answer = channel(command)
    except PipeRefused as refusal:
        return ("Refused: the pipe is not this user's local player in this Windows session; nothing was "
                f'sent ({refusal})'), True
    except local_control.NoAnswer as error:
        return f'The local player did not answer: {error}. It may still carry the command out.', True
    except ConnectionError as error:
        return (f'The local player cannot be reached: {error}. Start it with --control (or '
                'LUXACRIS_CONTROL=1).'), True
    if not isinstance(answer, dict):
        return f'The local player answered something unreadable: {answer!r}', True
    return json.dumps(answer, ensure_ascii=False, indent=1), not answer.get('ok', False)


def build_server(channel=local_control.request):
    """The MCP server of the extra's SDK (mcp 2: handlers given to the low-level Server), its tools
    over ``channel``. A tool's refusal is its result with is_error set, the player's text in it."""
    from mcp.server.lowlevel import Server
    import mcp.types as types

    async def list_tools(_context, _params):
        return types.ListToolsResult(tools=[types.Tool(name=tool.name, description=tool.description,
                                                       input_schema=tool.schema) for tool in TOOLS])

    async def call(_context, params):
        text, error = call_tool(params.name, params.arguments or {}, channel)
        return types.CallToolResult(content=[types.TextContent(type='text', text=text)], is_error=error)

    return Server(NAME, instructions=INSTRUCTIONS, on_list_tools=list_tools, on_call_tool=call)


def main():
    try:
        import anyio
        from mcp.server.stdio import stdio_server
    except ImportError:
        print(NOT_INSTALLED, file=sys.stderr)
        return 2
    from importlib.metadata import version
    if not version('mcp').startswith('2.'):
        print(f'The AI tools need the MCP SDK 2; mcp {version("mcp")} is installed. ' + NOT_INSTALLED, file=sys.stderr)
        return 2
    server = build_server()

    async def run():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)
    return 0


if __name__ == '__main__':
    sys.exit(main())
