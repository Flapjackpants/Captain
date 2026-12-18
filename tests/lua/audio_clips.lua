package.path = "tests/lua/?.lua;" .. package.path
local host = require("host")

local function assert_eq(actual, expected, label)
    if actual ~= expected then
        error(string.format("%s: expected %s, got %s", label, tostring(expected), tostring(actual)))
    end
end

local function assert_error(fn, pattern, label)
    local ok, err = pcall(fn)
    if ok then
        error(string.format("%s: expected error matching %q, succeeded", label, pattern))
    end
    if pattern and not tostring(err):find(pattern, 1, true) then
        error(string.format("%s: expected error containing %q, got %q", label, pattern, tostring(err)))
    end
end

local function make_item(opts)
    local item = {
        _name = opts.name or "Clip",
        _start = opts.start or 0,
        _end = opts.stop or 100,
        _src_start = opts.src_start or 0,
        _src_end = opts.src_end or 100,
        _track_type = opts.track_type or "audio",
        _track_index = opts.track_index or 1,
        _mp = opts.mp,
        _props = {},
    }
    function item:GetName() return self._name end
    function item:GetStart() return self._start end
    function item:GetEnd() return self._end end
    function item:GetSourceStartFrame() return self._src_start end
    function item:GetSourceEndFrame() return self._src_end end
    function item:GetMediaPoolItem() return self._mp end
    function item:GetTrackTypeAndIndex() return { self._track_type, self._track_index } end
    function item:SetProperty(k, v) self._props[k] = v; return true end
    function item:GetProperty(k) return self._props[k] end
    function item:GetFusionCompCount() return 0 end
    return item
end

local function make_fake_resolve(opts)
    opts = opts or {}
    local video_tracks = opts.video_tracks or {}
    local audio_tracks = opts.audio_tracks or {}
    local settings = opts.settings or {
        timelineFrameRate = "24",
        timelineResolutionWidth = "1920",
        timelineResolutionHeight = "1080",
    }
    local state = {
        tc = opts.tc or "00:00:00:00",
        start_frame = opts.start_frame,
        start_tc = opts.start_tc,
        current_video_item = opts.current_video_item,
        append_requests = {},
    }

    local template_mp = {
        GetName = function() return "Fusion Title" end,
        GetClipProperty = function(_, key)
            if key == "Type" then return "Fusion Title" end
            if key == "Clip Name" then return "Fusion Title" end
            return ""
        end,
    }
    local captain_folder = {
        GetName = function() return "Captain" end,
        GetClipList = function() return { template_mp } end,
        GetSubFolderList = function() return {} end,
    }
    local root_folder = {
        GetName = function() return "Master" end,
        GetClipList = function() return {} end,
        GetSubFolderList = function() return { captain_folder } end,
    }

    local timeline = {}
    function timeline:GetName() return opts.timeline_name or "Audio Timeline" end
    function timeline:GetSetting(k) return settings[k] end
    function timeline:GetCurrentTimecode() return state.tc end
    function timeline:GetStartFrame() return state.start_frame end
    function timeline:GetStartTimecode() return state.start_tc end
    function timeline:GetCurrentVideoItem() return state.current_video_item end
    function timeline:GetTrackCount(kind)
        if kind == "video" then return #video_tracks end
        if kind == "audio" then return #audio_tracks end
        return 0
    end
    function timeline:GetItemListInTrack(kind, idx)
        if kind == "video" then return video_tracks[idx] or {} end
        if kind == "audio" then return audio_tracks[idx] or {} end
        return {}
    end
    function timeline:AddTrack(kind)
        if kind == "video" then
            video_tracks[#video_tracks + 1] = {}
            return true
        end
        return false
    end

    local media_pool = {}
    function media_pool:GetRootFolder() return root_folder end
    function media_pool:AppendToTimeline(entries)
        local placed = {}
        for _, entry in ipairs(entries) do
            state.append_requests[#state.append_requests + 1] = entry
            local item = make_item({
                name = "Caption",
                start = entry.recordFrame,
                stop = entry.recordFrame + entry.endFrame,
                track_type = "video",
                track_index = entry.trackIndex,
            })
            local track = video_tracks[entry.trackIndex]
            if not track then
                track = {}
                video_tracks[entry.trackIndex] = track
            end
            track[#track + 1] = item
            placed[#placed + 1] = item
        end
        return placed
    end

    local project = {}
    function project:GetCurrentTimeline() return timeline end
    function project:GetMediaPool() return media_pool end
    function project:GetSetting(k) return settings[k] end

    local resolve_obj = {}
    function resolve_obj:GetVersionString() return "19.1 Free" end
    function resolve_obj:GetProjectManager()
        return { GetCurrentProject = function() return project end }
    end

    return resolve_obj, state, video_tracks
end

-- 1. timeline_info: 01:00:00:00 origin, zero start_frame, fallback when origin nil
do
    local r, state = make_fake_resolve({
        start_frame = 86400,
        start_tc = "01:00:00:00",
        tc = "01:00:02:12",
    })
    local dispatch = host.load_dispatch(r)
    local info = dispatch("timeline_info", {})
    assert_eq(info.playhead_frame, 86460, "01:00:00:00 origin frame")
    assert_eq(info.playhead_timecode, "01:00:02:12", "01:00:00:00 tc")
    assert_eq(info.width, 1920, "width")
    assert_eq(info.height, 1080, "height")

    state.start_frame = 0
    info = dispatch("timeline_info", {})
    assert_eq(info.playhead_frame, 60, "zero start_frame offset")

    state.start_frame = nil
    state.start_tc = nil
    info = dispatch("timeline_info", {})
    assert_eq(info.playhead_frame, 86460, "fallback without origin")
end

-- 2. Drop-frame 29.97 and 59.94 + tenth-minute exception + malformed TC
do
    local r, state = make_fake_resolve({
        settings = { timelineFrameRate = "29.97", timelineResolutionWidth = "1920", timelineResolutionHeight = "1080" },
        tc = "00:01:00;02",
    })
    local dispatch = host.load_dispatch(r)
    assert_eq(dispatch("timeline_info", {}).playhead_frame, 1800, "29.97 DF 00:01:00;02")

    state.tc = "00:10:00;00"
    assert_eq(dispatch("timeline_info", {}).playhead_frame, 17982, "29.97 DF tenth-minute")

    state.tc = "01:00:00;00"
    assert_eq(dispatch("timeline_info", {}).playhead_frame, 107892, "29.97 DF 1 hour")

    state.tc = "00:01:00;00"
    assert_eq(dispatch("timeline_info", {}).playhead_frame, 0, "29.97 DF invalid dropped frame graceful")

    state.tc = "bad-tc"
    assert_eq(dispatch("timeline_info", {}).playhead_frame, 0, "malformed TC graceful")
end

do
    local r, state = make_fake_resolve({
        settings = { timelineFrameRate = "59.94", timelineResolutionWidth = "1920", timelineResolutionHeight = "1080" },
        tc = "00:01:00;04",
    })
    local dispatch = host.load_dispatch(r)
    assert_eq(dispatch("timeline_info", {}).playhead_frame, 3600, "59.94 DF 00:01:00;04")
    state.tc = "00:10:00;00"
    assert_eq(dispatch("timeline_info", {}).playhead_frame, 35964, "59.94 DF tenth-minute")
end

-- 3. clip_under_playhead: audio selection, bounds, gap, overlap, video priority, invalid TC, and create_captions
do
    local a1_first = make_item({ name = "Intro.m4a", track_type = "audio", track_index = 1, start = 86400, stop = 86500 })
    local a2_second = make_item({ name = "Voice.m4a", track_type = "audio", track_index = 2, start = 86550, stop = 86700 })
    local a1_overlap = make_item({ name = "OverlapA1.m4a", track_type = "audio", track_index = 1, start = 86600, stop = 86700 })
    local v1_item = make_item({ name = "Cam.mov", track_type = "video", track_index = 1, start = 86400, stop = 86500 })

    local r, state, video_tracks = make_fake_resolve({
        start_frame = 86400,
        start_tc = "01:00:00:00",
        tc = "01:00:00:00",
        audio_tracks = { { a1_first, a1_overlap }, { a2_second } },
    })
    local dispatch = host.load_dispatch(r)

    -- Start boundary: included
    local clip = dispatch("clip_under_playhead", {})
    assert_eq(clip.clip_id, "audio:1:86400:0", "start boundary audio clip")

    -- End boundary (frame 86500): excluded -> gap error
    state.tc = "01:00:04:04" -- 86400 + 100
    assert_error(function() dispatch("clip_under_playhead", {}) end, "No video or audio clip", "end boundary gap")

    -- Single audio clip on A2 at frame 86560 -> select and caption on V1 (no video tracks yet)
    state.tc = "01:00:06:16" -- 86400 + 160
    local a2_clip = dispatch("clip_under_playhead", {})
    assert_eq(a2_clip.clip_id, "audio:2:86550:0", "single audio clip on A2")

    local count = dispatch("create_captions", {
        clip_id = a2_clip.clip_id,
        captions = { { text = "Hello Lua", start_frame = 86550, end_frame = 86580, write_on_end_frame = 86550 } },
        settings = { write_on = false },
    })
    assert_eq(count, 1, "created 1 caption on V1")
    assert_eq(#video_tracks, 1, "V1 created")
    assert_eq(state.append_requests[1].trackIndex, 1, "targets V1 not A2")

    -- Occupied V1 -> adds V2
    local count2 = dispatch("create_captions", {
        clip_id = a2_clip.clip_id,
        captions = { { text = "Second", start_frame = 86550, end_frame = 86580, write_on_end_frame = 86550 } },
        settings = { write_on = false },
    })
    assert_eq(count2, 1, "created 1 caption on V2")
    assert_eq(#video_tracks, 2, "V2 created")
    assert_eq(state.append_requests[2].trackIndex, 2, "targets V2 when V1 occupied")

    -- Overlapping audio at frame 86620 -> dropdown error
    state.tc = "01:00:09:04" -- 86400 + 220
    assert_error(function() dispatch("clip_under_playhead", {}) end, "dropdown", "overlapping audio")

    -- Invalid TC -> must not silently become frame 0
    state.tc = "not-a-tc"
    assert_error(function() dispatch("clip_under_playhead", {}) end, "timecode", "invalid TC error")

    -- Video priority over audio
    state.tc = "01:00:00:00"
    state.current_video_item = v1_item
    video_tracks[1] = { v1_item }
    local vclip = dispatch("clip_under_playhead", {})
    assert_eq(vclip.track_type, "video", "video priority")

    -- Rejections in create_captions
    assert_error(function()
        dispatch("create_captions", { clip_id = "audio:9:0:0", captions = { { text = "x", start_frame = 0, end_frame = 10 } } })
    end, "Unknown clip", "unknown clip id")
    assert_error(function()
        dispatch("create_captions", { clip_id = a2_clip.clip_id, captions = {} })
    end, "no caption segments", "empty segments")
end

print("Lua audio_clips tests passed")
