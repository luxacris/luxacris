# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A small primary subtitle menu, with every other track kept under More."""
from functools import lru_cache
from PySide6.QtCore import QLocale


@lru_cache(maxsize=512)
def language(code):
    code = str(code or '').lower().replace('_', '-').removeprefix('a-')
    base = code.split('-')[0]
    locale = QLocale(base)
    return locale.bcp47Name().split('-')[0] if locale.language() != QLocale.Language.C else base


@lru_cache(maxsize=512)
def language_name(code):
    locale = QLocale(language(code))
    return QLocale.languageToString(locale.language()) if locale.language() != QLocale.Language.C else code or 'Unknown language'


def original_audio_language(info):
    """Use extractor metadata, since dubbed captions can also say 'Original'."""
    for track in info.get('formats', []):
        if (track.get('language_preference') or -1) >= 10 and track.get('language'):
            return language(track['language'])
    # Single-language sources often have no explicit original/dub preference.
    languages = {language(t.get('language')) for t in info.get('formats', [])
                 if t.get('acodec') != 'none' and t.get('language')}
    return languages.pop() if len(languages) == 1 else ''


NO_SUBTITLES = 'No subtitles for this video'


def subtitle_menu(tracks, account_language, source_language=''):
    """Off, then the original audio language, English and the account's language where the video has
    them (a language it has none in is left out), and the rest under More languages. A video with no
    subtitles at all: Off and one line that says so, which cannot be picked."""
    subs = [t for t in tracks if t.get('type') == 'sub']
    originals = [t for t in subs if str(t.get('lang', '')).endswith('-orig')
                 or '(original)' in str(t.get('title', '')).lower()]
    audio = next((t for t in tracks if t.get('type') == 'audio' and
                  (t.get('original') or 'original' in str(t.get('title', '')).lower())), None)
    original_language = language(source_language) or (language(audio.get('lang')) if audio else '')
    if not original_language:
        codes = {language(t.get('lang')) for t in originals}
        if len(codes) == 1:
            original_language = codes.pop()
    original = next((t for t in originals if language(t.get('lang')) == original_language), None)
    primary = [{'id': 'no', 'name': 'Off'}]
    used = set()
    seen_languages = set()
    for code, role in ((original_language, 'Original'), ('en', ''), (language(account_language), 'Account')):
        if not code or code in seen_languages:
            continue
        seen_languages.add(code)
        matches = [t for t in subs if language(t.get('lang')) == code]
        # Prefer the marked original; otherwise a direct track over a translation
        # from another language, then a human caption over automatic captions.
        matches.sort(key=lambda t: (not (role == 'Original' and t is original),
                     ' from ' in str(t.get('title', '')).lower(),
                     'auto-generated' in str(t.get('title', '')).lower(),
                     str(t.get('lang', '')).lower() != str(account_language).lower()))
        name = language_name(code) + (f' · {role}' if role else '')
        if matches:
            track = matches[0]; used.add(track['id'])
            primary.append({'id': track['id'], 'name': name})
    if not subs:
        primary.append({'id': None, 'name': NO_SUBTITLES})
    more = [{'id': t['id'], 'name': str(t.get('title') or language_name(t.get('lang')))[:100],
             'lang': str(t.get('lang', ''))[:35]} for t in subs if t['id'] not in used]
    more.sort(key=lambda t: (t['name'].casefold(), t['lang']))
    return {'primary': primary, 'more': more}


def _generated(track):
    """A track of YouTube's automatic captions (yt-dlp's '<lang>-orig', or so titled)."""
    return (str(track.get('lang') or '').lower().endswith('-orig')
            or 'auto-generated' in str(track.get('title') or '').lower())


def caption_choice(track):
    """How the YouTube player carries a subtitle choice to the next videos: 'off' for no track, (its language
    code, whether it is automatic captions) for a track in a language, None for one without (a file's)."""
    if track is None:
        return 'off'
    code = str(track.get('lang') or '')
    if not code:
        return None
    return code.removesuffix('-orig'), _generated(track)


def _code(track):
    """A track's caption code as YouTube names it: its lang without yt-dlp's '-orig', lower case."""
    return str(track['lang']).lower().removesuffix('-orig')


@lru_cache(maxsize=512)
def language_and_script(code):
    """A caption code's language (as language() reads it) and script: its own ('zh-Hant'), else the one its language
    is written in there (Qt's: 'zh-TW' Hant, 'zh-CN' and 'zh' Hans, 'sr' Cyrl, 'en' Latn); '' for a language Qt does
    not know. What the next videos keep of a choice, its region apart."""
    code = str(code).removesuffix('-orig').replace('_', '-').removeprefix('a-')
    locale = QLocale(code)
    return language(code), QLocale.scriptToCode(locale.script()) if locale.language() != QLocale.Language.C else ''


def caption_track(tracks, choice, exact=False, own=None):
    """The subtitle track of `tracks` that shows `choice` (caption_choice; a hand-over's reading, as YouTube showed
    its captions): 'no' for 'off'. `exact`, the video handed over: the track with the code YouTube showed ('en-US',
    'zh-Hant') and its kind (automatic captions or not). Else, the next videos: a track in its language and script
    (language_and_script: 'zh-TW' is 'zh-Hant', not 'zh-Hans'), a video's own track before automatic captions, as
    YouTube does (`own`: the codes of its own tracks, as yt-dlp lists them apart; else a code or title that says
    automatic), then the same code, then mpv's order. None where none matches."""
    if choice == 'off':
        return 'no'
    code, generated = choice
    subs = [t for t in tracks if t.get('type') == 'sub' and t.get('lang')]
    if exact:
        return next((t['id'] for t in subs if _code(t) == code.lower() and _generated(t) == generated), None)
    same = [t for t in subs if language_and_script(t['lang']) == language_and_script(code)]
    return min(same, key=lambda t: (own is not None and t['lang'] not in own, _generated(t),
                                    _code(t) != code.lower()))['id'] if same else None


# A script as YouTube and Windows name it where Qt's name differs ('Traditional Han').
SCRIPT_NAMES = {'Hant': 'Traditional', 'Hans': 'Simplified'}


def not_offered(tracks, code):
    """Captions in `code` that `tracks` do not offer, named as the local player names a language ('Chinese'), with
    the script where the video has that language in another one ('Chinese (Traditional)')."""
    name = language_name(code)
    wanted, script = language_and_script(code)
    other = any(lang == wanted and written != script for lang, written in
                (language_and_script(t['lang']) for t in tracks if t.get('type') == 'sub' and t.get('lang')))
    if not (other and script):
        return name
    return f'{name} ({SCRIPT_NAMES.get(script) or QLocale.scriptToString(QLocale.codeToScript(script))})'
