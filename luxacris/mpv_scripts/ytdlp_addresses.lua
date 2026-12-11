-- SPDX-License-Identifier: GPL-3.0-or-later
-- Copyright 2026 The Lux Acris authors
--
-- Gives each entry mpv expands from a web page's playlist, which the player never
-- loads itself (design 11.30), its player's yt-dlp options as the file's own, before
-- mpv's ytdl hook (on_load priority 10) reads them; an address the player opens
-- has its own loadfile options, and mpv's own (the player's too).
--
-- The player decides each entry's options as the entry starts (its sign-in among
-- them: luxacris.page_playlist, PagePlaylistFeature), so the entry's load waits:
-- this script asks (luxacris-entry: a request number, which tells repeated
-- addresses apart, the entry's id in mpv's playlist and its address) and applies
-- only the answer to that request (luxacris-entry-options: the number, and the
-- options and yt-dlp's path as JSON), then tells the player it did
-- (luxacris-entry-applied). An empty answer (the entry's load gave way to another)
-- or none in time releases the load, and the entry fails, saying why.
--
-- An entry of a web page's playlist is kept open at its end (keep-open=always): the player's Up next decides
-- what plays next (luxacris.page_playlist, player_next), whichever player and whatever state.
--
-- mpv's ytdl hook starts a playlist listed for a video in it (YouTube's watch?v=…&list=…) at that video
-- (playlist-start) and leaves the option set: each address starts from mpv's default, so a playlist opened
-- after it starts at its first entry unless the hook names another.
--
-- user-data/luxacris/ytdlp-resume ({entry, start, format}): the playlist entry the
-- player opens again (another Quality, a sign-in), where, and with which format
-- when the window gives one; that entry starts there, and the script deletes it
-- at the next address it reads it for. {video, start}: the entry whose address names
-- that video (v=) starts there, the start of an address that named it with its
-- playlist (YouTube's watch?v=…&list=…), which mpv's expanded entries never inherit.

local utils = require 'mp.utils'

-- A player answers at once (milliseconds); one that has not answered by then is not answering.
local ANSWER_WAIT = 15

local function playlist_path()
    -- the playlist an entry mpv expanded came from ('' for an address opened as it is)
    local pos = mp.get_property_number('playlist-playing-pos', -1)
    return pos >= 0 and mp.get_property('playlist/' .. pos .. '/playlist-path', '') or ''
end

local asked = 0         -- the requests made
local waiting = nil     -- the entry whose options the player decides: {hook, request, url, timer}

local function resume_at(url)
    local resume = mp.get_property_native('user-data/luxacris/ytdlp-resume')
    if type(resume) == 'table' then
        local pos = mp.get_property_number('playlist-playing-pos', -1)
        local entry = pos >= 0 and mp.get_property_number('playlist/' .. pos .. '/id', -1)
        local video = url:match('[?&]v=([%w_-]+)')
        if entry == tonumber(resume.entry) or (video and video == resume.video) then
            mp.set_property('file-local-options/start', tostring(tonumber(resume.start) or 0))
            if type(resume.format) == 'string' then
                mp.set_property('file-local-options/ytdl-format', resume.format)
            end
        end
        mp.del_property('user-data/luxacris/ytdlp-resume')     -- once
    end
end

local function finish(entry, answer)
    waiting = nil
    entry.timer:kill()
    if type(answer) == 'table' and type(answer.options) == 'table' then
        if type(answer.path) == 'string' then
            mp.commandv('change-list', 'script-opts', 'append', 'ytdl_hook-ytdl_path=' .. answer.path)
        end
        for name, value in pairs(answer.options) do
            mp.set_property('file-local-options/' .. name, value)
        end
        resume_at(entry.url)
        mp.commandv('script-message', 'luxacris-entry-applied', tostring(entry.request))
    else
        -- no options of its own: it does not open with another load's, nor with mpv's
        mp.msg.error('The player gave this playlist entry no options, so it did not open.')
        mp.set_property('stream-open-filename', 'luxacris-unanswered://')
    end
    entry.hook:cont()
end

mp.register_script_message('luxacris-entry-options', function(request, answer)
    local entry = waiting
    if entry ~= nil and tostring(entry.request) == request then
        finish(entry, answer ~= '' and utils.parse_json(answer) or nil)
    end
end)

mp.add_hook('on_load', 5, function(hook)
    local url = mp.get_property('stream-open-filename', '')
    if not (url:find('^[hH][tT][tT][pP][sS]?://') or url:find('^ytdl://')) then
        return
    end
    mp.set_property('playlist-start', 'auto')
    local from = playlist_path()
    if from == '' then
        return
    end
    if from:find('^[hH][tT][tT][pP][sS]?://') then
        mp.set_property('file-local-options/keep-open', 'always')
    end
    local pos = mp.get_property_number('playlist-playing-pos', -1)
    local id = pos >= 0 and mp.get_property_number('playlist/' .. pos .. '/id', -1) or -1
    asked = asked + 1
    local entry = {hook = hook, request = asked, url = url}
    entry.timer = mp.add_timeout(ANSWER_WAIT, function()
        if waiting == entry then
            finish(entry, nil)
        end
    end)
    waiting = entry
    hook:defer()
    mp.commandv('script-message', 'luxacris-entry', tostring(asked), tostring(id), url)
end)
