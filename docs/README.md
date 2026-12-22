# Documentation

Where each kind of document lives, which file owns which facts, and how to keep
them from drifting apart. Read this before adding, moving or splitting a doc.

## Map

| Path | What it holds | Kind |
|---|---|---|
| `../README.md` | what Lux Acris is, the plugins in one line each, system requirements, a short install, contact, licence | entry |
| `../PRIVACY.md` | every use of the network, sign-ins, what stays on the PC, what diagnostics hold | reference |
| `../CONTRIBUTING.md` | issues only, no pull requests; how to report a bug with the diagnostics | reference |
| `../SECURITY.md` | supported versions; reporting a security problem privately | reference |
| `../CHANGELOG.md` | what each released version contains | reference |
| `../ROADMAP.md` | what may come after 1.0, without dates | reference |
| `../INSTALLER.md` | build, validate and sign an installer; publish an mpv security update | reference |
| `../COMPATIBILITY.md` | the browser and GPU matrix, checks for another PC (code prints this name) | reference |
| [../site/index.html](../site/index.html) | the static website: the front page and a page for each problem the player answers, links to the current release and guides, and search metadata | entry |
| [user-guide.md](user-guide.md) | the user manual for both players and the browser extension | manual |
| [user-guide/install.md](user-guide/install.md) | install, the extension, yt-dlp and Deno, update, uninstall, run from source | manual |
| [user-guide/troubleshooting.md](user-guide/troubleshooting.md) | where to look when something goes wrong; common problems | manual |
| [user-guide/shader-pack.md](user-guide/shader-pack.md) | the shader pack for other mpv players: use, contents, what stays in the players; also the pack's README | manual |
| [dev/testing.md](dev/testing.md) | test tiers, switches, running from a clean clone, the foreground watcher, browser acceptance | reference |
| [dev/names.md](dev/names.md) | product and plugin names, brand rules, internal IDs that stay | reference |
| [dev/third-party.md](dev/third-party.md) | every third-party component the installer and extension carry: version, licence, where its text ships; the tracked pictures (no film frames); licence gaps | reference |
| [dev/architecture.md](dev/architecture.md) | processes, modules, the picture chain, shared shader machinery | reference |
| [dev/control.md](dev/control.md) | the local player's hidden control channel: its rules, commands, the tour file and the AI tools (MCP) | reference |
| [dev/browser-processing.md](dev/browser-processing.md) | the extension's picture processing on other sites: guards, overlay, WGSL chain, the per-machine gate | current state |
| [dev/release.md](dev/release.md) | the release checklist, the release files and where the results go | reference |
| [dev/mpv-updates.md](dev/mpv-updates.md) | the mpv security updater: manifest, checks, staging, fallback, what users see | current state |
| [plugins/](plugins/README.md) | the index and the formats; one page per plugin: what ships, Auto rules, cost, limits, what it was measured against, tests | current state |
| [local-player-design.md](local-player-design.md) | the local-files player's design and numbered decisions | current state |
| [local-player-menus.md](local-player-menus.md) | every menu page, menu entry and default key of the local-files player | current state |
| `brand/` | design code, logo assets and tools (tests read these paths) | reference |
| [deck/lux-acris.pdf](deck/lux-acris.pdf) | the product in ten slides, as of 1.0, and the three slides the README shows (`deck/slides/`); where a number has changed since, the plugin pages hold the current one | reference |

## One owner per fact

A rule, number or behaviour has one home. Everywhere else gets one sentence and a
link. When two places disagree, the owner is right and the other place is fixed.

| Fact | Owner |
|---|---|
| Tests and probes never take over the desktop; how to run each test tier | [dev/testing.md](dev/testing.md) |
| Names and brand rules | [dev/names.md](dev/names.md) |
| The local player's control channel, tours and AI tools: commands, tour file, tools | [dev/control.md](dev/control.md) |
| Third-party components, their licences and attribution | [dev/third-party.md](dev/third-party.md) |
| What a plugin does today | its page in [plugins/](plugins/) |
| The generated shaders' header, its fields and the compatibility promise | [plugins/hook-interface.md](plugins/hook-interface.md) |
| Stage order | design 11.12 in [local-player-design.md](local-player-design.md), `config.PIPELINE` in code |
| The local player's behaviour | [local-player-design.md](local-player-design.md); menus in [local-player-menus.md](local-player-menus.md) |
| What a user sees and does | [user-guide.md](user-guide.md) |
| Installing, updating and uninstalling, as a user does it | [user-guide/install.md](user-guide/install.md) |
| Building, validating and signing an installer | [../INSTALLER.md](../INSTALLER.md) |
| Making a release: the checklist and the release's files | [dev/release.md](dev/release.md) |
| System requirements | [../README.md](../README.md#system-requirements) |
| What uses the network, and what is kept on the PC | [../PRIVACY.md](../PRIVACY.md) |

## Current state

- **Current-state pages** (plugins, design, menus, dev pages) are edited in place
  so they always match the code. A change in behaviour updates its page in the
  same commit.
- **Section numbers are stable** where code cites them (the local player design,
  WP-A to WP-F, R1 to R5). Never renumber; a new decision takes the next number.

## Website

Preview the site with a static server on `site/` (`python -m http.server 8000 -d site`, then
`http://localhost:8000/`). The [Publish website workflow](../.github/workflows/pages.yml) publishes only
`site/` when run manually on `main`. Downloads link the newest release's files themselves, on the site and in the
[README](../README.md), so a release moves them ([release.md](dev/release.md#the-checklist), step 1). The workflow
stops while one of the files is not there (`scripts/check_site_downloads.py`). Keep the [guide index](../site/llms.txt) and each page's structured data consistent with the visible
text and guides.

Each page answers one problem and stands alone: what it looks like, what the player does, how to use it, what
it needs and its limits, each claim as the user guide or a plugin page has it, with a link there. A new page
goes into [the sitemap](../site/sitemap.xml) with the day it last changed (`lastmod`), into the guide index,
onto the front page and into every page's Guides menu; [the site's tests](../tests/test_site.py) fail until it is.
Links speak one language there, with no words added: yellow marks a link, the chevron "›" opens a page of the site
(a tile's title carries it), "↗" leaves the site and the arrow down to a line is a file; a link inside a sentence is
underlined and carries none.

The marks are exact copies from [the brand directory](brand/). When replacing pictures, inspect the new files,
update the [credits](dev/third-party.md) and follow [the picture checks](../tests/test_shipped_images.py).

## Budgets

Review triggers, not deletion rules. A doc over its budget gets a look at what
could move to its owner.

| Kind | Budget |
|---|---|
| A plugin page | about 1,500 words |
| A reference or design page | about 3,000 words |

**Exception: `local-player-design.md`** (about 87,000 words). It is the design reference
for the local player's thirty-odd modules, and about 120 code comments cite its
numbered sections, which must keep their current-state text. Splitting it further would
move current behaviour away from the numbers the code cites, so it keeps its size.
Review it again when a section grows past about 1,000 words.

## Review checklist

Before committing a doc change:
- Relative links and anchors resolve.
- No fact gains a second owner; copies become a sentence and a link.
- A claim that something is stale names the code that shows it.
- A moved file leaves a stub or has every pointer to it updated (code comments
  included).
- User-facing text follows [dev/names.md](dev/names.md).
