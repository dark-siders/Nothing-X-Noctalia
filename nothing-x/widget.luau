--!nonstrict
-- Compact bar widget: a Nothing-style bud glyph plus the lowest earbud
-- percentage. Left click opens the panel, right click asks the daemon for a
-- fresh snapshot, middle click keeps the shell's default (widget settings).

local common = require("./lib/common.luau")
local fonts = require("./lib/fonts.luau")

local accent = noctalia.getConfig("accent") or common.ACCENT
local barBattery = noctalia.getConfig("bar_battery") or "min"
local barGlyph = noctalia.getConfig("bar_glyph") or "device-airpods"

local data = noctalia.state.get("buds")

local function shownLevel()
  if data == nil then
    return nil
  end
  if barBattery == "left" or barBattery == "right" or barBattery == "case" then
    return common.level(data, barBattery)
  end
  return common.minLevel(data)
end

local function tooltip()
  if data == nil then
    return {
      { noctalia.tr("tooltip.device"), noctalia.tr("status.starting") },
    }
  end
  local rows = {
    { noctalia.tr("tooltip.device"), common.deviceName(data) },
    { noctalia.tr("tooltip.status"), noctalia.tr(common.statusKey(data)) },
    { noctalia.tr("tooltip.mode"), common.ancSummary(data) },
  }
  local left = common.percent(common.level(data, "left"))
  local right = common.percent(common.level(data, "right"))
  table.insert(rows, { noctalia.tr("battery.left"), left .. "  ·  " .. noctalia.tr("battery.right") .. " " .. right })
  local caseLevel = common.level(data, "case")
  if caseLevel ~= nil then
    table.insert(rows, { noctalia.tr("battery.case"), common.percent(caseLevel) })
  end
  table.insert(rows, { "", noctalia.tr("tooltip.hint") })
  return rows
end

local function render()
  local level = shownLevel()
  local connected = common.isConnected(data)
  local iconColor = connected and accent or common.DIM
  local textColor = "on_surface"
  if level ~= nil and level <= 20 then
    textColor = accent
  end

  local children = {
    ui.glyph({ name = barGlyph, size = 15, color = iconColor }),
  }
  if barBattery ~= "none" then
    local text = common.percent(level)
    if level == nil then
      text = connected and "…" or "--"
    end
    table.insert(children, ui.label({
      text = text,
      fontSize = 11,
      fontWeight = "medium",
      fontFamily = fonts.numbers,
      color = level == nil and common.MUTED or textColor,
    }))
  end

  local container = barWidget.isVertical() and ui.column or ui.row
  barWidget.render(container({ gap = 5, align = "center" }, children))
  barWidget.setTooltip(tooltip())
end

function update()
  render()
end

function onClick()
  noctalia.togglePanel(common.PANEL_ID)
end

function onRightClick()
  local cfg = {
    poll_seconds = noctalia.getConfig("poll_seconds") or 30,
    monitor_seconds = 5,
    device_mac = noctalia.getConfig("device_mac") or "",
    device_name = noctalia.getConfig("device_name") or "",
    rfcomm_channel = tonumber(noctalia.getConfig("rfcomm_channel")) or 0,
  }
  common.refresh(cfg, function(response)
    if response == nil or response.ok ~= true then
      noctalia.notifyError(noctalia.tr("title"), noctalia.tr("error.daemon"))
      return
    end
    if response.state ~= nil then
      data = response.state
      render()
    end
  end)
end

noctalia.state.watch("buds", function(value)
  data = value
  render()
end)

noctalia.state.watch("accent", function(value)
  if value ~= nil and value ~= "" then
    accent = value
    render()
  end
end)

noctalia.setUpdateInterval(1000)
render()
