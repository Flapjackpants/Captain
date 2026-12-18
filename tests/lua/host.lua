-- Test harness for scripts/Captain.lua: loads prefix before '-- ---- main'
-- and returns dispatch(method, params) without executing startup.

local M = {}

function M.load_dispatch(fake_resolve, script_path)
    local path = script_path or "scripts/Captain.lua"
    local f, err = io.open(path, "r")
    assert(f, "Could not open " .. tostring(path) .. ": " .. tostring(err))
    local src = f:read("*a")
    f:close()

    local marker = "-- ---- main"
    local idx = src:find(marker, 1, true)
    assert(idx, "Missing '-- ---- main' marker in " .. path)
    local prefix = src:sub(1, idx - 1) .. "\nreturn dispatch\n"

    _G.resolve = fake_resolve
    local chunk, load_err = loadstring(prefix, "@" .. path)
    assert(chunk, "Failed to load Captain.lua prefix: " .. tostring(load_err))
    local dispatch = chunk()
    assert(type(dispatch) == "function", "Expected dispatch function")
    return dispatch
end

return M
