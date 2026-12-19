# The local player's control channel, tours and AI tools

Hidden: behind a switch and in no menu (design [11.35](../local-player-design.md#1135-the-control-channel-and-tours-hidden)).
This page owns the commands, the tour file and the AI tools.

## The rules

- **This user, this Windows session, this computer.** The channel rides on the local player's hand-off pipe
  (`local_instance`, `local_pipes`): the pipe's name holds the session and a hash of the user's SID and the
  install folder; the window holds its first instance, owned by this user and open to this user alone, with no
  read or write from below medium integrity, and rejecting remote clients (`PIPE_REJECT_REMOTE_CLIENTS`). A
  control line is answered only when its client is on this computer (Windows names no client computer for it),
  in this session and this user's program at medium integrity or above (`local_pipes.client_problem`); a client
  (`local_control.request`) sends nothing to a pipe another account owns, another session serves or a
  sandboxed program serves (`PipeRefused`). There is no network listener: the AI tools speak MCP on their own
  stdio and reach the player only through this pipe.
- **Off unless switched on.** The window serves the channel only when started with `--control` or with
  `LUXACRIS_CONTROL=1`. Otherwise a control line is answered
  `the control channel is off: the player was started without --control (or LUXACRIS_CONTROL=1)`.
  The switch is read when the window starts: a later launch with it hands its files to the window already
  open and does not change that window's switch. A window that does not hold the pipe (a tour's window, or
  `--new-window`, beside another window of this player) does not serve it: with the switch on it says so on its
  message banner and in the Playback log.
- **Settings change only through the menu.** `set` renders the page in the player's own menu
  (`LocalSettingsMenu`) and clicks the row, the same code as a click, so its rules hold: off means off
  (an option that cannot run stays off and says why), a greyed row stays greyed and the refusal gives the
  reason the row shows (its tooltip, else its value, else the page's status line). The answer is the row and
  the page's status lines as the menu draws them after the click.
- **Only what the user can reach now.** `set` acts only on a page the user can open now from the block list,
  each page on the way opened by an enabled row of its parent (`route_problem`): not the browser player's
  pages, not More languages while the video has none, not Motion's rate unless Partial or Smooth is ticked (on, or
  kept while Motion is off). The refusal says
  which row is missing or greyed; `menu` reads such a page with `unreachable` and the reason.
- **No dialog, no other program, no network.** A row whose click does more than the menu carries `opens`
  where it is built (`SettingsMenu.row(opens=...)`, `player_ui.OPENS`) and is never clicked: a dialog (Extra
  arguments, Headers…, Sites…, Choose file…, yt-dlp's Your own copy while no chosen file is there, Load subtitles…, the playlist's Open folder…, Add to playlist…,
  Open playlist…, Save playlist…, the screenshot folder's Change…, the presets' Rename… and Import…), a window
  (Your shaders, the Rescale pipeline's chevron, Advanced…), Explorer (the screenshot folder's Open), the web
  browser (New versions' Download), a download (Download yt-dlp…, yt-dlp's Update, Download or Update Deno),
  the network (Check for updates; New versions' switch while off: a check that is due runs at once) or a web
  address (Recent addresses, a page's playlist). A row titled with `…` that is not marked counts as opening a
  window.
- **The user's sheet stays as it is.** The channel reads and clicks a copy of the menu that is never shown, so
  a read never rebuilds the sheet the user has open (its page, focus, scroll and a speed being typed stay). After
  a set the user's open page is drawn again for the values it changed, on the row it had in focus, unless a
  value is being typed in it. `state` draws no page: its rows come from the definitions the menu renders.
- **Nothing reaches mpv directly.** Each command takes a path a user takes: open as a hand-off opens, seek as
  the seek bar seeks, pause and play as the media keys, Compare original as B.
- **The window's owner first.** While a modal window, a context menu or the preparation screen owns the window,
  or the window is closing, every command that changes something (`open`, `seek`, `pause`, `play`, `set`,
  `compare`, `speed`, `window`) is refused with the reason; reading still answers.
- **Files on this PC.** `open` takes a full path with its drive (`C:\...`, or `\\?\C:\...`); a blank or relative
  path, a web address, a network path (`\\server\...`, `\\?\UNC\...`), a device path and a file on a network
  drive are refused, each with the reason (`path_problem`; the AI tools check it before sending). A time is not
  negative, in any part (`"1:-30"` is refused).

## Commands

One JSON line `{"id": "<any>", "control": {"cmd": ..., ...}}` on the pipe, one JSON line back. The answer always
has `ok`; a refusal has `error`, in the player's words.

| `cmd` | Fields | Answer |
|---|---|---|
| `pages` | | `pages`: each page's `page` id, `title` and `parent`; `blocks`: the control bar's seven blocks |
| `menu` | `page` | one page: `page`, `title`, `parent`, `rows`, `status` (its status lines and notes in order), and `unreachable` (why the user cannot open it now) for a page off the user's way. One page at a time: a page takes up to about 0.1 s to draw, all of them seconds |
| `set` | `page`, `row` (a title), `value` | a switch: `value` true or false; a choice: omitted or true; a link: `value` the title of a row on the page it opens; a slider: `value` the title of one of its steps, or its label (`"120"`: it holds when the titles change with the playback speed). Answer: `page`, `clicked` (false when it was already so), `row`, `status` |
| `open` | `path` (a full path on this PC), `time` (optional) | `opening`: the path (the disk is not looked at on the GUI thread: a file that is not there gets the player's own error, `state`'s `error`) |
| `seek` | `time` (seconds, or `"1:02:03"`) | `seeking`: seconds (`state`'s `time` reads it at once; the picture gets there with one exact seek, after the seek under way if one runs; a stream mpv seeks only within what it has loaded refuses a time outside it on the picture, and `time` reads where the picture is again) |
| `pause`, `play` | | `requested` (mpv applies it; `state` reads it back) |
| `compare` | `on` (optional) | `compare`: on or off after |
| `speed` | `value` (0.25 to 4; 1 is Normal) | `speed`: as set (the Video page's Playback speed) |
| `window` | `size`: `"maximized"`, or 0.25 to 1 (that fraction of the screen's free area on each side; the window's minimum size at the least) | `window`: `width`, `height`, `maximized`, `full_screen`. Refused in full screen |
| `state` | | `file`, `title`, `loaded`, `loading`, `time`, `duration`, `paused`, `compare`, `speed`, `window` (as `window` answers), `subtitles` (the Subtitles Track row's value), `renderer` (the I overlay's Renderer line), `display_rate`, `refresh_rate` (the Video page's Refresh rate row), `fit` (Fit to this GPU's line), `motion` (`row`: Post-processing's Motion row, its `title`, `value` and `checked`; `status`: the Motion page's lines), `error` (the error banner's message, or ''), `busy` (what owns the window, or '') |

A row: `title`, `value`, `kind` (`switch` with `on`, `choice` with `marked`, `link` with the `page` it opens,
`control` for an inline control such as Playback speed, `slider` with its `steps`, each with `title`, `label`, `marked`,
`enabled` and `reason` when greyed), `enabled`, `tip`, `reason` when greyed, and `opens`
(`opens a dialog`, `opens a window`, `opens Explorer`, `opens the web browser`, `starts a download`,
`reaches the network`, `opens a web address`) for a row that is never clicked; a switch with a chevron has
`options`, the page the chevron opens, or `options_opens` when the chevron opens a window.

The client (`local_control.request`) waits up to 3 s for the pipe and 15 s for the answer.

## Tours

```
python -m luxacris --local --tour <file> [--tour-results <file>] [videos]
```

A tour opens its own window (never a hand-off) without the preparation screen, with a card on the picture
(design 11.35). The viewer moves on: Next (Enter), Back (Backspace), Flip before/after (the Compare key, B),
OK (O), Problem (P, also with the settings sheet open), Fold (H: the card's first line, the answer and a
step's problems only, until H, a note, another step or the tour's end) with a short note typed at the window and shown on the
card as it is typed (Enter keeps it, Esc drops it, Backspace deletes; every other key that types a character is
the note's, while a Ctrl or Alt chord that types none, such as Ctrl+O or Alt+F4, stays the player's or Windows').
No timer moves it on. One tour runs on a window: a tour started on a window that runs one ends the older tour,
its answers written whole first. Known limits: O, P and H are matched by their Windows virtual key too, so they work
on a layout without Latin letters; a character composed by an input method (IME) does not reach a note.

The file, JSON in UTF-8:

```json
{
  "title": "Eye check",
  "steps": [
    {"title": "Banding in a sky",
     "actions": [{"cmd": "open", "path": "clips/sky-test.mkv"},
                 {"cmd": "seek", "time": "0:12"},
                 {"cmd": "set", "page": "post", "row": "Debanding", "value": true},
                 {"cmd": "pause"}],
     "look_for": "smooth steps in the sky at the top of the picture"},
    {"title": "Without Debanding",
     "actions": [{"cmd": "set", "page": "post", "row": "Debanding", "value": false}],
     "look_for": "the steps come back"}
  ]
}
```

- `steps` is a non-empty list; each step needs `look_for`; `title` and `actions` are optional. An action is a
  command above among `open`, `seek`, `pause`, `play`, `set`, `compare`, `speed`, `window`. A relative `path` is
  read from the tour file's folder. When the tour closes (finished or not), the speed and the window size go back
  to what they were before its first `speed` or `window` action.
- A step's actions run in order when it shows (also again after Back). An open waits, at most 60 s, for its
  outcome, written into its one record: loaded (its video plays: a folder's or a playlist's first video, a page's
  entry once mpv starts it), failed by its own failure (`the video did not open: <the player's text>`), `another
  open replaced it` (an open the viewer or a client asked for since, whatever it opens, unless it failed while the
  step's open was held for the renderer), `closed by Close file`,
  `left before the video loaded` (Next, Back, Finish or Close first), or `the video did not load in 60 s`. Every
  other action waits, at most 60 s, while the window's video is on its way: the video renderer starting or
  restarting, an open looked at, scanned, read, held for the renderer or loading, a page's entry asked, a Next being
  found. A held action whose wait runs out, or that Close file ends, is `not run: …`. Such an action, and a
  replaced or closed open, stop the step (its `stopped`; ` (the step stopped here)`). An open not loaded in its
  60 s (with what still held it: `: the video renderer was still starting`, `restarting`) leaves the actions up to
  the step's next open `not run: <that>`, and the next open runs. A held action where the newest open failed and
  nothing plays is `not run: <its reason>`, and the step goes on. After the step's open failed, its next action
  is `not run: another open replaced it` once another open was asked, and the step stops. A subtitle
  file's open is not waited for (with no video: `the subtitle file was not added: <the player's error>`). An open
  of the file already playing, with nothing under way, is not opened again (with `time`, a seek to it: a reopen
  would start the file playing after the step's pause); a change waits while something owns the window. An action
  the player refuses is written on the card and in the results, and the step goes on.
- The opens a step reads: an open asked ends everything older on its way, but an open held for the renderer opens
  once the renderer is there unless a newer open is still on its way (a newer one that failed hands the window back
  to it); Close file drops it, and what a restart would open again. A renderer that stops for good fails, with its
  text, the open held for it and the newest open asked. The player's own advance gives way to an open on its way:
  Up next does not start, a video that fails stays until that open fails too (then the home page), and a stream on
  its first load leaves a Quality change to the next open (one that plays reloads at once).
- A held key acts once: its repeats are dropped.
- The results go to `<tour>.results.json` beside the tour file, or to `--tour-results` (a tour started on a
  window after another writes beside the files the earlier tours there wrote: `<tour>.results-2.json`, `-3`…,
  the first not there yet), rewritten whole after
  every answer and every step, by a thread of their own (a slow drive never holds the picture or the keys; a
  write that fails is said on the card): `tour`, `title`, `started`, `updated`, `finished`, and per step `step`, `title`,
  `look_for`, `answer` (`ok`, `problem` or null), `note`, `answered_at`, `compare` (Compare original when
  answered), `visits`, `actions` (each with `ok`, a refusal's `error`, a set's `row` and `status`; an open's `ok`
  and `error` say how it ended), `stopped` (its later actions were not run), and `running` (its actions still run
  or wait: an answer is written at once, also then).

## AI tools (MCP)

```
pip install -e ".[mcp]"          # the optional extra: the MCP SDK 2
python -m luxacris.local_mcp      # an MCP server on stdio
```

The player must run from the same install folder (the pipe's name holds it) with the switch on. Each tool sends
one command and returns the player's answer as JSON text; a refusal, or a player that cannot be reached, is the
tool's error with the reason.

| Tool | Command | What it does |
|---|---|---|
| `player_state` | `state` | what plays and how, as the player says it |
| `menu_pages` | `pages` | the menu's pages and blocks |
| `menu_page` | `menu` | one page as drawn (`page` required) |
| `menu_set` | `set` | a row set by a click in the player's menu; a greyed row, a page the user cannot reach now and a row with `opens` are refused with the reason |
| `open_file` | `open` | open a file by its full path on this PC, from a time when given |
| `seek` | `seek` | seek the open video |
| `pause`, `play` | `pause`, `play` | the media keys' pause and play |
| `compare_original` | `compare` | toggle Compare original, or set it with `on` |
| `set_speed` | `speed` | set the playback speed |
| `size_window` | `window` | maximize the window, or size it to a fraction of the screen |

Tests: `tests/test_local_control.py` (the commands against an off-screen player, the switch, rows with `opens`,
pages off the user's way, the user's sheet left alone, the path rule, the session and computer rules, another
account's pipe, another process's client), `tests/test_local_tour.py` (the card and its size, Next, Back, Flip, held
keys, a note typed at the native window, the answers and the results file, a failed open while a video plays, a
folder, an open and a step's actions around a start or restart of the video renderer, one that fails or is stopped,
a video opened before the tour, an open left, replaced or closed, the opens a step reads, a second tour on a window, chords and AltGr in a note, O, P and H on a Cyrillic layout, a long word in a
note, H folding the card and what opens it, the end of a tour folded, a long Compare key; `tests/test_tour_desktop.py`: a note typed with real keys, one card, P with the settings sheet open and
a chord in a note on a hidden desktop),
`tests/test_local_mcp.py` (the tools against a fake channel).
