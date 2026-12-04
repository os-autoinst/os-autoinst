-- Copyright SUSE LLC
-- SPDX-License-Identifier: GPL-2.0-or-later
-- Generated shim: every testapi call is marshalled to the Python host over stdout/stdin.

local os_autoinst = {}

local function quote(value)
    local text = tostring(value)
    text = text:gsub("\\", "\\\\"):gsub('"', '\\"'):gsub("\n", "\\n"):gsub("\r", "\\r"):gsub("\t", "\\t")
    return '"' .. text .. '"'
end

local function encode(value)
    local kind = type(value)
    if kind == "string" then
        return quote(value)
    end
    if kind == "number" or kind == "boolean" then
        return tostring(value)
    end
    if kind ~= "table" then
        return "null"
    end
    local max_index, is_array = 0, true
    for key in pairs(value) do
        if type(key) ~= "number" or key < 1 or key % 1 ~= 0 then
            is_array = false
            break
        end
        if key > max_index then
            max_index = key
        end
    end
    local parts = {}
    if is_array then
        for index = 1, max_index do
            parts[index] = encode(value[index])
        end
        return "[" .. table.concat(parts, ",") .. "]"
    end
    for key, item in pairs(value) do
        parts[#parts + 1] = quote(tostring(key)) .. ":" .. encode(item)
    end
    table.sort(parts)
    return "{" .. table.concat(parts, ",") .. "}"
end

local function decode_ret(line)
    local value = line:match('"ret":%s*(.-)%s*}%s*$')
    if value == nil or value == "null" then
        return nil
    end
    if value == "true" then
        return true
    end
    if value == "false" then
        return false
    end
    local text = value:match('^"(.*)"$')
    if text ~= nil then
        return (text:gsub("\\n", "\n"):gsub("\\r", "\r"):gsub("\\t", "\t"):gsub('\\"', '"'):gsub("\\\\", "\\"))
    end
    return tonumber(value)
end

function os_autoinst.rpc_call(func_name, args)
    local encoded = {}
    for index, value in ipairs(args or {}) do
        encoded[index] = encode(value)
    end
    io.stdout:write('RPC:{"func":' .. quote(func_name) .. ',"args":[' .. table.concat(encoded, ",") .. ']}\n')
    io.stdout:flush()
    local response = io.stdin:read("*l")
    if response == nil then
        error("os_autoinst: host disconnected")
    end
    return decode_ret(response)
end

for _, name in ipairs({
    "get_var", "get_required_var", "check_var", "set_var", "get_var_array", "check_var_array",
    "autoinst_url", "diag", "record_info", "record_soft_failure", "force_soft_failure",
    "assert_screen", "check_screen", "assert_and_click", "assert_and_dclick", "click_lastmatch",
    "match_has_tag", "send_key", "type_string", "type_password", "enter_cmd",
    "script_run", "assert_script_run", "script_sudo", "assert_script_sudo",
    "background_script_run", "script_output", "validate_script_output", "wait_serial",
    "select_console", "current_console", "mouse_hide", "mouse_set", "mouse_click", "mouse_dclick",
}) do
    os_autoinst[name] = function(...)
        return os_autoinst.rpc_call(name, { ... })
    end
    _G[name] = os_autoinst[name]
end

local function split_names(text)
    local names = {}
    for name in text:gmatch("[^,]+") do
        names[#names + 1] = name
    end
    return names
end

_G.use = function(module, imports)
    if module == "testapi" or module == "lockapi" or module == "mmapi" then
        return
    end
    local names = imports or split_names(os_autoinst.rpc_call("__perl_names", { module }) or "")
    for _, name in ipairs(names) do
        local marker = name:sub(1, 1)
        if marker ~= "@" and marker ~= "%" and marker ~= "$" then
            _G[name] = function(...)
                local result = os_autoinst.rpc_call("__perl_call", { module, name, ... })
                if type(result) == "string" and tonumber(result) ~= nil then
                    return tonumber(result)
                end
                return result
            end
        end
    end
end

return os_autoinst
