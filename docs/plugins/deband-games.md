# Deband for ReShade

Deband for Direct3D 11 and 12 PC games, as a ReShade add-on. Single-player games only. It
runs the player's Deband ([deband.md](deband.md)) on the game's finished frame. It is not
part of the player's installer, and it is not in the 1.0.0 release.

## What ships

A folder `Deband-for-ReShade-<version>/` (and a zip of it), built by
`scripts/build_reshade_addon.py`:

| File | What it is |
|---|---|
| `luxacris-deband.addon64` | the module ReShade loads; exports `AddonInit` and `AddonUninit`, carries the name, author and description ReShade shows |
| `luxacris-deband.dll` | the add-on itself (.NET Framework 4, part of Windows 10 and 11) with its compiled shaders |
| `INSTALL.txt` | install, settings, uninstall, licences (`games/reshade/INSTALL.txt`) |
| `LICENSE-GPL-3.0.txt`, `LICENSE-Apache-2.0.txt`, `NOTICE.txt`, `ReShade-LICENSE.txt` | the add-on's licence; the Apache-2.0 licence and NOTICE of the dither texture the core carries (`luxacris/shaders/`); ReShade's BSD-3-Clause terms, for the parts of its add-on headers the core holds |
| `manifest.json` | version, build id, shader count and the other files' sha256 (also beside the package) |

The shaders ship compiled only (DXBC, cs_5_0, stripped). Compiled shaders can be
disassembled; no readable shader source ships.

**Needs** ReShade 6.8 or later "with full add-on support" (ReShade's own installer, from
reshade.me). The plain ReShade build loads no add-ons.

**Settings** (ReShade's Add-ons tab, saved in `ReShade.ini`, section `[DEBAND]`):

| Control | Key | Default |
|---|---|---|
| Deband | `Enabled` | on |
| Detail-preserving / Compressed video | `Preset` (`quality`, `compressed`) | Detail-preserving |
| Dither the output | `Dither` | on |

The presets are the player's two (`luxacris/pmp_deband/shader.py` `PRESETS`). Below the controls a
status line says what Deband does (`On: 2560 x 1440, 10-bit HDR10, Detail-preserving.`) or why
it is off, then the GPU and CPU time per frame. Dithering does not apply to scRGB output: there
"Dither the output" is shown off and disabled, with `Dithering does not apply to scRGB output.`;
the setting stays for the game's other outputs.

**When something goes wrong.** An internal error turns Deband off until ReShade loads the add-on
again: every window's status says `Off: an internal error stopped Deband (see ReShade's log).`, also
after a resize or for a new swapchain, and the error is in `ReShade.log`. Without
`luxacris-deband.dll` beside the module (or when it cannot be loaded), Deband is still listed,
says `Off: Deband could not load luxacris-deband.dll, which goes in the same folder as
luxacris-deband.addon64 (see ReShade's log).`, and the load error is in `ReShade.log`. A package
downloaded and extracted with Explorer loads as it is: the module loads the core with
`Assembly.UnsafeLoadFrom`, which accepts the Internet-zone mark Explorer copies onto both files
(.NET Framework 4's `LoadFrom` refuses it in a game's process: measured), for that one file only.
If ReShade offers add-ons no overlay (no Dear ImGui 19250 table), Deband shows no controls: it
says so in `ReShade.log`, and the settings are in `ReShade.ini`.

**Formats.** It reads the swapchain's format and colour space on every frame:

| Swapchain | Colour space | Deband |
|---|---|---|
| R8G8B8A8, B8G8R8A8 | sRGB | on, 8-bit SDR (with the dither; off without it) |
| R8G8B8A8, B8G8R8A8 | any other | off, with the reason |
| R10G10B10A2 | HDR10 (PQ) | on, 10-bit HDR10 |
| R10G10B10A2 | sRGB | on, 10-bit SDR |
| R16G16B16A16 float | scRGB, or none set (Windows reads FP16 as scRGB) | on, scRGB HDR (the dither does not apply) |
| any | BT.2020 with a 2.2 gamma (ReShade reports it as HLG) | off: "…BT.2020 with a 2.2 gamma (or HLG), which is not supported." |
| R10G10B10A2 or FP16 | a colour space ReShade does not name | off: "…a colour space that is not supported…" |
| sRGB-typed 8-bit | any | off, with the reason: an sRGB-typed picture is not supported |
| R11G11B10 float | any | off: "…an R11G11B10 float picture, which is not supported." |
| multisampled, smaller than 64 x 64, any other format | | off, with the reason |
| a game on Direct3D 9, 10, OpenGL or Vulkan | | off: "Deband for ReShade works with Direct3D 11 and 12; …" |

Off means off: a frame it cannot handle is left untouched and the status says why.

**Where it runs.** On ReShade's `present` event: after everything the game drew, its HUD
included, and before ReShade's own effects and overlay. The add-on interface offers no
earlier point that is the same in every game (ReShade's published headers).
So the HUD is debanded with the picture and, with the dither on, takes its noise.

**The game's state.** Direct3D 12 command lists keep no state from one to the next, so the
add-on's commands on ReShade's command list leave the game's alone. Direct3D 11 keeps bindings
across Present: around its work the add-on saves and restores what its commands change, the
compute shader with its class instances, compute views and UAVs 0-2 and compute constant buffer 0.
ReShade 6.8.0 changes no other binding there: in the test program, the game's views on every stage
(slots 0, 5 and 127), a compute UAV above Deband's and the constant buffer are the same after a
present with Deband on, and with the restore left out only Deband's own slots differ (measured).

**8-bit output.** On an 8-bit swapchain Deband runs only with "Dither the output": without it
the bands stay (measured), so Deband is off and says
`Off: on 8-bit output Deband needs "Dither the output"; without it the bands stay.`

## Cost

Measured in our own off-screen test program on an RX 9070 XT, by the add-on's own timers:

| Swapchain | GPU per frame, Direct3D 11 / 12 | Share of a 60 / 144 fps frame (computed) |
|---|---|---|
| 1440p, 8 or 10 bits | 0.56-0.58 / 0.63-0.64 ms | 3.4-3.8 % / 8.1-9.2 % |
| 1440p, FP16 (scRGB) | 0.67 / 0.79 ms | 4.0-4.8 % / 9.6-11.4 % |
| 2160p, 8 or 10 bits | 1.05-1.08 / 1.23-1.24 ms | 6.3-7.4 % / 15.2-17.8 % |
| 2160p, FP16 (scRGB) | 2.14 / 1.75 ms | 10.5-12.8 % / 25.3-30.8 % |

CPU time 0.3-3.1 ms per frame. Added latency about 1.1-2.3 ms (computed from the GPU time and the
Present call's measured extra 0.4-0.6 ms on Direct3D 12); the test program could not measure it
end to end.

## Limits and known gaps

* Single-player games only. Anti-cheat systems may treat ReShade or any add-on as a cheat;
  do not use it in online games.
* The HUD is debanded with the picture (see "Where it runs").
* Off keeps Deband's buffers until the game resizes or closes the swapchain.
* 64-bit games only (no 32-bit build).
* Measured only in our own off-screen Direct3D 11 and 12 test program on one AMD GPU
  (RX 9070 XT); no game has been tried. The checklist below is for your own games.
* Not measured: frame rates of 60-144 fps (the test program could not present that fast; the
  cost table's shares are computed from per-frame times), end-to-end latency, what the desktop
  compositor does with scRGB frames, and any GPU other than this one.

## Test checklist for your own games

For a single-player Direct3D 11 or 12 game you already have:

1. Install ReShade (full add-on support) for the game, copy the two files (INSTALL.txt).
2. Start the game, press Home, open the Add-ons tab: Deband is listed and its status says
   `On: <size>, <format>, Detail-preserving.` Note the format it names.
3. Find a banded scene (sky, fog, dark gradients, a menu background). Toggle the Deband
   checkbox: the bands should soften and fine texture should stay. Try Compressed video on
   the worst skies.
4. Check the HUD and text: they stay sharp (small HUD gradients may be smoothed).
5. Read the GPU time on the status line at the game's usual resolution, and watch the game's
   frame rate with Deband on and off.
6. With HDR on in the game: the status names HDR10 or scRGB; the picture's brightness is the
   same with Deband on and off.
7. If the status says Off, note its reason; if the game crashes or the picture breaks, send
   `ReShade.log` from the game's folder.

## Code

* `luxacris/game_deband.py`: the add-on's shaders from the player's generator; geometry and
  dispatch (`layout`, `buffer_sizes`); compiling (`compile_cs`).
* `games/reshade/addon.cs`: the add-on (present hook, formats, settings, overlay, timing);
  `games/reshade/entry.il`: the exported entry points; `INSTALL.txt`, `ReShade-LICENSE.txt`.
* `scripts/build_reshade_addon.py`: build and package (`--out DIR`); csc and ilasm are part of
  Windows' .NET Framework, d3dcompiler_47 of Windows.
* `scripts/reshade_harness/`: our own off-screen Direct3D 11 and 12 test program, which loads
  ReShade by path into itself (`hooked.py`).

## Tests

* `tests/test_reshade_addon.py` (routine): every shipped variant; the shader text has no
  comments and only neutral names; the bytecode is stripped, also as embedded in a built core;
  the C# core's geometry and format table (with each off reason) against the generator; licence
  headers; name rules on every status; the entry module's exports and version strings; a package
  build with its manifest in the folder and the zip; the install notes; the name of each graphics
  API it is off for; an internal error staying on the status after a resize and for a new window,
  with no frame run, until a new load; the overlay (through a stand-in for ReShade's Dear ImGui table): the error, and
  "Dither the output" off and disabled with its reason on scRGB; the Direct3D 11 save and restore
  on a WARP device (the game's compute views, UAVs, constant buffer and shader back after
  Deband's commands, the slots above untouched, a shader's class instance back with it). The add-on module in a
  process of its own with a stand-in for ReShade's exports (`tests/reshade_fakes/`): with both
  files carrying the Internet-zone mark it loads, registers, draws and unloads; without the core
  it is listed, logs the error and its overlay says it is off; with an export missing, its start
  logs the error and its overlay shows the internal error once. It does not load ReShade.
* `tests/test_reshade_addon_gpu.py` (`LUXACRIS_INTEGRATION=1`; these load ReShade, which makes its own
  update check): the add-on in ReShade 6.8.0 in the off-screen Direct3D 11 and Direct3D 12
  programs on an 8-bit frame: it loads, reports itself on, equals its shader run directly, on
  Direct3D 11 leaves the game's bindings as they were, and off leaves the frame unchanged. On Direct3D 12 under Windows' software rasteriser: it loads,
  runs, is off with its reason on 8-bit output without the dither, and unloads; the bytecode the
  built core embeds is stripped. ReShade64.dll comes from
  `LUXACRIS_RESHADE`; without it the test skips.

## Licence

`GPL-3.0-only`, like the player's Deband. `games/reshade/addon.cs` holds parts of ReShade's
add-on headers (Copyright (C) 2021 Patrick Mours; Copyright (C) 2014-2026 Omar Cornut;
BSD-3-Clause OR MIT): its licence is
`GPL-3.0-only AND (BSD-3-Clause OR MIT)`, the package's (`manifest.json`)
`GPL-3.0-only AND Apache-2.0 AND (BSD-3-Clause OR MIT)`, and ReShade's BSD-3-Clause terms ship
beside it. Its source is in this repository: the generator
(`luxacris/game_deband.py`, `luxacris/pmp_deband/`), the add-on (`games/reshade/`) and its build
script (`scripts/build_reshade_addon.py`). The package itself holds only compiled shaders. It is not
in the 1.0.0 release.
