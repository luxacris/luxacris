# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A stand-in for yt-dlp in tests/test_local_ytdlp_mpv.py: ``ytdlp_stub.py RECORD CLIP ARGS...``.

It appends ARGS (what mpv's hook passed) to RECORD as one JSON line and answers as yt-dlp would:
``--version`` prints a version; an address ending in ``v=private`` gets yt-dlp's private-video
error; one ending in ``list=pl`` gets a playlist of two entries (localhost and 127.0.0.1, on its
port), one ending in ``list=yt`` YouTube's playlist answer of two videos on youtube.com (ytEntryOne1, ytEntryTwo2,
each answered as a recorded video of CLIP), which mpv's hook starts at the video its address names (a video's address
in it only with --yes-playlist: the video otherwise), one ending in ``list=pf`` a
playlist whose first entry is a private video, one ending in ``list=pd`` a
YouTube playlist of two dubbed videos (dubbed_video); one ending in
``v=live`` a live video (``is_live``) of two HLS formats, as a site's live video is answered: CLIP
(320×180, chosen) and a taller one whose address is not served (``gone.m3u8`` beside it); one ending in
``v=dubbed`` and five more characters a video of two audio tracks (dubbed_video); any other address gets the
JSON of one video
whose stream is CLIP. It never reaches the network and reads nothing but its arguments.
"""
import json
import re
import sys
from urllib.parse import parse_qs, urlsplit


def main():
    record, clip, args = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(record, 'a', encoding='utf-8') as stream:
        stream.write(json.dumps(args) + '\n')
    if '--version' in args:
        print('2026.08.19')
        return 0
    url = args[-1] if args else ''
    if url.endswith('v=private'):
        sys.stderr.write("ERROR: [youtube] private: Private video. Sign in if you've been granted access to "
                         'this video\n')
        return 1
    if url.endswith('v=live'):
        # yt-dlp's answer for a live video: its HLS formats, lowest first, one chosen (requested_downloads); mpv's
        # hook opens them as the streams of one edl:// address, the highest first, and tags the video with is_live.
        live = {'format_id': 'hls-200', 'url': clip, 'manifest_url': clip, 'protocol': 'm3u8_native', 'ext': 'mp4',
                'vcodec': 'avc1.64000d', 'acodec': 'none', 'width': 320, 'height': 180, 'tbr': 200}
        other = clip.rsplit('/', 1)[0] + '/gone.m3u8'
        taller = {**live, 'format_id': 'hls-400', 'url': other, 'manifest_url': other, 'width': 640, 'height': 360,
                  'tbr': 400}
        print(json.dumps({'id': 'live', 'title': 'Stub live', 'extractor': 'generic', 'extractor_key': 'Generic',
                          'webpage_url': url, 'is_live': True, 'live_status': 'is_live', 'formats': [live, taller],
                          'requested_downloads': [live], **live}))
        return 0
    if url.endswith('list=pf'):
        port = urlsplit(url).port
        entries = [{'_type': 'url', 'id': name, 'title': title, 'url': f'http://127.0.0.1:{port}/watch?v={name}'}
                   for name, title in (('private', 'Entry 1'), ('e2', 'Entry 2'))]
        print(json.dumps({'_type': 'playlist', 'id': 'pf', 'title': 'Stub playlist', 'extractor': 'generic',
                          'extractor_key': 'Generic', 'webpage_url': url, 'entries': entries}))
        return 0
    if url.endswith('list=pd'):
        entries = [{'_type': 'url', 'id': video, 'title': title, 'url': f'https://www.youtube.com/watch?v={video}'}
                   for video, title in (('dubbedEntr1', 'Dub 1'), ('dubbedEntr2', 'Dub 2'))]
        print(json.dumps({'_type': 'playlist', 'id': 'pd', 'title': 'Stub dubs', 'extractor': 'youtube:tab',
                          'extractor_key': 'YoutubeTab', 'webpage_url': url, 'entries': entries}))
        return 0
    if url.endswith('list=pl'):
        # A playlist of two entries on this address's port: one at localhost, one at 127.0.0.1.
        port = urlsplit(url).port
        entries = [{'_type': 'url', 'id': f'e{n}', 'title': f'Entry {n}', 'url': f'http://{host}:{port}/watch?v=e{n}'}
                   for n, host in ((1, 'localhost'), (2, '127.0.0.1'))]
        print(json.dumps({'_type': 'playlist', 'id': 'pl', 'title': 'Stub playlist', 'extractor': 'generic',
                          'extractor_key': 'Generic', 'webpage_url': url, 'entries': entries}))
        return 0
    if url.endswith('list=yt') and ('v' not in parse_qs(urlsplit(url).query) or '--yes-playlist' in args):
        entries = [{'_type': 'url', 'id': video, 'title': f'Entry {n}', 'url': f'https://www.youtube.com/watch?v={video}'}
                   for n, video in ((1, 'ytEntryOne1'), (2, 'ytEntryTwo2'))]
        print(json.dumps({'_type': 'playlist', 'id': 'yt', 'title': 'Stub list', 'extractor': 'youtube:tab',
                          'extractor_key': 'YoutubeTab', 'webpage_url': url, 'entries': entries}))
        return 0
    if re.search(r'v=ytEntry\w{4}$', url):
        print(json.dumps({'id': url.rsplit('v=', 1)[1], 'title': 'Stub entry', 'extractor': 'youtube',
                          'extractor_key': 'Youtube', 'webpage_url': url, 'url': clip, 'ext': 'mp4', 'protocol': 'http',
                          'duration': 8, 'vcodec': 'h264', 'acodec': 'none', 'live_status': 'not_live'}))
        return 0
    if re.search(r'v=dubbed[\w-]{5}$', url):
        print(json.dumps(dubbed_video(url, clip, args)))
        return 0
    print(json.dumps({'id': 'stub', 'title': 'Stub clip', 'extractor': 'generic', 'extractor_key': 'Generic',
                      'webpage_url': url, 'url': clip, 'ext': 'mp4', 'protocol': 'http',
                      'duration': 6, 'vcodec': 'h264', 'acodec': 'none'}))
    return 0


def dubbed_video(url, clip, args):
    """yt-dlp's answer for a video with two audio tracks, as it lists YouTube's: the picture alone (CLIP), and
    each track's sound alone, named by its language (en.m4a beside CLIP: English, the original and YouTube's
    default; de.m4a: a German dub); the formats asked for (requested_formats) as yt-dlp picks them for the
    YouTube player's ytdl-format: the track it names (bestaudio[language=…]), else the original."""
    base = clip.rsplit('/', 1)[0]
    video = {'format_id': '134', 'format': '134 - 320x180 (180p)', 'url': clip, 'protocol': 'http', 'ext': 'mp4',
             'vcodec': 'avc1.64000d', 'acodec': 'none', 'width': 320, 'height': 180, 'fps': 24}
    audio = [{'format_id': f'140-{n}', 'format': f'140-{n} - audio only ({note})', 'format_note': note,
              'url': f'{base}/{code}.m4a', 'protocol': 'http', 'ext': 'm4a', 'vcodec': 'none', 'acodec': 'mp4a.40.2',
              'asr': 48000, 'audio_channels': 2, 'abr': 128, 'language': code, 'language_preference': preference}
             for n, (code, note, preference) in enumerate((('de', 'German, medium', -1),
                                                           ('en', 'English original (default), medium', 10)))]
    asked = args[args.index('--format') + 1] if '--format' in args else ''
    wanted = re.search(r'bestaudio\[language=([\w-]+)\]', asked)
    chosen = next((a for a in audio if wanted and a['language'] == wanted[1]), audio[-1])
    return {'id': url.rsplit('v=', 1)[1], 'title': 'Stub dub', 'extractor': 'youtube', 'extractor_key': 'Youtube',
            'webpage_url': url, 'duration': 6, 'formats': [video, *audio], 'requested_formats': [video, chosen],
            'format_id': f"134+{chosen['format_id']}"}


if __name__ == '__main__':
    sys.exit(main())
