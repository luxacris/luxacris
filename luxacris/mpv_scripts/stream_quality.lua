-- SPDX-License-Identifier: GPL-3.0-or-later
-- Copyright 2026 The Lux Acris authors
--
-- Quality for a DASH stream mpv opens itself (design 11.31): mpv lists each
-- video representation of the manifest as a track of its own (measured), and
-- plays the first one. Before tracks are selected (on_preloaded), this picks
-- the tallest up to the player's Quality, then the highest bitrate; none that
-- low: the lowest. Best (height 0) picks the tallest. The choice is the file's
-- own (file-local-options/vid), so the next file starts as before.
--
-- luxacris.local_addresses keeps user-data/luxacris/streams up to date: height
-- (Quality's height, 0 for Best). HLS needs no script: mpv's demuxer opens only
-- the variant hls-bitrate names, which the player passes with the loadfile.

mp.add_hook('on_preloaded', 50, function()
    local path = mp.get_property('path', '')
    if not path:find('^[hH][tT][tT][pP][sS]?://') or mp.get_property('file-format', '') ~= 'dash' then
        return
    end
    local state = mp.get_property_native('user-data/luxacris/streams')
    local cap = type(state) == 'table' and tonumber(state.height) or 0
    local best, lowest
    for _, track in ipairs(mp.get_property_native('track-list') or {}) do
        if track.type == 'video' and not track.external and not track.image then
            local candidate = {id = track.id, h = track['demux-h'] or 0,
                               rate = track['hls-bitrate'] or track['demux-bitrate'] or 0}
            if cap == 0 or (candidate.h > 0 and candidate.h <= cap) then
                if not best or candidate.h > best.h or (candidate.h == best.h and candidate.rate > best.rate) then
                    best = candidate
                end
            end
            if not lowest or candidate.h < lowest.h or (candidate.h == lowest.h and candidate.rate < lowest.rate) then
                lowest = candidate
            end
        end
    end
    local pick = best or lowest
    if pick then
        mp.set_property('file-local-options/vid', tostring(pick.id))
        mp.set_property_native('user-data/luxacris/stream-vid', {id = pick.id, height = pick.h, path = path})
    end
end)
