--!nonstrict
-- Headless service: owns the Python daemon, mirrors its state.json into the
-- plugin state channel and decides when the connection popup appears.
--
-- The daemon does the RFCOMM work; this entry is deliberately a thin watcher
-- so the bar, panel and popup never block on Bluetooth.

local common = require("./lib/common.luau")

local cfg = {}
local lastSignature = nil
local lastEventSeq = nil
local popupShown = false
local popupDeadline = 0

local function readConfig()
  cfg = {
    device_mac = noctalia.getConfig("device_mac") or "",
    device_name = noctalia.getConfig("device_name") or "",
    rfcomm_channel = tonumber(noctalia.getConfig("rfcomm_channel")) or 0,
    poll_seconds = noctalia.getConfig("poll_seconds") or 30,
    monitor_seconds = 5,
    auto_connect = noctalia.getConfig("auto_connect") == true,
    popup_enabled = noctalia.getConfig("popup_enabled") ~= false,
    popup_seconds = tonumber(noctalia.getConfig("popup_seconds")) or 4,
    accent = noctalia.getConfig("accent") or common.ACCENT,
    log_frames = noctalia.getConfig("log_frames") ~= false,
  }
end

local function publishAccent()
  noctalia.state.set("accent", cfg.accent)
end

local function publish(state)
  noctalia.state.set("buds", state)
end

local function setPopup(active, reason)
  noctalia.state.set("popup", {
    active = active,
    reason = reason or "",
    until_ms = active and popupDeadline or nil,
  })
end

local function showPopup(reason)
  if not cfg.popup_enabled then
    return
  end
  local seconds = math.max(2, math.min(15, cfg.popup_seconds))
  popupDeadline = noctalia.nowMs() + seconds * 1000
  popupShown = true
  setPopup(true, reason)
  noctalia.layer.show("popup")
end

local function hidePopup()
  if not popupShown then
    return
  end
  popupShown = false
  setPopup(false)
  noctalia.layer.hide("popup")
end

local function handleEvent(event)
  if type(event) ~= "table" then
    return
  end
  local seq = tonumber(event.seq) or 0
  if lastEventSeq == nil then
    lastEventSeq = seq
    return
  end
  if seq == lastEventSeq then
    return
  end
  lastEventSeq = seq
  local kind = event.kind
  if kind == "connected" or kind == "case_open" then
    showPopup(kind)
  end
end

local function poll()
  local state = common.readState()
  noctalia.state.set("daemon", state ~= nil)

  if state ~= nil then
    local encoded = noctalia.json.encode(state)
    if encoded ~= nil and encoded ~= lastSignature then
      lastSignature = encoded
      publish(state)
    end
    handleEvent(state.event)
  end

  if popupShown and noctalia.nowMs() > popupDeadline + 1000 then
    -- The popup normally hides itself after its fade-out; this only catches a
    -- layer that failed to load or a stale event.
    hidePopup()
  end
end

local function applyConfig()
  publishAccent()
  common.configure(cfg, function(response)
    if response ~= nil and response.ok == true and response.state ~= nil then
      publish(response.state)
    elseif response == nil then
      noctalia.log("nothing-x: daemon did not answer configure")
    end
  end)
end

readConfig()
noctalia.setUpdateInterval(1000)

-- The service is also the thing that boots the daemon after login, so a
-- previously written snapshot is rendered immediately while configure runs.
poll()
applyConfig()

-- The popup reports its own dismissal so a later event can show it again.
noctalia.state.watch("popup", function(value)
  if type(value) == "table" and value.active == false then
    popupShown = false
  end
end)

function update()
  poll()
end

function onConfigChanged()
  readConfig()
  publishAccent()
  applyConfig()
  if not cfg.popup_enabled then
    hidePopup()
  end
  poll()
end

function onResume()
  -- BlueZ may have dropped the link while the machine slept.
  applyConfig()
  poll()
end

function onIpc(event, payload)
  if event == "refresh" then
    common.refresh(cfg, function(response)
      if response ~= nil and response.state ~= nil then
        publish(response.state)
      end
    end)
  elseif event == "popup" then
    -- Useful while tuning the card: noctalia msg plugin <id>:core all popup
    showPopup("connected")
  elseif event == "stop" then
    common.stop(cfg, nil)
  end
end

function onExit(_signal, reason)
  if reason == "disable" or reason == "uninstall" or reason == "shutdown" then
    common.stop(cfg, nil)
  end
end
