# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A stand-in for yt-dlp in tests/test_local_ytdlp_mpv.py: ``ytdlp_stub.py RECORD CLIP ARGS...``.

It appends ARGS (what mpv's hook passed) to RECORD as one JSON line and answers as yt-dlp would:
``--version`` prints a version; an address ending in ``v=private`` gets yt-dlp's private-video
error; one ending in ``list=pl`` gets a playlist of two entries (localhost and 127.0.0.1, on its
port), one ending in ``list=pf`` a playlist whose first entry is a private video; one ending in
``v=live`` a live video (``is_live``) of two HLS formats, as a site's live video is answered: CLIP
(320×180, chosen) and a taller one whose address is not served (``gone.m3u8`` beside it); any other
address gets the JSON of one video whose stream is CLIP. It never reaches the
network and reads nothing but its arguments.
"""
import json
import sys
from urllib.parse import urlsplit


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
    if url.endswith('list=pl'):
        # A playlist of two entries on this address's port: one at localhost, one at 127.0.0.1.
        port = urlsplit(url).port
        entries = [{'_type': 'url', 'id': f'e{n}', 'title': f'Entry {n}', 'url': f'http://{host}:{port}/watch?v=e{n}'}
                   for n, host in ((1, 'localhost'), (2, '127.0.0.1'))]
        print(json.dumps({'_type': 'playlist', 'id': 'pl', 'title': 'Stub playlist', 'extractor': 'generic',
                          'extractor_key': 'Generic', 'webpage_url': url, 'entries': entries}))
        return 0
    print(json.dumps({'id': 'stub', 'title': 'Stub clip', 'extractor': 'generic', 'extractor_key': 'Generic',
                      'webpage_url': url, 'url': clip, 'ext': 'mp4', 'protocol': 'http',
                      'duration': 6, 'vcodec': 'h264', 'acodec': 'none'}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
