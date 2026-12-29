-- VLC 3.x extra interface for the single 30 s OsWiz playback fixture.
-- The launcher supplies a fresh private ASCII path and owns the outer timeout.
-- Keep play-and-exit off. Only quit after closing the telemetry stream.
local started = vlc.misc.mdate()
local output
local decoded, displayed, lost = 0, 0, 0

local function emit(line)
    assert(output:write(line, "\n"))
    assert(output:flush())
end

local function counts()
    return string.format(" decoded=%d displayed=%d lost=%d", decoded, displayed, lost)
end

local function probe()
    local path = os.getenv("OSWIZ_VLC_RESULT")
    assert(path and not path:find("[^ -~]") and
        (path:sub(1, 1) == "/" or path:match("^%a:[/\\]")))
    output = assert(io.open(path, "wb"))
    emit("READY")

    -- input.item() holds an input_item_t reference, so stats remain readable
    -- after VLC removes the input thread and computes its final statistics.
    local item, first
    local position = 0
    while vlc.misc.mdate() - started < 90000000 do
        item = item or vlc.input.item()
        if item then
            local input = vlc.object.input()
            if input then
                position = math.max(position, vlc.var.get(input, "position") or 0)
            end
            local stopped = not input and vlc.playlist.status() == "stopped"
            local s = item:stats()
            if s.decoded_video and s.displayed_pictures and s.lost_pictures then
                decoded, displayed, lost = s.decoded_video, s.displayed_pictures, s.lost_pictures
                -- Stats normally refresh every 250 ms. This marker observes
                -- the first positive counter, not a physical presentation time.
                if not first and displayed > 0 then
                    emit("FIRST" .. counts())
                    first = true
                end
            elseif stopped then
                return "FAIL reason=no_stats"
            end
            if stopped then
                if not first or decoded == 0 then return "FAIL reason=no_video" end
                -- Stopped alone can also mean an aborted or unreadable file.
                if position < 0.97 then return "FAIL reason=early_stop" end
                return "DONE"
            end
        end
        vlc.misc.mwait(vlc.misc.mdate() + 50000)
    end
    return "FAIL reason=timeout"
end

local ok, result = pcall(probe)
if output then
    local elapsed = math.floor((vlc.misc.mdate() - started) / 1000)
    pcall(emit, (ok and result or "FAIL reason=probe") .. counts() ..
        string.format(" elapsed_ms=%d", elapsed))
    output:close()
else
    vlc.msg.err("OsWiz playback result unavailable")
end
vlc.misc.quit()
