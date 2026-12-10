-- SPDX-License-Identifier: GPL-3.0-or-later
-- Copyright 2026 The Lux Acris authors
--
-- Gives every web address mpv opens the local player's yt-dlp options as the
-- file's own, before mpv's ytdl hook (on_load priority 10) reads them: the
-- addresses the player opens, and each entry mpv expands from a page's
-- playlist, which the player never loads itself (design 11.30). In the YouTube
-- player's window only the entries (entries: true): an address that window opens
-- has its own loadfile options.
--
-- luxacris.local_ytdlp keeps user-data/luxacris/ytdlp up to date: format (Quality's
-- ytdl-format), raw (the player's ytdl-raw-options), signed (the same with
-- Browser sign-in's --cookies-from-browser, '' while it is off) and sites
-- (Browser sign-in's listed hosts). An address uses signed only when its own
-- host is a listed site or under one, the rule of luxacris.ytdlp.site_of. Without
-- that state (no address opened yet) mpv's own options apply, which are the
-- player's too. The YouTube player's window (luxacris.player_source) sends the same
-- before each open, with entries, aid (its audio track: the format's) and subtitles
-- (sid and secondary-sid: none, until the window starts them).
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

local function host_of(url)
    local authority = url:match('^[hH][tT][tT][pP][sS]?://([^/?#]*)')
    if not authority then
        return nil
    end
    authority = authority:gsub('^.*@', '')
    local host
    if authority:sub(1, 1) == '[' then
        host = authority:match('^%[([^%]]*)%]')
    else
        host = (authority:gsub(':%d*$', ''))
    end
    if not host or host == '' then
        return nil
    end
    return (host:lower():gsub('%.$', ''))
end

local function listed(host, sites)
    for _, site in ipairs(sites or {}) do
        if host == site or (#host > #site + 1 and host:sub(-(#site + 1)) == '.' .. site) then
            return site
        end
    end
    return nil
end

local function playlist_path()
    -- the playlist an entry mpv expanded came from ('' for an address opened as it is)
    local pos = mp.get_property_number('playlist-playing-pos', -1)
    return pos >= 0 and mp.get_property('playlist/' .. pos .. '/playlist-path', '') or ''
end

mp.add_hook('on_load', 5, function()
    local url = mp.get_property('stream-open-filename', '')
    if not (url:find('^[hH][tT][tT][pP][sS]?://') or url:find('^ytdl://')) then
        return
    end
    -- Told to the player as it opens, between the file's start-file and its end-file in mpv's order: the
    -- player knows the address of a playlist entry mpv opens itself only from this (luxacris.local_ytdlp).
    mp.commandv('script-message', 'luxacris-opening', url)
    mp.set_property('playlist-start', 'auto')
    local from = playlist_path()
    if from:find('^[hH][tT][tT][pP][sS]?://') then
        mp.set_property('file-local-options/keep-open', 'always')
    end
    local state = mp.get_property_native('user-data/luxacris/ytdlp')
    if type(state) ~= 'table' or type(state.raw) ~= 'string' or type(state.format) ~= 'string' then
        return
    end
    if state.entries and from == '' then
        return
    end
    local raw = state.raw
    local host = host_of(url)
    if host and type(state.signed) == 'string' and state.signed ~= '' and listed(host, state.sites) then
        raw = state.signed
    end
    mp.set_property('file-local-options/ytdl-format', state.format)
    mp.set_property('file-local-options/ytdl-raw-options', raw)
    if type(state.aid) == 'string' then
        mp.set_property('file-local-options/aid', state.aid)
    end
    if type(state.subtitles) == 'table' then
        for _, key in ipairs({'sid', 'secondary-sid'}) do
            if type(state.subtitles[key]) == 'string' then
                mp.set_property('file-local-options/' .. key, state.subtitles[key])
            end
        end
    end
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
end)
