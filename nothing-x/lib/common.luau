--!nonstrict
-- Shared helpers for every nothing-x entry.
--
-- Entries are isolated VMs: they do not share Lua memory, only the plugin
-- state channel. Everything here is stateless on purpose so the widget, panel
-- and layer can require it independently and still agree on colors, paths and
-- the small RPC client used to talk to the Python daemon.

local M = {}

M.PLUGIN_ID = "dark_siders/nothing-x"
M.WIDGET_ID = M.PLUGIN_ID .. ":buds"
M.PANEL_ID = M.PLUGIN_ID .. ":panel"
M.SERVICE_ID = M.PLUGIN_ID .. ":core"
M.LAYER_ID = M.PLUGIN_ID .. ":popup"

-- Nothing / CMF palette. The accent is the same red Nothing uses for its
-- dot-matrix highlights; everything else is a near-black surface stack.
M.ACCENT = "#D71921"
M.TEXT = "#F4F4F5"
M.MUTED = "#9A9AA0"
M.DIM = "#5E5E64"
M.CARD = "#0C0C0E"
M.CARD_2 = "#17171A"
M.CARD_3 = "#202024"
M.LINE = "#2C2C31"
M.WARN = "#F0A03C"
M.LOW = "#D71921"

M.ANC_MODES = { "anc", "transparency", "off" }
M.ANC_LEVELS = { "high", "adaptive", "mid", "low" }
M.EQ_PRESETS = { "balanced", "rock", "electronic", "pop", "vocal", "classical" }

local cachedDataDir = nil

--- Persistent plugin data directory (created by the host on first call).
function M.dataDir()
  if cachedDataDir ~= nil then
    return cachedDataDir
  end
  local dir = noctalia.pluginDataDir()
  if dir ~= nil and dir ~= "" then
    cachedDataDir = dir
    return dir
  end
  return nil
end

function M.statePath()
  local dir = M.dataDir()
  if dir == nil then
    return nil
  end
  return dir .. "/state.json"
end

--- Read the daemon's JSON snapshot. Cheap enough to poll once a second.
function M.readState()
  local path = M.statePath()
  if path == nil or not noctalia.fileExists(path) then
    return nil
  end
  local raw = noctalia.readFile(path)
  if raw == nil or raw == "" then
    return nil
  end
  local decoded = noctalia.json.decode(raw)
  if type(decoded) ~= "table" then
    return nil
  end
  return decoded
end

--- Absolute path to the Python CLI, or nil when the plugin is installed in a
--- way that did not ship bin/nothingxd.
function M.cliPath()
  local dir = noctalia.pluginDir()
  if dir == nil or dir == "" then
    return nil
  end
  return dir .. "/bin/nothingxd"
end

local function argvFor(cfg, payload)
  local exe = M.cliPath()
  local data = M.dataDir()
  if exe == nil or data == nil then
    return nil
  end
  cfg = cfg or {}
  -- The options after `rpc` also seed the daemon on its first autostart;
  -- once it runs they are ignored and the `configure` request takes over.
  return {
    "python3",
    "-B", -- the plugin also runs from a read-only Nix store
    exe,
    "rpc",
    "--state-dir",
    data,
    "--poll",
    tostring(cfg.poll_seconds or 30),
    "--monitor",
    tostring(cfg.monitor_seconds or 5),
    "--device-mac",
    tostring(cfg.device_mac or ""),
    "--device-name",
    tostring(cfg.device_name or ""),
    "--channel",
    tostring(cfg.rfcomm_channel or 0),
    payload,
  }
end

--- Send one JSON request to the daemon (autostarting it if necessary).
--- `cb(response, result)` receives the decoded JSON or nil on transport error.
function M.call(cfg, request, cb)
  local payload = noctalia.json.encode(request)
  if payload == nil then
    if cb then
      cb(nil, nil)
    end
    return false
  end
  local argv = argvFor(cfg, payload)
  if argv == nil then
    noctalia.log("nothing-x: pluginDir/pluginDataDir unavailable")
    if cb then
      cb(nil, nil)
    end
    return false
  end
  return noctalia.runAsync(argv, function(result)
    local response = nil
    if result ~= nil and result.stdout ~= nil and result.stdout ~= "" then
      local decoded = noctalia.json.decode(result.stdout)
      if type(decoded) == "table" then
        response = decoded
      end
    end
    if cb then
      cb(response, result)
    end
  end)
end

--- Apply the plugin settings to the running daemon and autostart it on the
--- first call after login.
function M.configure(cfg, cb)
  return M.call(cfg, {
    cmd = "configure",
    poll = cfg.poll_seconds or 30,
    monitor = cfg.monitor_seconds or 5,
    device_mac = cfg.device_mac or "",
    device_name = cfg.device_name or "",
    channel = tonumber(cfg.rfcomm_channel) or 0,
    auto_connect = cfg.auto_connect == true,
    log_frames = cfg.log_frames ~= false,
  }, cb)
end

function M.refresh(cfg, cb)
  return M.call(cfg, { cmd = "refresh", deep = true }, cb)
end

function M.setAnc(cfg, mode, level, cb)
  local request = { cmd = "set_anc", mode = mode }
  if level ~= nil and level ~= "" then
    request.level = level
  end
  return M.call(cfg, request, cb)
end

function M.setEq(cfg, preset, cb)
  return M.call(cfg, { cmd = "set_eq", preset = preset }, cb)
end

function M.connect(cfg, cb)
  return M.call(cfg, { cmd = "connect", force = true }, cb)
end

function M.disconnect(cfg, cb)
  return M.call(cfg, { cmd = "disconnect" }, cb)
end

function M.stop(cfg, cb)
  return M.call(cfg, { cmd = "stop" }, cb)
end

-- -- snapshot helpers ------------------------------------------------------
function M.batteryEntry(state, name)
  if state == nil or type(state.battery) ~= "table" then
    return nil
  end
  local entry = state.battery[name]
  if type(entry) ~= "table" then
    return nil
  end
  return entry
end

function M.level(state, name)
  local entry = M.batteryEntry(state, name)
  if entry == nil or entry.level == nil then
    return nil
  end
  return tonumber(entry.level)
end

--- Lowest available earbud level. The case is excluded: it reports a level
--- only while the lid is open, so it is not a useful "can I keep listening"
--- number for the bar.
function M.minLevel(state)
  local left = M.level(state, "left")
  local right = M.level(state, "right")
  if left ~= nil and right ~= nil then
    return math.min(left, right)
  end
  return left or right
end

function M.deviceName(state)
  if state == nil or type(state.device) ~= "table" then
    return "CMF Buds"
  end
  local device = state.device
  if device.alias ~= nil and device.alias ~= "" then
    return device.alias
  end
  if device.name ~= nil and device.name ~= "" then
    return device.name
  end
  return "CMF Buds"
end

function M.isConnected(state)
  return state ~= nil and (state.connected == true or state.audio_connected == true)
end

function M.isLinkOpen(state)
  return state ~= nil and state.connected == true
end

function M.batteryColor(level)
  if level == nil then
    return M.DIM
  end
  if level <= 20 then
    return M.LOW
  end
  if level <= 40 then
    return M.WARN
  end
  return M.TEXT
end

function M.modeLabel(mode)
  if mode == nil or mode == "" then
    return noctalia.tr("mode.off")
  end
  return noctalia.tr("mode." .. mode)
end

function M.levelLabel(level)
  if level == nil or level == "" then
    return ""
  end
  return noctalia.tr("level." .. level)
end

function M.eqLabel(preset)
  if preset == nil or preset == "" then
    return noctalia.tr("eq.unknown")
  end
  return noctalia.tr("eq." .. preset)
end

function M.ancSummary(state)
  if state == nil or type(state.anc) ~= "table" then
    return M.modeLabel("off")
  end
  local text = M.modeLabel(state.anc.mode)
  if state.anc.mode == "anc" and state.anc.level ~= nil then
    text = text .. " · " .. M.levelLabel(state.anc.level)
  end
  return text
end

function M.statusKey(state)
  if state ~= nil and state.connected == true then
    return "status.connected"
  end
  if state ~= nil and state.audio_connected == true then
    return "status.audio"
  end
  return "status.disconnected"
end

function M.percent(level)
  if level == nil then
    return "--"
  end
  return tostring(math.floor(level + 0.5)) .. "%"
end

--- Mini battery line used by the panel and the popup.
function M.batteryState(state, name)
  local entry = M.batteryEntry(state, name)
  if entry == nil or entry.level == nil then
    return nil, false
  end
  return tonumber(entry.level), entry.stale == true
end

return M
