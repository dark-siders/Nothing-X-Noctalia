--!nonstrict
-- Small Nothing-flavoured building blocks shared by the panel and the popup.
-- They return ordinary `ui.*` nodes; no state is kept in this module.

local common = require("./common.luau")
local fonts = require("./fonts.luau")

local K = {}

local function merge(defaults, props)
  local out = {}
  for key, value in pairs(defaults) do
    out[key] = value
  end
  if props ~= nil then
    for key, value in pairs(props) do
      out[key] = value
    end
  end
  return out
end

--- Normal label with the plugin body font.
function K.label(text, props)
  local defaults = {
    text = text,
    fontSize = 13,
    color = common.TEXT,
  }
  if fonts.body ~= nil then
    defaults.fontFamily = fonts.body
  end
  return ui.label(merge(defaults, props))
end

--- Dot-matrix label for numbers, firmware strings and short technical values.
function K.mono(text, props)
  local defaults = {
    text = text,
    fontSize = 12,
    color = common.TEXT,
  }
  if fonts.numbers ~= nil then
    defaults.fontFamily = fonts.numbers
  end
  return ui.label(merge(defaults, props))
end

--- Uppercase section heading, the way Nothing labels controls.
function K.caps(text, props)
  local defaults = {
    text = text,
    fontSize = 9,
    fontWeight = "bold",
    color = common.MUTED,
  }
  if fonts.body ~= nil then
    defaults.fontFamily = fonts.body
  end
  return ui.label(merge(defaults, props))
end

function K.dot(color, size)
  return ui.box({
    fill = color,
    width = size or 6,
    height = size or 6,
    radius = (size or 6) / 2,
  })
end

function K.progress(level, props)
  local value = 0
  if level ~= nil then
    value = math.max(0, math.min(1, level / 100))
  end
  local defaults = {
    progress = value,
    fill = common.batteryColor(level),
    track = common.CARD_3,
    height = 4,
    radius = 2,
    flexGrow = 1,
  }
  return ui.progress(merge(defaults, props))
end

--- One "L  ———  92%" line used by the panel and the popup.
function K.batteryLine(state, name, title, props)
  local level, stale = common.batteryState(state, name)
  local entry = common.batteryEntry(state, name)
  local charging = entry ~= nil and entry.charging == true
  local value = common.percent(level)
  if stale and level ~= nil then
    value = "~" .. value
  end

  local parts = {
    K.label(title, {
      width = 44,
      fontSize = 11,
      color = common.MUTED,
    }),
    K.progress(level),
  }
  if charging then
    table.insert(parts, ui.glyph({
      name = "bolt",
      size = 11,
      color = common.WARN,
    }))
  end
  table.insert(parts, K.mono(value, {
    width = 42,
    textAlign = "end",
    fontSize = 12,
    color = common.batteryColor(level),
  }))

  return ui.row(merge({
    gap = 8,
    align = "center",
  }, props), parts)
end

--- Selectable pill. `active` gets the red accent, the rest stay graphite.
function K.chip(text, active, onClick, props)
  local selected = active == true
  local defaults = {
    fill = selected and common.ACCENT or common.CARD_2,
    border = selected and common.ACCENT or common.LINE,
    borderWidth = 1,
    radius = 10,
    paddingH = 10,
    paddingV = 8,
    align = "center",
    justify = "center",
    onClick = onClick,
  }
  local labelProps = {
    text = text,
    fontSize = 11,
    fontWeight = selected and "bold" or "medium",
    color = selected and "#FFFFFF" or common.TEXT,
    textAlign = "center",
    maxLines = 1,
  }
  if fonts.body ~= nil then
    labelProps.fontFamily = fonts.body
  end
  return ui.row(merge(defaults, props), { ui.label(labelProps) })
end

--- A row of chips, all sharing the available width.
function K.chipRow(items, props)
  local children = {}
  for _, item in ipairs(items) do
    local chipProps = {
      flexGrow = 1,
      key = item.key or item.text,
    }
    if item.accent ~= nil and item.active == true then
      chipProps.fill = item.accent
      chipProps.border = item.accent
    end
    table.insert(children, K.chip(item.text, item.active, item.onClick, chipProps))
  end
  return ui.row(merge({
    gap = 6,
    align = "stretch",
  }, props), children)
end

return K
