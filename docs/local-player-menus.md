# Local Player menus

This file says which control lives where in the local player. Keep it current: any change that adds, moves or removes a menu row, a right-click entry or a default key also updates this file. The rules behind it are in `local-player-design.md`, sections 10 and 11.

Conventions:
- **Page** is a menu page. Its id is in `code`.
- **Block** is one of the six menus the control bar opens directly; its top page is the block's page.
- **→** opens a sub-page. Back, Escape and Left return to the parent page; on a block's top page they close the menu.
- Every row shows the value in effect (rule R1). A switch's row says what the step does for this video: off, no value (nothing runs); on, what runs or why it does not (rule R2).
- A choice, a switch or a step that cannot be taken is greyed and says why on its own row: in short as its value, whole as its tip (rule R6); never in a line of its own under the choices.
- A page is titled as the row that opens it (its back row says the same: Keep receiver awake, Size and position).
- A short list of steps is a slider on its page (`luxacris.step_slider`, the row kind `slider`): its title and the value in effect, then the slider with each step's label under it, lowest first (Auto, Off or Windows at the low end, the browser's Double from Off at the high end); a level saved between the steps is a step of its own, `Custom` as its tip, and a step that cannot be picked is greyed with its reason as its tip (R6). Left and Right pick at once, the mouse on release (the value shows the step under the handle while it moves); the page stays, the slider focused, and is not drawn again while the handle is held. What the page's note said is the slider's tooltip. The sliders: Maximum volume, Wait for the receiver, Brightness in HDR, Pause while the TV switches, Contrast recovery, Peak brightness, White level, Expansion peak, Room, the browser's Double from and Motion's Pictures per second. Choices that are not steps (Quality, Sharpening's levels, Release when paused) stay lists.

## Menus

Six blocks, each opened directly by its control-bar button. There is no main page. The Subtitles button shows `subtitles-outline`; the captions button (C) keeps `closed-caption`.

| Block | Page | Button glyph |
|---|---|---|
| Audio | `audio` | music-note-outline |
| Subtitles | `subtitles` | subtitles-outline |
| Playlist | `queue` | playlist-play |
| Video | `video` | video-outline |
| HDR | `display` | hdr |
| Post-processing | `post` | auto-fix |

Navigation (`LocalSettingsMenu`):
- A block button opens its block with the first row (the back row, named after the block) focused. Another block's button switches the open menu to its block, from any of its pages; the open block's button closes it. The open block's button is underlined (`ON_STYLE`) while its menu shows.
- Back (its row), Escape or Left on a block's top page closes the menu; on a child page they return to the page that owns it.
- A track pick returns to its block, on its Track row. A pick on a page that returned to the former main page returns to its owner instead.
- The block list (`blocks`, titled Settings) lists the six blocks with the values the main page had: the playing audio track or None, the subtitle track or Off, the playlist's `3/24`, `24 files` or `Empty`, the picture size, the HDR output in effect, the active Post-processing steps. It is the overflow button's page (narrow windows, see Control bar). A block opened from it goes back to it on Back; Back on the list closes the menu. Whatever still asks for the main page gets this list.
- The right-click menu's Settings is a submenu of the six blocks (see Right-click menus); each entry opens its block directly. The home page has the same submenu (the control bar is hidden there).
- A page longer than the sheet shows a cue while rows lie below its edge: the last rows fade into the sheet above a small `chevron-down` (`player_ui.FoldCue`, design-code 9). It follows the scroll position, so it goes at the end of the page and comes back when the page is scrolled up again; a row reached with Up / Down or Tab is scrolled clear of it (`MenuScroll.reveal`). The mouse and the wheel reach the rows under it.

### Icons
One icon rule per page (`local_ui.icon_rule`, design-code 5). The back row's `chevron-left` is navigation, not an icon.
- **Every row has a glyph:** the block pages Audio, Subtitles, Playlist (and its folder pages), Video and HDR, the block list (Settings) and Size and position. Their switches have one too: Encode to Dolby Digital `dolby`, Exclusive mode `lock-outline`, Turn on Windows HDR for HDR video `monitor-shimmer`, Shuffle `shuffle-variant`, Play the next file automatically `skip-next` (the Next file button's), Continue into the next season folder `folder-arrow-right-outline`, In black bars `arrow-collapse-down`. A playlist's videos have the home page's `file-video-outline`, the video playing the console's `play` (in place of the tick).
- **No row has one:** Post-processing (its rows run in the pipeline's order and their switches say the state), Passthrough (HDMI), Dolby Vision, Audio delay and Subtitle delay.
- **Only the choices have a mark, the tick of the one in effect:** every other page. A link, a switch, a slider or a command on such a page (Pause while the TV switches, Zoom in, Choose file…) has none.

Five glyphs the player already had are reused (`dolby`, `skip-next`, `play`, `file-video-outline`, `subtitles-outline`); six are new, from the same bundled mdi6 set (`monitor-shimmer`, `shuffle-variant`, `folder-arrow-right-outline`, `lock-outline`, `format-vertical-align-top`, `arrow-collapse-down`). `closed-caption` belongs to the captions button (C) alone: the Subtitles block's Track row has the Subtitles button's `subtitles-outline`, as Audio's Track row has the Audio button's `music-note-outline`, and Second subtitles has `format-vertical-align-top`. `tests/test_menu_rules.py` checks every page.

### Audio (`audio`)
A status line first: `Now: ` and the audio path in effect, live (the former Audio output page's). Then:
- Track → `audio_track`: every audio track, the playing one checked; `No audio tracks` (disabled) without any. No Off. The row shows the playing track, or None. A pick returns to Audio.
- Night mode → `night`: Off, Light, Strong.
- Maximum volume (a slider): 100 % (default, unity gain), 130 %, 150 %, 200 %. The top of the volume slider and mpv's `volume-max`; the row reads mpv's value back.
- ReplayGain → `replaygain`: Off (default), Track, Album. The row names the playing track's gain (`Track · −6.5 dB`, `Album · −6.5 dB (track)` without an album gain, `Track · no tags in this file`), or `Not used · bitstreaming`.
- Output device → `device`. A choice returns to Audio.
- Passthrough (HDMI) → `passthrough`: a switch each for Dolby Digital (AC3), Dolby Digital Plus (E-AC3), DTS, DTS-HD MA / DTS:X, Dolby TrueHD / Atmos.
- Speaker layout → `channels`. A choice returns to Audio.
- Encode to Dolby Digital (switch).
- Exclusive mode (switch; greyed when passthrough, encoding or a layout forces it, saying which: `Required for passthrough`, `Required for Dolby Digital`, `Required for the speaker layout`, the whole as its tip).
- Audio delay → `delay`. The device delay for this output path (PCM, Dolby Digital encoding or each passthrough codec): ±10 ms, ±50 ms, Reset. Without a file, with no output and while the output opens it is the last path's ("Last output"); the next file starts with it. After another output device was chosen in this session, until a path plays on it, the section names that device (its delay for the last path). Then the file's own delay: ±10 ms, ±50 ms, Reset. While Motion runs, a last line names its share of the total (`Motion · +42 ms, keeps the sound with the picture`). On Vulkan, under display sync or with mpv's audio clock where the frames come at the display's rate, another line names the time each picture waits to be shown (`Display · +125 ms, keeps the sound with the picture`; design 10.5).
- Keep receiver awake → `receiver` (titled Keep receiver awake): the switch, then the slider Wait for the receiver (Off, 0.5, 1, 2 s: the silence sent first after the device opens).
- Release when paused → `release`: Keep, After 30 s, After 5 min.
- Restart audio output. While the device is released on pause it waits for Play (`Audio output restarts at Play`).

The Audio output page (`output`) is retired: its rows moved here unchanged, in the same order.

The YouTube player's Audio page (the first row of its main page) has two rows, with one definition,
`youtube_audio.rows`: its gear menu renders it and the browser's in-page menu receives it (a pick through the
`audio` action). A status line first: `Now: ` and what plays, as the I overlay's Audio line (`German · Opus 2.0 ·
48 kHz`), or `No audio track`. Then Track → `audio_track`: the video's audio tracks as YouTube names them
(`English (US) original`, `German`, `English descriptive`), sorted by name, each with its
codec, channels and bitrate (`Opus 2.0 · 128 kb/s`), the playing one checked; the row shows the playing track, or
None. A pick, and A, switch mpv's audio track in the playing file with no reload (each file starts on the track its
format choice asks for), and a pick returns to Audio. A video with one unnamed track lists it by its codec and channels
(`AAC 5.1`, the bitrate as its value); one with none of YouTube's tracks (a live video, its sound with the picture)
lists the stream playing alone; with no sound, `No audio tracks` (disabled). An info note follows the Track row when
the track asked for the video (the page's at a handoff, or one picked, at a reload) is not offered: `Portuguese
is not offered for this video here: English (US) original plays.` (a described track: `English descriptive`).

### Subtitles (`subtitles`)
- Track → `sub_track`: Off, then every subtitle track, the shown one checked. The row shows the track, or Off. A pick returns to Subtitles.
- Second subtitles → `sub_second`.
- Size and position → `sub_style` (titled Size and position): Larger, Smaller, Higher, Lower, In black bars.
- Text style → `sub_text` (`format-color-text`; design 11.29): Colour (White, Yellow, Light grey), Edge (Outline, Outline and shadow, Box), Outline (Thin, Normal, Thick), the switch Apply to styled subtitles (ASS) (off: styled subtitles keep their own look; a muted note says signs and karaoke may look wrong when it is on), and Reset while the style is not the default. Text subtitles only; image subtitles keep theirs. The row reads `White · outline`, `Yellow · box · thick outline`, `… · styled too`.
- Subtitle delay → `sub_delay`: −1 s, −100 ms, +100 ms, +1 s, Reset.
- Subtitle mode → `sub_mode`: Auto, Always, Forced only, Off.
- Brightness in HDR (a slider): Windows SDR white (`Windows`, its level as the step's tip), 100, 150, 203 (default), 250, 300 nits. The white of text subtitles in HDR video on an HDR output (mpv's `sub-hdr-peak`, read back). Image subtitles (PGS) keep the brightness they were authored with (`image-subs-hdr-peak` stays mpv's). The row reads `Not used · SDR output` on an SDR output and `Not used · SDR video` over SDR video, where subtitles follow the video's white.
- Load subtitles…

The YouTube player's Subtitles/CC page has the video's tracks (`No subtitles for this video`, a line
that cannot be picked, when a loaded video has none), More languages, Subtitle delay and
Load subtitles… (the window only). The Subtitle delay page has one definition,
`player_ui.subtitle_delay_rows`: both players' menus render it and the browser's in-page menu receives it.

### Playlist (`queue`)
Open folder plays the most recently played half-watched video, unless another was finished after it; then the first unwatched video after the most recently finished one. The playlist follows the folder structure. The top page lists the videos of the opened folder, then one row per subfolder. A subfolder row (folder icon) shows `Playing · 2/8` when it holds the playing file, otherwise `8 videos`, and opens that folder's own page (`queue:<relative path>`), which lists its videos and subfolders. A folder that holds only one subfolder is merged with it (`Show\Season 1`). The page opens scrolled to the playing item, or to the subfolder that holds it.

A single file opened by itself (Open file…, the home page, a drop, Explorer) brings its folder: the folder's videos, without subfolders, in natural order, become the playlist, playing that file (a folder of more than 500 videos gives the 500 around it: `Playlist · 500 of <n> videos in this folder`). The file starts at once and the playlist fills when the folder is listed. A file already in the playlist plays there.

While a page's playlist plays (the entries mpv expands a page into; design 11.31), the top page starts with `<the page's title> · <n> videos` (the title the page gives its playlist, from the first entry that carries it; `This page's playlist` until then and for a page without one): one row per entry (its title, else host and name; glyph `web`, the entry playing `play` and ticked, `Opening…` while it opens, `Failed · <reason>` for one that could not open), a row plays its entry; then the section `Playlist` and the playlist of files below. The block list's Playlist row then reads the entry's place (`2/5`).

A video row plays it. A video gone since it was listed reads `Not found` and stays, so it can still be removed. Removing the video that plays keeps its place: Next and Previous go to its neighbours in the playlist. On a video row: Delete removes it, Alt+Up / Alt+Down move it, and its right-click menu has Play, Move up, Move down and Remove from playlist; its tooltip says so. After a removal the page pins **Undo remove** `<name>` under its rows (tooltip `Put <name> back in the playlist (Ctrl+Z)`): it, or Ctrl+Z, puts the video back in its place, the shuffled order and the playing video's place as they were. It goes when the playlist changes again or the menu closes.

Below the list, on the top page only:
- Open folder… (only while the playlist is empty).
- Add to playlist… (Ctrl+Shift+O).
- Open playlist… (`.m3u8` or `.m3u`; it replaces the playlist).
- Save playlist… (`.m3u8`, UTF-8; only while the playlist has videos).
- Clear playlist (only while the playlist has videos).
- Shuffle (switch): Next and Previous follow a shuffled order, of the files or, while one plays, of a page's playlist; the list keeps its own order. A shuffled playlist that has played through stops (with Repeat: The whole playlist, it starts again).
- Repeat → `repeat`: Off, This video, The whole playlist; the row reads `Off`, `This video` or `Playlist`.
- Play the next file automatically (switch).
- Continue into the next season folder (switch).

### Video (`video`)
- Playback speed: an inline control, the block's first entry, not a row (design 11.24). Its title, then a minus button (Slower), a slider, a plus button (Faster) and an editable value (`1.35×`). 0.25× to 4×; the slider's steps are 0.25, 0.3, 0.4 … 1.9, 2, then 2.5, 3, 3.5, 4, each the same distance apart (22 intervals), with the labels 0.25, 0.5, 1, 1.5, 2 and 4 only. The slider snaps to the steps; a typed value (up to three decimals, a point or a comma, with or without ×) is kept as typed, clamped to 0.25-4, and puts the slider between its steps; plus and minus go to the next step up or down. Keys: Up and Down stop on the slider and on the value; Left and Right on the slider walk the steps (Page Up / Page Down five, Home / End the ends); Enter applies a typed value, leaving the field without Enter keeps the speed in effect; Escape while typing discards the typed value, and a second Escape closes the block. Home, End, Page Up and Page Down on the slider never reach Start over or the chapter keys. The wheel scrolls the page. There is no Playback speed page: the YouTube player's `speed` page opens Video here.
- Chapters → `chapters`.
- Edition → `editions` and Title → `titles` (a disc or a file with several editions).
- Picture size → `view`: Fit, Fill, Crop 2.39:1, Crop 1.85:1, Auto crop, Zoom in, Zoom out, and Aspect ratio → `aspect` (Auto, 4:3, 16:9, 1.85:1, 2.39:1). Auto crop's row reads the shape it shows (`Auto crop · 2.39:1`), `Auto crop · checking…`, or why nothing is cropped (`· no black bars`, `· the picture's edges vary, not cropped`, `· the picture size changes, not cropped`, `· too dark to tell`, `· checked at another picture size`, `· not checked: <why>`); chosen, it stays for the next videos until Fit is chosen (design 9.2, Auto crop).
- Refresh rate → `refresh` (also under Video in the YouTube player's own window): the switch Match the display to the video (on by default; On: the video's rate, 24p → 24 Hz, or the nearest whole multiple where the display has none, 25p → 50 Hz) and a muted note that Motion's Partial and Smooth run the display at its highest rate while they are on, and Remove judder at a whole multiple, whatever the switch; the switch Even motion at faster speeds (on by default; while Match is off greyed, `Needs Match on`: with Motion off or on Remove judder, a faster speed above the matched mode's rate uses Motion's forms for frames faster than the refreshes there, [plugins/motion.md](plugins/motion.md#what-ships), Display rate; the Motion row then reads `Every frame used` below 2 frames a refresh, `Evened out, some frames not shown` between 2 and 4, short of whole ratios, and `Frames skipped · <why>` where its forms cannot run, beside Motion's off switch: `Frames skipped · not for a turned video`) and its muted note; the row shows `Off` or `On`, with the rate while switched (`On · 23.976 Hz`; windowed, `On · in full screen`, `Off · 120 Hz for Motion` while Motion has the display: design 11.17). The rate matched is the picture rate after deinterlacing (1080i25 deinterlaced: 50; a progressive picture Deinterlacing Auto leaves alone: 25), and the page's status names it (`Now 50 Hz for 50 fps video (deinterlaced) · desktop 60 Hz`). Then the slider Pause while the TV switches (Off, 1, 2, 3, 5 s), and under Sync to the display the switch Sync video to the display (on by default; mpv's `video-sync=display-resample`; a viewer's Off is kept). Its value reads mpv's `display-sync-active`: `active`, `speed +0.10 %`, `speed unchanged`, or `Not used · bitstreaming` / `display rate unknown` / `minimized` / `still frames`. While the viewer has it off, the Video page's Refresh rate row ends in ` · display sync off`. While Motion runs or may run, or reads mpv after a step that left it off ([plugins/motion.md](plugins/motion.md), A GPU that cannot keep up), Motion sets the sync itself and the value reads `On · for Motion` (`On · for Motion, no resampling (bitstreaming)` with display-vdrop); the switch keeps the viewer's own choice for when Motion is off.
- Input range → `input_range` and Output range → `output_range`: Auto, Limited, Full (moved from HDR; the settings keep their keys).
- Colour profile → `icc`: Auto (the Windows profile of the display), Off, the chosen Profile file, Choose file… (`.icc` / `.icm`, checked before use). SDR output without Windows' automatic colour management only; otherwise the row reads `Not used · HDR output` or `Not used · Windows manages colour`.
- Seek-bar thumbnails → `previews`: Off, On hover, On hover + prepare.
- Screenshots → `screenshots`: a note on what a shot is (on an SDR output, the picture as shown, at the window's size, with every effect) with the three keys; Format: JPEG or PNG (lossless), and a muted note that on an HDR output SDR video is saved as an SDR copy at the video's size; HDR video on an HDR output: HDR PNG (default) or SDR copy, with a muted note on both; HDR video on an SDR output: As shown (tone-mapped) or HDR PNG at the video's size (taken while Motion runs, the HDR PNG holds the frame where Motion shows a picture between frames, a shot as shown keeps it: [plugins/motion.md](plugins/motion.md#hdr-film-on-an-sdr-output)); the folder with Change…, Open and Default. The row's value is what a screenshot of the open video is saved as (`JPEG`, `PNG · HDR as shown`, `PNG · HDR · video size`, `JPEG · SDR copy · video size`).
- Addresses → `addresses` (the row reads `yt-dlp <version>` or `Not installed`; design 11.30): a muted note (web videos from sites yt-dlp supports go through yt-dlp, a separate program, your own or one the player downloads when asked; streams and web files open in mpv; follow each site's terms), Quality → `address_quality` (Best, 2160p, 1440p, 1080p, 720p; a muted note: for pages yt-dlp's format, for HLS and DASH streams the manifest's variant up to that height; a change reopens the video playing where it is, a live HLS or DASH stream at its newest part; design 11.31), Request headers → `address_headers` (the row reads `None`, the header names with `· 1 site` / `· no sites listed`, or `Not used · refused`; a muted note on where they go (every server the stream points the player to, redirects included) and what is refused, Headers… (one `Name: value` a line) and Sites…, a warning note when refused; design 11.31), Recent addresses → `address_recent` (the row reads `Off`, `On · none yet` or `On · <n>`; the privacy note, a warning while off, then the switch Recent addresses (off by default), while on the addresses kept (title or host and name, the host, `· shortened` when only what the address does not need was left out, `· shortened, may not open` when a query string or sign-in was; YouTube addresses keep `v`, `list` and `index`) and Clear recent addresses; design 11.31), yt-dlp → `ytdlp` (the status line; the copy: Automatic with what it found or `None found`, Downloaded by the player, Next to the player, Your own copy, On PATH, each `Not there` when missing; Choose file…; under Download, while the player has not downloaded a copy: Download yt-dlp… (asks first; greyed outside an installed build) and its note; under Updates: Check for updates, and with a downloaded copy Update with its outcome or why not, Use updates and its note, Remove downloaded yt-dlp… (asks first; `Not removed` when it could not); under JavaScript runtime: Deno (what yt-dlp finds: `Deno <v> · downloaded by the player`, `Deno · on PATH` or `None found`), while none is found Download Deno… (asks first; greyed outside an installed build) and its note, with an older downloaded copy Update Deno, with the downloaded copy in use Remove downloaded Deno… (asks first; `Not removed` when it could not); the updates note), Browser sign-in → `ytdlp_signin` (the privacy note as a warning, then the switch Browser sign-in (off by default), under Browser the choices Brave, Chrome, Chromium, Edge, Firefox, Opera, Vivaldi, Whale, then Sites… with the list, a warning note when a list was refused, and for a browser other than Opera, under Profile, Most recently used and the browser's profiles on this PC by name (the folder beside a name that differs; a chosen one gone reads `Not there`), with a muted note below Most recently used when none is found), for Firefox under Container, All containers, No container and the profile's containers by name (a built-in one named as one of the user's with `Firefox's own` beside it; a chosen one gone reads `Not there`), the switch Use my yt-dlp config and plugins (off by default) and its muted note, Extra arguments (a text box; `None`, the text, or `Not used · refused`) with a warning note when refused and a muted note on the rules.
- New versions → `versions` (the last Video row; glyph `update`; the row reads `On`, `On · <version> is out`, `Off` or `Off · <why>`; design 11.33): the status line (`Version <v> is up to date (checked <date>)`, `Version <new> is out. You have <v>.`, `Version <v>. Not checked yet.`, `… Could not check on <date>: <why>. The player tries again after a day.`, `Off: nothing is checked.`, `Off: <why>.`), the switch Tell me about new versions (on by default; one setting with Browser setup's; off and greyed with the reason where the build cannot check: `only in the installed player`), Download with the new version while one is out (opens the release page in the browser), and the muted note on what is sent.

### HDR (`display`)
The block the YouTube player calls HDR output (its row and page title stay `display_menu.MAIN_ROW` and `DISPLAY_TITLES`; the Local Player overrides both). The pages below are unchanged.
- Measure scenes ahead and the three metadata switches set options only the player's own mpv build has (`display_output.BUILD_OPTIONS`): each goes to an mpv only when it carries the patch adding it (`mpv_build.carries`, read at each mpv start, never a start argument), and the row reads `Not in this mpv` otherwise.
- A status note on what the display gets, and a Warning when the mpv's libplacebo lacks a patch of the player's
  build (`mpv_build.hdr_notice`, also on the Tone curve page; [dev/mpv-updates.md](dev/mpv-updates.md)).
- Output format → `display_mode`: `Auto (follow the display)`; `HDR10 · PQ, BT.2020`; `HDR · P3 gamut in BT.2020`; `SDR (tone-mapped BT.709)`; `Dolby Vision` (greyed, design R6: `This PC cannot send it`).
- Tone mapping by → `tone`: `Player (to the display peak)`; `Display (HDR10 static metadata)`; `Display (per-scene metadata)`.
- Tone curve → `tone_curve`: the curves (Auto picks by the video: Dolby Vision ST 2094-10, HDR10+ ST 2094-40, HDR10 BT.2390, else Spline; the row and the Auto choice name its pick), Dynamic peak detection, Measure scenes ahead (a switch, on by default: each HDR10 scene's peak and average measured a few seconds ahead, mpv's `hdr-scene-ahead`; its value says what mpv's `hdr-scene-ahead-state` says: `On · in use`, `On · from the next scene` after a start or a seek, `On · starting`, `On · <why not>` (mpv's reason in the row's words, `display_menu.AHEAD_OFF`, as `HDR10 (PQ) video only`, `decoding ahead could not keep up`; a failure as `On · could not run: <mpv's reason>`); `On · needs Dynamic peak detection`), and the slider Contrast recovery (Off, 0.3, 0.5).
- Peak brightness (a slider): Auto, 400, 600, 800, 1000, 1500, 2000, 4000 nits; the Auto step's tip says what Auto uses now (`1000 nits`, or `Not used · …`).
- Room (a slider, design 11.37): Dark (the default: the picture as it is), Dim, Bright. For HDR video on an HDR10 output, the picture's dark and middle tones are raised for a room brighter than the dark one HDR video is made for; the brightest stay. The value is the chosen room and, where it does nothing now, why: `Bright · HDR video only`, `· no HDR video yet`, `· SDR output`, `· PQ output only`, `· BT.2020 output only`, `· full-range output only`, `· display not known`, `· the output's peak is not known`, `· the peak is under 100 nits`, `· the peak is over 10000 nits`, `· failed on this GPU`, `· its shader could not be written`. Compare shows the picture without it, and the row says so (`· Compare shows the original`).
- SDR video → `sdr_hdr` (SDR video on an HDR output; the row reads `Not used · SDR output` on an SDR output): As SDR (default), Brighter SDR, Expand to HDR. Then, under Levels, the note `Moving White level picks Brighter SDR; moving Expansion peak picks Expand to HDR.` and the sliders White level (Brighter SDR: 160, 203, 250, 300, 400 nits; the step Windows uses says `Windows` as its tip) and Expansion peak (Expand to HDR: Auto, the HDR output's peak as its tip, 400, 600, 1000 nits). Each shows the level kept whichever mode is on; picking a level, the one kept too, also picks the mode that uses it. Last, under Colours, the switch Wider colours (off: `BT.709`; on: `Perceptual`).
- Dolby Vision → `dolby_vision`: Apply Dolby Vision metadata, Enhancement layer (switches); then, under More of the metadata, three switches, on by default (`On · the display tone-maps` while it does, as Measure scenes ahead, which then is not sent to mpv): Scene offsets (`hdr-offsets`), Trims for this display (`hdr-trims`), Scene black, gamut and light levels (`hdr-scene-black`, `hdr-source-gamut`, `hdr-static-levels`), each `On · none in video` or `On · metadata not applied` where it does nothing. The row reads `Metadata · profile 8` or `Base layer · profile 8`, `Not used · none in video` without Dolby Vision, and, for a Dolby Vision track whose decoded frames carry no RPU (it plays as its base layer, design 11.21), `Not used · no RPU in the stream (profile 8)` when its first frame has none, `Not used · RPU not supported for H.264 (profile 9)`, or else `Not used · RPU not applied (profile 8)`; the I overlay's Input line ends in the same reason with `(base layer)`.
- Last, under Windows HDR (Local Player only), the switch Turn on Windows HDR for HDR video (on by default; `local_hdr`, design 11.26): when an HDR video plays and Windows HDR is off on the window's display, the player turns it on, and off again when the video ends with nothing next, an SDR video loads, the output format is set to SDR, the file closes, the window moves to another display, the switch is turned off or the player closes. Its value: `Turned on for this video`, or why it does nothing: `Waits for an HDR video`, `Output format is SDR`, `Windows HDR is already on`, `This display has no HDR mode`, `Windows does not report this display`, `Windows does not say whether this display has HDR` (before Windows 11 24H2), `Windows refused it on this display`, `Another player window switched it`, `Turned off in Windows: not turned on again for this video` (you turned it off while the video played); `Windows only` (disabled) elsewhere.

The YouTube player has the same pages under its HDR output row (main page, before Post-processing), in its own gear menu and in the browser's in-page menu, with the shared picture choices. The pages have one definition, `display_menu.display_rows`: both players' menus render it and the browser's in-page menu receives each page as it shows it (`player_ui.menu_page`, changes through the `display` action). Differences: the YouTube player keeps Input range and Output range on its HDR output page (the Local Player has them on Video, `RANGES_PARENT`), and has no Subtitles ▸ Brightness in HDR (it sends no `sub-hdr-peak`) and no Colour profile page. The YouTube player uses the Colour profile chosen in the local player.

### Post-processing (`post`)
The rows follow the order the steps run in. A switch with a choice behind it (Noise reduction, Artifact removal, Debanding, Motion, Sharpening) keeps the choice while it is off: its page still ticks the choice, and its status line says `Off: nothing runs. Turned on, it uses <choice>.` (not "again": it may never have run; Noise reduction's choice includes ` · temporal` while Temporal is on; Motion's kept mode ends `, not needed for this video` where it cannot help for this video, and the switch turns it on all the same); nothing of that step is loaded (Motion's exception: Even motion at faster speeds, below). Off, the row has no value (design R2); turning it on, or picking the ticked choice, brings the choice back; the switch and the choice are both saved.

The page starts with the row Preset (below), then:

1. Deinterlacing → `deinterlace`: Auto, Off. Auto deinterlaces frames marked interlaced (DVDs, 1080i Blu-rays) and leaves progressive video alone; a local file whose frames are marked interlaced is checked (about a second, deinterlaced meanwhile) and a clearly progressive picture is left progressive, film in 3:2 pulldown (local files from NTSC DVDs, TV captures, up to 1920x1088) shown at its film frames' own rate (23.976 or 24 a second) ([design 11.8](local-player-design.md#118-hidden-settings-made-visible)). The row says `Auto · active`, `Auto · not interlaced`, `Auto · progressive picture, not deinterlaced` or `Auto · film frames restored`. Compare keeps it.
2. Noise reduction → `denoise`: a switch, off by default. Its page holds two settings: the level → `denoiser`: Denoise · keeps grain (default), Denoise · removes grain (two levels named by what they do, no Auto); then the switch Temporal → `denoiseTemporal` (off by default, for either level), then a status line. Picking a level also turns Noise reduction on (Denoise, [plugins/denoise.md](plugins/denoise.md)). Temporal is a setting of its own: its switch shows the saved value whatever the level and changes only that, never turning Noise reduction on; while Noise reduction is off the level in use stays ticked, the status line reads `Off: nothing runs. Turned on, it uses Denoise · keeps grain.` (`Denoise · keeps grain · temporal.` with Temporal on), and nothing is loaded. Otherwise the status line is Denoise's status, which says why Denoise does not run for this video when it cannot (the level and Temporal then still show as chosen). The row says the level, with ` · temporal` when Temporal is on (` · temporal not with the enhancement layer` where Denoise runs after a Dolby Vision full enhancement layer, where Temporal does not run; ` · temporal needs more video memory` on a GPU with too little video memory for it), or why Denoise does not run for this video. Compare turns it off. A saved Light or Medium is the level that keeps grain, a saved Strong the one that removes it.
3. Artifact removal (Restore, and its options).
4. Debanding (Deband, and its options).
5. Rescale → `rescale`: a switch, on by default (the scaling policy; [plugins/double.md](plugins/double.md#the-choice-and-when-it-runs)). On, the picture is scaled to the window: Downscale below 1×, Upscale up to 1.6× (inclusive), Double then Downscale above 1.6× up to 2× (exactly 2×: Double alone), Double then Upscale above 2×; chroma is Chroma · detail (the default; where it cannot run, Spline36 and the reason, design 11.18), or Spline36 or Bilinear where chosen in the editor. The row says the chain that runs now (`On · Double → Upscale`, `On · Upscale`, `On · Double → Downscale`, `On · Downscale`, `On · Not needed (1:1)`), and in parentheses why a step of the policy does not run: `On · Upscale (Double too slow on this GPU)` (two frame-time readings in a row over the frame interval that would fit with Upscale in Double's place: Upscale takes Double's place for the rest of the file, said by the step's name on the row and the Fit line), `On · Double (frames drop)` (frames drop with Double and would without it too: the chain stays), `On · Upscale (Double off · <reason>)`, `On · Lanczos (Upscale failed on this GPU)`, `On · Mitchell (stretched one way)`; with mpv's scaler chosen for a band in the editor, `On · Mitchell` or `On · Lanczos`. Off loads none of Double, Upscale and Downscale: mpv scales plainly, as Compare original shows it (bilinear, Mitchell to shrink, bilinear chroma). The chevron opens the Rescale pipeline editor (design 11.18): Double's threshold, the step below 1× and from 1×, the chroma upscaler and the Double model, in a window in both desktop players and as pages in the browser's in-page menu: on Rescale pipeline, Double from is a slider over 1.2× to 3× and Off (a threshold saved between them a step of its own; a step that cannot be chosen greyed, its reason as its tip and once below the slider), then the pages Below 1×, From 1×, Chroma upscaler and Double model (a choice the others rule out greyed with its reason, design R6: Mitchell below 1× `Needs Double from 2× or more, or off`, Lanczos from 1× `Needs Double off`; in the window after the choice's name). The window keeps its field (any step from 1.05× to 4×). Double model: Double Movie (default), `Double Stream · faster, less faithful` (opt-in, in the window only; not on the browser's pages) and Double Max, the last two where their weights ship. A Double model this build lacks: `On · Upscale (Double off · Double Max is not in this build)` (or Double Stream). With Double Stream chosen and Restore's Auto still reading the source: `On · Upscale (Double waiting for the source's codec and bitrate)`. The ratio is the shown picture's against the source picture shown, after a crop (the W key's Crop 2.39:1 included), for Double as for Upscale and Downscale. Rescale replaced the Chroma upscaling, Upscaling and Downscaling rows; saved Upscaling and Downscaling settings give way to Rescale on once.
6. Motion → `motion`: a switch; where nothing is saved, either player’s own window follows Auto (Remove judder where the display has no mode at the video's rate or a whole multiple of it and shows its frames for uneven times, else Off; design 11.17, Default). In the YouTube page, Auto uses Remove judder where frames would show for uneven times at the current display rate and playback speed. The Motion page has a working Sync switch and shows why Match needs the detached window. Its page lists Auto first (chosen, its value what runs, the row's after `Auto · `; its tip the rule), then the modes Remove judder (`film look`), Partial and Smooth ([plugins/motion.md](plugins/motion.md)); picking a mode turns Motion on, picking Auto goes back to it (a saved Off, an older install's too, stays until then). Following Auto, the switch is on (it shows the setting, design R2) and the row reads `Auto` while nothing plays, `Auto · …` until the video's answer is known, then `Auto · ` and what runs (`Auto · Remove judder`, `Auto · off`, `Auto · off · every frame used` at Match's mode, `Auto · Not needed`); the page's status line says what runs, then Auto's answer and why (`Auto gives Remove judder here: this display has no mode at the video's 23.976 fps or a whole multiple of it, and at 60 Hz the video's frames show for uneven times. Turning Motion on or off, or picking a mode, takes Auto's place; picking Auto brings it back.`), and the line on the display's rate only while the display is switched for Motion. Turning Motion off or picking a mode replaces Auto. The Local Player keeps a local video's own choices (design 11.29). The YouTube page and detached window share the choice. Saving the preset includes the change. Off, the page ticks the mode last chosen (`motionMode`; Remove judder until one is chosen) and the switch turns it on again; at Match's mode, where Motion's forms for faster frames run while it is off (Even motion at faster speeds), the status line says what runs there instead. A mode that cannot help for this video is greyed with its reason (design R6: 60p on 60 Hz, Partial and Smooth `Display under 1.5× the video`; 24p on 120 Hz, Remove judder `Frames already even`; a display no faster than the video, `Display not faster`; above 4 frames a refresh, Partial and Smooth `Over 4 frames a refresh`; the tip whole, `Not needed: …` or `Frames skipped: …`). Where the preset's mode is greyed and this video has its own Motion choice, the page starts with a note naming the way back (`Remove judder, the preset's mode, is not needed for this video, so it cannot be picked here. Back to it: This video's choices ▸ Back to the preset (every choice of this video goes back). …`). While Partial or Smooth is chosen, Pictures per second follows the modes as a slider (`luxacris.step_slider`, the row kind `slider`): its title and value (`60 fps · 2.5×`, or `Off · capped at 40 fps`), then a slider over the steps for this video, lowest first, each step's rate under it (`40`, `60`, `120`; a step found too slow on this GPU greyed and skipped: the keys step over it, the mouse takes the nearest step that can be picked). Left and Right pick at once; the mouse picks on release, the value showing the step under the handle while it moves; the page stays, the slider focused. With one step there is no slider, the title and value alone. Then a line on the cap (`Each video takes the highest step up to your choice (up to 60 fps); …`). Where the video's frames come faster than the refreshes (between 1 and 2 a refresh) the one step is the display's rate (`120 fps · 0.8×`) and the line `The video's frames come faster than the display's refreshes: one picture a refresh, every frame used (…)`; the row then reads `Smooth · every frame used` (`, lighter for this GPU` after it where the lighter form runs; `Off · faster than this GPU` where neither fits; `Off · not with Denoise yet` behind stages that read too many frames ahead themselves, the line naming them); between 2 and 4 a refresh (short of whole ratios) the lighter form runs, some frames not shown, the line `… one picture a refresh, evened out, some frames not shown (…)` and the row `Smooth · evened out, some frames not shown`; above 4 a refresh Partial and Smooth are greyed (`more than 4 frames a refresh`) and the line reads `Off · frames skipped: more than 4 frames a refresh`. The row names the mode that runs, with its rate (`Smooth · 60 fps`) and a step down (`Smooth · 60 fps (120 fps too slow on this GPU)`, `Remove judder (Smooth too slow on this GPU)`), `Not needed` where the display has nothing to gain, or `Off · <reason>`; its page adds the line `Smooth · 60 fps · 2.5× · 23.976 fps on 120 Hz` and, in either player's own window, a line on the display's rate (`In full screen the display runs at its highest rate while Partial or Smooth is on.`; the rules: [plugins/motion.md](plugins/motion.md#what-ships), Display rate).
7. Sharpening → `sharpen`: Auto, Low, Medium, High (Sharpen, [plugins/sharpen.md](plugins/sharpen.md)). It runs on the displayed signal after every scaler and tone mapping. Auto sharpens streams (Medium) and takes a local file's strength from its class (the quality Restore reads, the scale, Double, Restore, the HDR amount: [plugins/sharpen.md](plugins/sharpen.md), "Auto rule"); the row says what it picked and the status why. A PQ source on a PQ output runs the HDR amount and the row says so; the amounts, the status lines and when it applies are in [plugins/sharpen.md](plugins/sharpen.md) ("HDR amount").
8. Dithering → `dither`: Auto, Error diffusion, Blue noise · temporal, Blue noise · static. Auto's rate rule reads the picture rate after deinterlacing, and its status names it (`Error diffusion · 8-bit output · 25 fps video`, `libplacebo temporal blue noise · 50 fps video (deinterlaced)`); at 10 bits it says when mpv's 32-bit output stages are missing (`libplacebo temporal blue noise · 10-bit output · this mpv's build lacks 32-bit output stages`) or the output keeps blue noise ([plugins/dither.md](plugins/dither.md)).
9. Fit to this GPU → `gpufit`: Auto (default), Keep my choices (saved as `gpuFit`). Auto and Keep my choices both report timing and dropped frames for the stages Fit measures at the current picture size and output depth (design 11.20), including Double with every step locked. An enabled Sharpen step is measured even with Rescale off and only Sharpen running. Auto steps down only where the measured frame does not fit this GPU, giving up the least that is enough: first blue noise in place of Dither's error diffusion at 10 bits, then Spline36 in place of Chroma, Denoise without Temporal (where Temporal is on), Restore luma only, Restore off, Double Movie in place of Double Max, Double Stream in place of Double Movie (only where Restore runs), Upscale in place of Double, Mitchell in place of Downscale (not on Vulkan, where it saves nothing measurable), and last Sharpen off and mpv built-in in place of Deband, alone or with the lighter steps (design 11.20). Where the measured frame has room, Auto takes one step up, Double Max in place of Double Movie (on matrix cores and mains power, not beside Motion's Smooth, never from Double Stream or Double Max chosen in the pipeline editor), and goes back to Double Movie when the room is gone. While Compare shows the original, the row says `Auto · held while Compare original is on` or `Keep my choices · held while Compare original is on`. After Compare, both modes keep the timing, consecutive readings and drop warning for the same processed picture at the same playback settings. A change to the picture or its playback settings starts fresh readings. The row otherwise says `Auto`, `Auto · measuring…`, `Auto · 1 step down`, `Auto · 1 step up`, `Auto · frames drop` or `Keep my choices · frames drop`; its page adds a status line with the steps and the timing (`Restore luma only · 10.5 of 8.3 ms per frame at 120 fps`), which the I overlay also shows while a step or a drop is in effect. Rows that stepped say so: `On · Upscale (Double too slow on this GPU)`, `On · Double (Double Movie in place of Double Max)`, `On · Double (Double Stream in place of Double Movie)`, `On · Double (Double Max in place of Double Movie)` (the step up), `On · Mitchell (Downscale too slow on this GPU)`, `Blue noise · too slow on this GPU`, `Restore · compressed · luma only`, `Restore · compressed · luma by Double Stream`, `Off · too slow on this GPU`. Where Double Stream could take Double Movie's place but cannot run, the status line ends `· Double Stream in place of Double Movie not available: <why>`.
10. Your shaders → the Your shaders window (design 11.32), not a page: the row's value is `None`, `2 on`, `1 on · 1 checking · 1 off`. The window lists each shader of the user's own with its switch, its placement (Source, Doubler · in place of Double, After scaling, Output) and what it does now (`On`, `On · not measured`, `Checking on this GPU…`, `Off · <why>`); Add…, Remove, Move up, Move down, Check again, Close. Under the list, the selected shader's path, what it does now and, while it is switched on and nothing else keeps it off, its check on this GPU (at which sizes: `Checked on this GPU at 1080p → 2160p: first frame 0.2 s, 0.05 ms a frame`; where nothing was measured, why), then its parameters (//!PARAM numbers), each with its range and default; Apply values, Reset to defaults. The browser's in-page menu has a read-only page of the same lines.

   After Your shaders, above Compare original: the output line and the Renderer line (the GPU interface and the decoder, with the reason when either is not the one asked for).
11. Compare original (B), a switch. In the desktop players' sheet it is pinned under the rows: on a page that scrolls (full screen at a large scale) it stays at the sheet's bottom edge, in view; on a page that fits it follows the last row.

Deband again after sharpening is gone; a saved setting for it is ignored.

The I overlay's Upscaling and Downscaling lines also say how mpv's scaler treats light: `linear light` while shrinking (SDR and HDR), `sigmoid` while enlarging SDR video, nothing for HDR video enlarged. While Downscale or Upscale runs the line says nothing about light.

Every Post-processing page has one definition, `player_ui.picture_rows`: both players' menus render it and the browser's in-page menu receives each page as it shows it (`player_ui.menu_page`), so the rows, their order, values, statuses and tooltips are the same in all three. The YouTube window's Advanced… row is the last row of its gear menu's main page.

### This video's choices (`film`, `film_hdr`)
While the video playing has picture choices of its own (changed while it plays, or remembered from before; design 11.29), Post-processing and HDR start with the row This video's choices (no glyph on Post-processing, `movie-cog-outline` on HDR, by their icon rules). Its value names them (`Debanding, Tone curve`, `3 choices`; `Not used` when only a remembered choice that could not be used is left). Its page (titled This video's choices, Back to the block it came from): a note on what is kept, a line per choice with its default (`Debanding: Off (default On)`), a muted `Not used, the default runs: …` line per remembered choice this build no longer offers, then Save to preset and Back to the preset, each with the preset's name as its value (each returns to the block). Save to preset makes the video's choices the preset's (for every video, the explicit save of design 11.20 Presets); Back to the preset drops them.

### Preset (`presets` and its pages)
The first row of Post-processing in all three menus (design 11.20, Presets). Its value is the preset in effect, with ` · by rule` when a selection rule chose it and ` · changed` while the choices differ from it (`Defaults`, `Anime · by rule · changed`). Its page, titled Preset: a status line (`In effect: Defaults, chosen here · changed: Debanding Off`), a choice per preset (Defaults first; the one in effect ticked), then, while it is changed, Save to preset and Back to preset (each with the preset's name); Save as a new preset; for a preset other than Defaults, Rename… (desktop only) and Delete preset (a page with Delete <name>); then three links:
- Never step down (`preset_locks`): a switch per stage in pipeline order (Denoise, Restore, Deband, Chroma, Double, Downscale, Sharpen, Dither), `Locked` or `May step down`, then Motion, greyed (`Steps first, no lock`, its tip `Motion steps first: fewer pictures a second, down to 36 fps; its own rule: Remove judder, then off.`); the row's value names the locked stages or `None`. Fit to this GPU never steps a locked stage down while this preset is in effect. Keep my choices locks every stage.
- Selection rules (`preset_rules`): a link per condition (Source 576p or less, Source below 1080p, Source 2160p, HDR source, SDR source, Video above 30 fps, Display twice the video rate or more, Shown at 2160p or more, Shown below 2160p, HDR output, Streams, Vulkan, Direct3D 11) whose value is the preset it chooses or `Not used`; its page picks Not used or a preset. Rules imported from the flow page with other conditions are listed under Imported rules (first) as `Remove: <condition> → <preset>`. The first rule that holds for the video chooses its preset; the row's value counts the rules.
- Step-down ladder (`fit_ladder`): Order (`fit_mode`: Least quality lost first, the players' order and the default; In order, then drop steps no longer needed; In order until the frame fits; Least total loss; then what happens when no step is enough: Give up nothing; say frames drop (default), or Take every step that helps; frames still drop), a switch per step in the ladder's order whose page (`fit_step_<step>`) has On, the condition it runs under (Always or a condition above), Move earlier and Move later, and what it gives up and saves as measured; then Back to the shipped ladder. Sharpen off, then mpv built-in in place of Deband, are on as shipped and last; the other candidate steps are off as shipped and say `Not ranked by itself`.
Desktop only: Import presets from a file… (a file exported from [dev/fit-to-gpu-flow.html](dev/fit-to-gpu-flow.html); its rules and step-down ladder replace the player's, a file without them keeps the player's, and the toast says which were replaced). In all three menus the page ends with a note that a change of a setting never changes a preset. The browser's in-page menu fetches these pages when they open (the bridge's `page` action) and sends their changes as the `preset` action.

## Right-click menus

**On the video:**
- Open file… (Ctrl+O)
- Open folder… (Ctrl+F)
- Open URL… (Ctrl+L)
- Close file (Ctrl+W)
- Settings ▸ Audio, Subtitles, Playlist, Video, HDR, Post-processing (each opens its block; Ctrl+1 … Ctrl+6)
- Window size ▸ 50 % (Alt+0), 100 % (Alt+1), 200 % (Alt+2), Fit the screen (the submenu is disabled until a video plays)
- Always on top (Shift+T; checked while on)
- Playback info (I)
- Playback log
- Save diagnostics… (a text file to attach to a problem report: design 11.14)
- Keyboard shortcuts…
- Add to playlist… (Ctrl+Shift+O)
- Screenshot (Ctrl+S)
- Screenshot without subtitles (Ctrl+Shift+S)
- Screenshots original and processed (Alt+S)
- Open screenshot folder
- A-B loop: Off (Shift+L)
- Go to live (End; only while a live stream plays: design 11.31)
- User guide (F1)
- About…

**On the home page:**
- On an item: Open, Open containing folder, Remove from list (Del).
- Open file… (Ctrl+O)
- Open folder… (Ctrl+F)
- Open URL… (Ctrl+L)
- Clear viewing history… (available for local history or saved YouTube positions; it asks before clearing both and the seek-bar thumbnails)
- Settings ▸ the six blocks, as on the video (the home page hides the control bar)
- Always on top (Shift+T)
- Playback log
- Save diagnostics…
- Keyboard shortcuts…
- User guide (F1)
- About…

**User guide** opens a window with this guide's pages (`docs/user-guide.md`, its pages and images,
the plugin pages, PRIVACY, README and COMPATIBILITY: `build_installer.GUIDE_FILES`, shipped beside the
core; a run from source reads `docs/`). Its links to those pages open there, web links in the browser;
a page the copy lacks (INSTALLER, CONTRIBUTING, the developer docs) says so; a link to a section goes there (the
headings get GitHub's anchors), and pictures fit the window's width. Its field **Find in this page**
(Ctrl+F) marks every place of the text in the page shown, counts them (`2 of 5`) and goes to the first
from the current one after a pause in typing; Enter or F3 goes to the next, Shift+Enter or Shift+F3 to the previous, round past either end;
Esc clears it. **About…** (its window titled
`About Lux Acris`) shows
the version, the mpv build in use (its `luxacris-install.json`), the licences summary and every licence
text with the source code offer first (the install folder's `Licenses/`; from source: LICENSE, NOTICE,
LICENSES and where the source is). One window each per player window (`luxacris.about`). The browser
player has both at the end of its menu (its About window titled `About Lux Acris for the browser`).

The key after an entry is the action's current binding. It follows the user's changes.

**On a playlist row** (the Playlist block): Play, Move up (Alt+Up), Move down (Alt+Down), Remove from playlist (Del).

## Home page
With nothing open the window shows the home page: the brand, the buttons **Open file…**, **Open folder…** and **Open URL…** (their tooltips name the keys, `Open file… (Ctrl+O)`; one column in a narrow window), the hint `or drop a file, a folder or a playlist here`, then the list. The list has two sections: **Continue watching** (videos not finished, newest first; a show whose next episode is found moves here as that episode, with `Next episode`) and, under its heading, **Watched** (finished videos). The heading is not a row: the keyboard and the mouse skip it. Enter or a double-click opens an entry, Delete removes it: a notice at the page's foot, `Removed from the list: <name>` with **Undo** (tooltip `Undo (Ctrl+Z)`), puts it back as it was for 10 seconds (a show's row: all its episodes). A button or a row reached from the keyboard shows the 2 px focus ring (`FOCUS_RING`, design-code 2), outside the yellow buttons; a click shows none. Details: design 11.26.

## Mouse
- The wheel over the picture and the volume slider changes the volume (5 % a notch, as Up / Down); a horizontal wheel or tilt seeks 10 s; over the seek bar the wheel seeks 10 s, up forward. Both players (design 11.26).
- A click on the picture: play / pause. Double-click: full screen. Right-click: the menu above.

**The error banner** (above the home page or the video, when a file cannot be opened or played): Show log (the Playback log), Remove (only when the file is in Continue watching, the viewing history or the playlist: it takes it out of them) and Close. **The Playback log** window: Open log folder, Save…, Copy (Copy and Save leave out web addresses and the user folder). Details: design 11.25.

## Control bar
The console along the bottom of the video ([design-code 9](brand/design-code.md#9-player-layout)), two rows:
- Top: the elapsed time, the seek bar, the duration.
- Bottom left: Mute (M; it reads Unmute, with `volume-off`, while muted), the volume slider (a click puts it under the pointer, a drag from anywhere on it follows, as on the seek bar).
- Bottom centre: Previous file (Shift+P), Play/pause (K; the large round button), Next file (Shift+N). Their tooltips name the file they open (`Previous: <name> (Shift+P)`); greyed where there is none, they read `No previous file` / `No next file` (`No previous video` in a page's playlist).
- Bottom right: Playback info (I; underlined while shown), Subtitles on/off (C; `closed-caption`; underlined while on; it only turns the subtitles on or off, and its tooltip and accessible name are `Subtitles on/off (C)`, its key's name, never the Subtitles button's; the Subtitles block button, `subtitles-outline`, opens the menu), the six block buttons (Audio, Subtitles, Playlist, Video, HDR, Post-processing; each block's name is its tooltip and accessible name, and the open block's button is underlined), Theater (T; in full screen it stays Theater and goes to the maximised window), Full screen (F; `Exit full screen` in full screen, the only button that says so).
- Narrow windows keep play/pause on the centre line (`Controls.fit_width`, measured from the buttons at 1×): the full row needs a 992 px bar (the right-hand buttons are 40 px wide). Below that Playback info leaves the bar (I and the right-click menu still show it), so a half-screen 960 px window keeps all six block buttons; below 912 px they fold into one overflow button, Settings (`dots-horizontal`), which opens the block list. As the window widens again the buttons come back in reverse order. In full screen the bar is drawn at `ui_scale` and always has the full row. While folded, the overflow button closes an open menu.
- While the bar shows, the subtitles rise above it.

A block opens as a sheet at the right edge of the picture, between mpv's status lines at the top and the console.

A click on the bar never takes the keyboard from the player: Space stays play/pause whichever button was clicked. While a video plays, the bar and the mouse pointer over the video hide after 2.5 s without pointer movement; any movement shows both again. Paused, or with the settings menu open, the pointer stays.

## Keyboard shortcuts
Change them with right-click → Keyboard shortcuts…. Overrides are stored in QSettings `keys/<action id>`. Digits and symbols match with or without Shift (keyboard layouts differ in which need it), and with AltGr (which Windows reports as Ctrl+Alt) where the keyboard layout types the symbol with it (`[` and `]` are AltGr+8 and AltGr+9 on German and Swiss layouts; never a digit: Ctrl+Alt+1 is its own key); letters do not (S and Shift+S differ). A digit-row key that types another character (AZERTY's `&` `é` … `à`) acts, alone, with Ctrl or with Alt, as its digit where no key takes that character: `&` jumps to 10 %, Ctrl+`&` is Ctrl+1, Alt+`&` Alt+1. A symbol held with Ctrl is the symbol the layout types for that key (`local_features.typed_key`): Windows gives some such keys a control character, which Qt names as another key (Ctrl + the German main `+` arrived as `]`), so in both players, the tour's keys and the editor Ctrl + the German main `+` is Ctrl++ (Ctrl + `-` on Swiss and Nordic layouts arrived as `_`). With Shift held the symbol is Shift's: Ctrl+Shift+6 (0x1E) is Ctrl+^ on US layouts, as Qt already names Ctrl+Shift+1 Ctrl+!. Letters, digits and dead keys keep Qt's key. These are the default keys; the dialog and the tooltips write a letter in upper case (`Mute (M)`) and the media keys in words (`Play/Pause key`, `Next track key`), and its filter finds either name. *Fixed* keys cannot be changed. *Unbound* actions have no key until the user gives them one.

| Group | Action | Default keys |
|---|---|---|
| Playback | Play / pause | K, Space |
| | Back / forward 5 s | Left / Right |
| | Back / forward 10 s | J / L |
| | Back / forward 1 min | Ctrl+Left / Ctrl+Right |
| | Start over | Home |
| | Previous / next chapter | PgUp / PgDown |
| | Previous / next frame | , / . |
| | Play Up next now | N (only during Up next) |
| | Jump to 0 %, 10 % … 90 % | 0–9 (fixed; the digit row's keys on any layout, AZERTY's & é … à too) |
| | Media play, pause, play/pause | media keys (fixed) |
| | Next edition / title | E |
| | A-B loop | Shift+L |
| | Slower / faster | [ / ] (the inline speed's steps, 0.25×-4×) |
| | Normal speed | Backspace |
| | Go to live | End (only while a live stream plays) |
| Audio | Volume up / down | Up / Down |
| | Mute | M |
| | Next audio track | A |
| | Audio delay +10 ms | Ctrl+=, Ctrl++ |
| | Audio delay −10 ms | Ctrl+- |
| Subtitles | Subtitles on / off | C |
| | Next subtitle track | S |
| | Subtitle delay −100 ms / +100 ms | Z / X |
| | Second subtitles | Shift+S |
| | Larger / smaller | =, + / - |
| | Higher / lower | Shift+Up / Shift+Down |
| Picture | Compare original | B |
| | Screenshot | Ctrl+S |
| | Screenshot without subtitles | Ctrl+Shift+S |
| | Screenshots original and processed | Alt+S |
| | Next picture size | W |
| Files | Open file | Ctrl+O |
| | Open folder | Ctrl+F |
| | Open URL | Ctrl+L |
| | Close file | Ctrl+W |
| | Undo remove | Ctrl+Z |
| | Previous / next file | Shift+P / Shift+N |
| | Media previous / next | media keys (fixed) |
| | Add to playlist | Ctrl+Shift+O |
| | Shuffle on / off | unbound |
| | Repeat: off, this video, the playlist | unbound |
| Window | Full screen | F, F11 |
| | Theater | T |
| | Playback info | I |
| | Audio, Subtitles, Playlist, Video, HDR, Post-processing menu | Ctrl+1 … Ctrl+6 (open or close that block) |
| | Always on top | Shift+T |
| | Window size 50 % / 100 % / 200 % | Alt+0 / Alt+1 / Alt+2 |
| | Window size: fit the screen | unbound |
| | Keyboard shortcuts | unbound |
| | User guide | F1 |
| | Cancel Up next / exit full screen | Esc (fixed) |

On the home page only Open file, Open folder, Open URL, Close file, Full screen, Add to playlist, the six menu keys, Always on top, Keyboard shortcuts and the User guide act. The arrows, Enter, Delete, Home, End, PgUp and PgDown always stay with the list there.

A window size makes the picture the video's own size in screen pixels times the preset (its display size: anamorphic video counts as shown). It leaves full screen or a maximised window first, stays within the screen's work area (larger presets fit it and say so) and never below the window's minimum, and keeps the window's centre. mpv has the same keys (Alt+0 / 1 / 2, Shift+T, [ ], Backspace); none clashes with a key above (design 11.26).

The keys act whenever the player window is the active window, wherever the pointer is: over the video, the control bar, outside the window or at the screen edges in full screen. The open menu keeps the arrows, Enter, Space, Escape and Tab for itself; every other key still acts (K, M, F, J, L…). A right-click menu keeps all keys while it is open.
