# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The AI tools (local_mcp, docs/dev/control.md) against a fake channel: each tool is one control
command, its result the player's own answer, a refusal an error with the player's reason, and no
tool reaches anything but the local pipe."""
import ast
import json
from pathlib import Path

import pytest

from luxacris import local_control, local_mcp
from luxacris.local_pipes import PipeRefused


class FakeChannel:
    """Answers as the player would, and keeps what it was sent."""

    def __init__(self, answers=None):
        self.sent = []
        self.answers = answers or {}

    def __call__(self, command):
        self.sent.append(command)
        answer = self.answers.get(command['cmd'], {'ok': True})
        if isinstance(answer, Exception):
            raise answer
        return answer


GREYED = {'ok': False, 'error': 'Exclusive mode is greyed: Required by the Dolby Digital encoding: other apps '
                                'are silent while the player plays.'}
ROW = {'ok': True, 'page': 'post', 'clicked': True, 'status': [],
       'row': {'title': 'Debanding', 'value': 'Not used · 4:4:4 video', 'kind': 'switch', 'on': True, 'enabled': True}}


def test_every_tool_is_one_command_of_the_channel():
    assert [tool.name for tool in local_mcp.TOOLS] == [
        'player_state', 'menu_pages', 'menu_page', 'menu_set', 'open_file', 'seek', 'pause', 'play',
        'compare_original', 'set_speed', 'size_window']
    for tool in local_mcp.TOOLS:
        assert tool.cmd in local_control.COMMANDS
        assert tool.schema['type'] == 'object' and tool.schema['additionalProperties'] is False
        assert set(tool.schema['properties']) == set(tool.fields)
        assert tool.description
    channel = FakeChannel()
    calls = [('player_state', {}), ('menu_pages', {}), ('menu_page', {'page': 'post'}),
             ('menu_set', {'page': 'post', 'row': 'Debanding', 'value': True}),
             ('open_file', {'path': 'C:/Videos/clip-a.mkv', 'time': '0:10'}), ('seek', {'time': 75}),
             ('pause', {}), ('play', {}), ('compare_original', {'on': True}), ('set_speed', {'value': 2.5}),
             ('size_window', {'size': 0.5})]
    for name, arguments in calls:
        text, error = local_mcp.call_tool(name, arguments, channel)
        assert not error and json.loads(text) == {'ok': True}
    assert channel.sent == [
        {'cmd': 'state'}, {'cmd': 'pages'}, {'cmd': 'menu', 'page': 'post'},
        {'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': True},
        {'cmd': 'open', 'path': 'C:/Videos/clip-a.mkv', 'time': '0:10'}, {'cmd': 'seek', 'time': 75},
        {'cmd': 'pause'}, {'cmd': 'play'}, {'cmd': 'compare', 'on': True}, {'cmd': 'speed', 'value': 2.5},
        {'cmd': 'window', 'size': 0.5}]


def test_a_menu_page_is_read_by_its_id_and_a_file_by_its_full_path_on_this_pc():
    menu_page = local_mcp.BY_NAME['menu_page']
    assert menu_page.schema['required'] == ['page']      # no read of every page (seconds): one at a time
    channel = FakeChannel()
    for path in ('clips/a.mkv', '', '\\\\server\\share\\a.mkv', 'https://example.invalid/a.mkv'):
        text, error = local_mcp.call_tool('open_file', {'path': path}, channel)
        assert error and text.startswith('Refused: ') and text[len('Refused: '):] == local_control.path_problem(path)
    assert channel.sent == []                            # nothing was sent for them
    assert local_control.request.__defaults__[-1] == local_control.ANSWER_MS >= 10000   # a read may take seconds


def test_a_result_is_the_players_own_text():
    channel = FakeChannel({'set': ROW})
    text, error = local_mcp.call_tool('menu_set', {'page': 'post', 'row': 'Debanding', 'value': True}, channel)
    assert not error and json.loads(text) == ROW         # the row as the menu draws it: "Not used · 4:4:4 video"
    assert 'Not used · 4:4:4 video' in text


def test_a_refusal_is_an_error_with_the_players_reason():
    channel = FakeChannel({'set': GREYED})
    text, error = local_mcp.call_tool('menu_set', {'page': 'audio', 'row': 'Exclusive mode', 'value': False}, channel)
    assert error and json.loads(text) == GREYED


@pytest.mark.parametrize('failure, words', [
    (PipeRefused('another account owns it'), "not this user's local player in this Windows session"),
    (local_control.NoAnswer('the local player did not answer in time'), 'may still carry the command out'),
    (ConnectionError('the local player is not running'), 'Start it with --control'),
])
def test_a_player_that_cannot_be_asked_is_an_error_that_says_why(failure, words):
    text, error = local_mcp.call_tool('player_state', {}, FakeChannel({'state': failure}))
    assert error and words in text


def test_unknown_tools_and_arguments_send_nothing():
    channel = FakeChannel()
    assert local_mcp.call_tool('mpv_command', {'args': ['quit']}, channel) == ("unknown tool 'mpv_command'", True)
    assert local_mcp.call_tool('seek', {'time': 3, 'exact': False}, channel) == ('seek takes no exact', True)
    assert channel.sent == []


def test_the_tools_reach_only_the_local_pipe():
    """No network listener or client: the module imports nothing that opens one, and its channel is
    local_control.request (the local pipe, this user, this session)."""
    source = Path(local_mcp.__file__).read_text(encoding='utf-8')
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or '')
    assert not imported & {'socket', 'http.server', 'urllib.request', 'socketserver', 'asyncio.streams'}
    assert not any(name.startswith(('mcp.server.sse', 'mcp.server.streamable_http', 'uvicorn', 'starlette'))
                   for name in imported)
    assert 'mcp.server.stdio' in imported
    assert local_mcp.call_tool.__defaults__ == (local_control.request,)


def test_without_the_extra_it_says_how_to_get_it(monkeypatch, capsys):
    import builtins
    real = builtins.__import__

    def no_mcp(name, *args, **kwargs):
        if name == 'mcp' or name.startswith('mcp.'):
            raise ImportError(name)
        return real(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', no_mcp)
    assert local_mcp.main() == 2
    assert local_mcp.NOT_INSTALLED in capsys.readouterr().err


def test_the_sdk_server_builds():
    """With the extra installed (skipped without it): the SDK's server builds over a fake channel."""
    pytest.importorskip('mcp.server.lowlevel')
    server = local_mcp.build_server(FakeChannel({'set': GREYED}))
    assert server.name == local_mcp.NAME
