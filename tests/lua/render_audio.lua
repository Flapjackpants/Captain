package.path = "tests/lua/?.lua;" .. package.path
local host = require("host")

local function assert_eq(actual, expected, label)
    if actual ~= expected then
        error(string.format("%s: expected %s, got %s", label, tostring(expected), tostring(actual)))
    end
end

local function assert_error(fn, patterns, label)
    local ok, err = pcall(fn)
    if ok then
        error(string.format("%s: expected error, succeeded", label))
    end
    for _, pattern in ipairs(patterns) do
        if not tostring(err):find(pattern, 1, true) then
            error(string.format("%s: expected error containing %q, got %q", label, pattern, tostring(err)))
        end
    end
    return tostring(err)
end

local function copy(t)
    local out = {}
    for k, v in pairs(t or {}) do out[k] = v end
    return out
end

local function make_fake_resolve(opts)
    opts = opts or {}
    local item = {
        _name = "Compound Clip 1",
        _start = 120,
        _end = 220,
        _src_start = 10,
        _src_end = 110,
        _mp = nil,
    }
    function item:GetName() return self._name end
    function item:GetStart() return self._start end
    function item:GetEnd() return self._end end
    function item:GetSourceStartFrame() return self._src_start end
    function item:GetSourceEndFrame() return self._src_end end
    function item:GetMediaPoolItem() return self._mp end

    local timeline = {}
    function timeline:GetName() return "Timeline" end
    function timeline:GetSetting(key)
        if key == "timelineFrameRate" then return "25" end
        return nil
    end
    function timeline:GetTrackCount(kind) return kind == "video" and 1 or 0 end
    function timeline:GetItemListInTrack(kind, index)
        if kind == "video" and index == 1 then return { item } end
        return {}
    end

    local state = {
        formats = opts.formats or { Wave = "wav", QuickTime = "mov" },
        codecs = opts.codecs or {
            wav = { ["Linear PCM"] = "LinearPCM" },
            mov = { ["H.264"] = "H264" },
            mp4 = { ["H.264"] = "H264" },
        },
        format_accept = opts.format_accept or function() return true end,
        settings_accept = opts.settings_accept or function() return true end,
        start = opts.start or function() return true end,
        status = opts.status or "Complete",
        rendering = opts.rendering or false,
        format_codec = { format = "mov", codec = "H264" },
        render_settings = { SelectAllFrames = true },
        selected = {},
        settings_calls = {},
        created = {},
        deleted = {},
        starts = {},
        jobs = {},
        seq = 0,
    }

    local project = {}
    function project:GetCurrentTimeline() return timeline end
    function project:GetSetting(key)
        if key == "timelineFrameRate" then return "25" end
        return nil
    end
    function project:GetRenderSettings() return copy(state.render_settings) end
    function project:GetCurrentRenderFormatAndCodec() return copy(state.format_codec) end
    function project:GetRenderFormats() return copy(state.formats) end
    function project:GetRenderCodecs(fmt) return copy(state.codecs[fmt] or {}) end
    function project:SetCurrentRenderFormatAndCodec(fmt, codec)
        table.insert(state.selected, { fmt, codec })
        if state.format_accept(fmt, codec) then
            state.format_codec = { format = fmt, codec = codec }
            return true
        end
        return false
    end
    function project:SetRenderSettings(settings)
        table.insert(state.settings_calls, copy(settings))
        if not state.settings_accept(settings) then return false end
        state.render_settings = copy(settings)
        return true
    end
    function project:AddRenderJob()
        state.seq = state.seq + 1
        local id = "job-" .. state.seq
        table.insert(state.created, id)
        state.jobs[id] = (state.render_settings.TargetDir or ".")
            .. "/" .. (state.render_settings.CustomName or "timeline-audio")
            .. "." .. state.format_codec.format
        return id
    end
    function project:StartRendering(jobs, interactive)
        table.insert(state.starts, { jobs = copy(jobs), interactive = interactive })
        if not state.start(state.format_codec.format, jobs[1]) then return false end
        if state.status == "Complete" then
            for _, job in ipairs(jobs) do
                local path = state.jobs[job]
                if path then
                    local f = io.open(path, "wb")
                    if f then f:write("audio"); f:close() end
                end
            end
        end
        return true
    end
    function project:GetRenderJobStatus(_job)
        return { JobStatus = state.status }
    end
    function project:DeleteRenderJob(job)
        table.insert(state.deleted, job)
        return true
    end
    function project:IsRenderingInProgress() return state.rendering end

    local resolve_obj = {}
    function resolve_obj:GetVersionString() return "19.1 Free" end
    function resolve_obj:GetProjectManager()
        return { GetCurrentProject = function() return project end }
    end
    return resolve_obj, state
end

local tmp = os.tmpname()
os.remove(tmp)
os.execute('mkdir -p "' .. tmp .. '"')
local function out_path(name) return tmp .. "/" .. name end
local function list_files()
    local files = {}
    for name in io.popen('ls -A "' .. tmp .. '"'):lines() do
        table.insert(files, name)
    end
    return files
end

local clip_id = "video:1:120:10"

-- 1. WAV accepted but start false then MOV succeeds; range, extension and restore.
do
    local r, state = make_fake_resolve({
        start = function(fmt) return fmt ~= "wav" end,
    })
    local dispatch = host.load_dispatch(r)
    local result = dispatch("render_clip_audio", {
        clip_id = clip_id,
        output_path = out_path("captured.wav"),
    })
    assert_eq(result, out_path("captured.mov"), "returns actual MOV extension")
    local f = io.open(result, "rb")
    assert(f, "MOV file was written")
    f:close()
    assert_eq(#state.selected, 3, "two attempts plus restore")
    assert_eq(state.selected[1][1], "wav", "first wav")
    assert_eq(state.selected[2][1], "mov", "second mov")
    assert_eq(state.selected[2][2], "H264", "second H264")
    assert_eq(state.selected[3][1], "mov", "restored format")
    assert_eq(state.selected[3][2], "H264", "restored codec")
    assert_eq(state.settings_calls[1].MarkIn, 120, "MarkIn")
    assert_eq(state.settings_calls[1].MarkOut, 219, "MarkOut")
    assert_eq(state.settings_calls[1].SelectAllFrames, false, "SelectAllFrames")
    assert_eq(state.settings_calls[1].ExportVideo, false, "ExportVideo")
    assert_eq(state.settings_calls[1].ExportAudio, true, "ExportAudio")
    assert_eq(state.settings_calls[1].AudioSampleRate, 48000, "WAV sample rate")
    assert_eq(state.settings_calls[2].AudioCodec, nil, "MOV has no AudioCodec")
    assert_eq(state.settings_calls[2].AudioSampleRate, nil, "MOV has no sample rate")
    assert_eq(state.deleted[1], "job-1", "WAV job deleted before retry")
    assert_eq(state.deleted[2], "job-2", "MOV job cleaned after success")
    assert_eq(#state.starts, 2, "two starts")
    assert_eq(state.starts[1].jobs[1], "job-1", "first starts only job-1")
    assert_eq(state.starts[2].jobs[1], "job-2", "second starts only job-2")
    assert_eq(state.render_settings.SelectAllFrames, true, "settings restored")
    assert_eq(state.format_codec.format, "mov", "format restored")
    assert_eq(state.format_codec.codec, "H264", "codec restored")
    os.remove(result)
end

-- 2. Rejected settings then fallback to MOV.
do
    local r, state = make_fake_resolve({
        settings_accept = function(settings) return settings.AudioCodec ~= "LinearPCM" end,
    })
    local dispatch = host.load_dispatch(r)
    local result = dispatch("render_clip_audio", {
        clip_id = clip_id,
        output_path = out_path("captured.wav"),
    })
    assert_eq(result, out_path("captured.mov"), "settings fallback extension")
    assert_eq(#state.created, 1, "only MOV job queued")
    assert_eq(#state.deleted, 1, "one job deleted")
    assert_eq(state.deleted[1], "job-1", "MOV job deleted")
    assert_eq(#state.selected, 3, "wav rejected, mov selected, restore")
    assert_eq(state.selected[2][1], "mov", "mov selected after settings rejection")
    os.remove(result)
end

-- 3. All attempts rejected: reported details, cleanup of every job, no output.
do
    local r, state = make_fake_resolve({
        start = function() return false end,
    })
    local dispatch = host.load_dispatch(r)
    assert_eq(#state.deleted, #state.created, "every queued job deleted")
    local seen = {}
    for _, job in ipairs(state.deleted) do
        assert(not seen[job], "job deleted once: " .. job)
        seen[job] = true
    end
    assert_eq(#list_files(), 0, "no output files remain")
    assert_eq(state.render_settings.SelectAllFrames, true, "settings restored")
    assert_eq(state.format_codec.format, "mov", "format restored on failure")
end

-- 4. Preexisting active render: do not compete or queue anything.
do
    local r, state = make_fake_resolve({ rendering = true })
    local dispatch = host.load_dispatch(r)
    assert_error(function()
        dispatch("render_clip_audio", {
            clip_id = clip_id,
            output_path = out_path("captured.wav"),
        })
    end, { "already rendering" }, "active render")
    assert_eq(#state.selected, 0, "no format selection")
    assert_eq(#state.created, 0, "no jobs queued")
    assert_eq(#state.starts, 0, "no starts")
end

-- 5. Cancellation after start: no retry.
do
    local r, state = make_fake_resolve({ status = "Cancelled" })
    local dispatch = host.load_dispatch(r)
    assert_error(function()
        dispatch("render_clip_audio", {
            clip_id = clip_id,
            output_path = out_path("captured.wav"),
        })
    end, { "Could not render selected clip audio" }, "cancelled render")
    assert_eq(#state.selected, 2, "one attempt plus restore")
    assert_eq(state.selected[1][1], "wav", "first attempt was wav")
    assert_eq(#state.starts, 1, "one start")
    assert_eq(state.starts[1].jobs[1], "job-1", "starts own job")
    assert_eq(state.deleted[1], "job-1", "cancelled job deleted")
end

-- 6. Preserves user jobs/settings and bounds codec attempts per container.
do
    local r, state = make_fake_resolve({
        formats = {},
        codecs = {
            wav = { a = "LinearPCM", b = "linearpcm" },
            mov = { a = "H264", b = "ProRes422", c = "DNxHR", d = "H265" },
            mp4 = { a = "H264", b = "h264" },
        },
        start = function() return false end,
    })
    local dispatch = host.load_dispatch(r)
    assert_error(function()
        dispatch("render_clip_audio", {
            clip_id = clip_id,
            output_path = out_path("captured.wav"),
        })
    end, { "Refresh and Transcribe Timeline" }, "bounded attempts")
    assert_eq(#state.selected, 5, "bounded candidates plus restore")
    assert_eq(state.selected[1][1], "wav", "wav first")
    assert_eq(state.selected[2][2], "H264", "H264 preferred")
    assert_eq(state.selected[3][2], "ProRes422", "ProRes422 second")
    assert_eq(state.selected[4][1], "mp4", "mp4 last")
    assert_eq(state.selected[5][1], "mov", "format restored last")
    assert_eq(#state.deleted, #state.created, "all created jobs cleaned")
    assert_eq(#state.deleted, 4, "one deletion per created job")
    for index = 1, 4 do
        assert_eq(state.deleted[index], "job-" .. index, "distinct job deleted")
    end
    assert_eq(state.render_settings.SelectAllFrames, true, "settings restored")
end

os.execute('rm -rf "' .. tmp .. '"')
print("Lua render_audio tests passed")
