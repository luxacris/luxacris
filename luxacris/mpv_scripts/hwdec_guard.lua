-- SPDX-License-Identifier: GPL-3.0-or-later
-- Copyright 2026 The Lux Acris authors
--
-- Keeps Vulkan Video (hwdec vulkan / vulkan-copy) off for the codecs that
-- luxacris.gpu_api.VULKAN_VIDEO_OFF lists, passed as script-opts
-- luxacris_hwdec-off=<codec>+<codec>. For such a video the rest of the hwdec list
-- decodes ('no' when nothing is left), set file-local so the next video starts
-- with the full list again. The player names the reason
-- (gpu_api.vulkan_video_missing).
--
-- mpv runs on_preloaded after the file is opened and before it selects tracks
-- and creates decoders, so current-tracks is still empty there: the hook reads
-- the video track mpv is about to select from track-list and vid. A track
-- chosen later (or a guess that was wrong) is handled when
-- current-tracks/video/codec changes; mpv then reopens the decoder.

local options = {off = ''}
require('mp.options').read_options(options, 'luxacris_hwdec')

local off = {}
for codec in options.off:gmatch('[^+]+') do
    off[codec] = true
end

local function without_vulkan_video(list)
    local kept, dropped = {}, false
    for decoder in list:gmatch('[^,]+') do
        if decoder == 'vulkan' or decoder == 'vulkan-copy' then
            dropped = true
        else
            kept[#kept + 1] = decoder
        end
    end
    return dropped, (#kept > 0 and table.concat(kept, ',') or 'no')
end

-- The codec of the video track mpv selects (or is about to): the selected one,
-- else the one vid names, else the default-flagged one, else the first.
-- Cover art and still pictures are not decoded as video.
local function video_codec()
    local video = {}
    for _, track in ipairs(mp.get_property_native('track-list') or {}) do
        if track.type == 'video' and not track.albumart and not track.image then
            video[#video + 1] = track
        end
    end
    for _, track in ipairs(video) do
        if track.selected then
            return track.codec
        end
    end
    local vid = mp.get_property_native('vid')
    if type(vid) == 'number' then
        for _, track in ipairs(video) do
            if track.id == vid then
                return track.codec
            end
        end
        return nil
    end
    if vid == false or vid == 'no' then
        return nil
    end
    for _, track in ipairs(video) do
        if track.default then
            return track.codec
        end
    end
    return video[1] and video[1].codec
end

local function guard()
    local codec = video_codec()
    if not codec or not off[codec] then
        return
    end
    local dropped, rest = without_vulkan_video(mp.get_property('hwdec', ''))
    if dropped then
        mp.set_property('file-local-options/hwdec', rest)
        mp.msg.info('Vulkan Video is off for ' .. codec .. '; hwdec=' .. rest)
    end
end

mp.add_hook('on_preloaded', 50, guard)
mp.observe_property('current-tracks/video/codec', 'string', guard)
