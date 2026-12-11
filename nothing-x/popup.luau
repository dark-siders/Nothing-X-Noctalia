--!nonstrict
-- Connection popup: a small layer-shell card that appears when the buds
-- connect or the case opens. The service publishes { active, reason, until_ms }
-- and shows this layer; the card fades itself in, waits for the deadline and
-- fades out before destroying the layer.

local common = require("./lib/common.luau")
local kit = require("./lib/kit.luau")

local FADE_IN_MS = 200
local FADE_OUT_MS = 180

local accent = noctalia.getConfig("accent") or common.ACCENT
local popupState = noctalia.state.get("popup") or {}
local buds = noctalia.state.get("buds") or common.readState()

local reason = popupState.reason or "connected"
local deadline = tonumber(popupState.until_ms) or (noctalia.nowMs() + 4000)
local alpha = 0
local phase = "in"

local function batteryChip(name, title)
  local level = common.level(buds, name)
  return ui.column({ gap = 3, flexGrow = 1 }, {
    ui.row({ justify = "space_between", align = "center", gap = 4 }, {
      kit.caps(title, { fontSize = 8 }),
      kit.mono(common.percent(level), {
        fontSize = 10,
        color = common.batteryColor(level),
      }),
    }),
    kit.progress(level, { height = 3, radius = 1.5 }),
  })
end

local function beginOut()
  if phase ~= "out" and phase ~= "done" then
    phase = "out"
  end
end

local function openPanel()
  noctalia.togglePanel(common.PANEL_ID)
  beginOut()
end

local function render()
  local subtitle = noctalia.tr("popup." .. reason) .. " · " .. common.ancSummary(buds)

  layer.render(ui.column({
    width = 330,
    fill = common.CARD,
    radius = 16,
    border = common.LINE,
    borderWidth = 1,
    paddingH = 14,
    paddingV = 12,
    gap = 10,
    opacity = alpha,
  }, {
    ui.row({ align = "center", gap = 10 }, {
      ui.row({
        width = 34,
        height = 34,
        fill = common.CARD_2,
        radius = 10,
        justify = "center",
        align = "center",
      }, {
        ui.glyph({ name = "device-airpods", size = 18, color = accent }),
      }),
      ui.column({ gap = 3, flexGrow = 1 }, {
        kit.label(common.deviceName(buds), {
          fontSize = 13,
          fontWeight = "bold",
          maxLines = 1,
        }),
        ui.row({ gap = 5, align = "center" }, {
          kit.dot(accent, 5),
          kit.label(subtitle, {
            fontSize = 9,
            color = common.MUTED,
            maxLines = 1,
          }),
        }),
      }),
      ui.button({
        glyph = "x",
        variant = "ghost",
        controlSize = "sm",
        glyphSize = 13,
        tooltip = noctalia.tr("actions.close"),
        onClick = beginOut,
      }),
    }),
    ui.row({ gap = 10, align = "center" }, {
      batteryChip("left", noctalia.tr("battery.left")),
      batteryChip("right", noctalia.tr("battery.right")),
      batteryChip("case", noctalia.tr("battery.case")),
    }),
    ui.row({
      fill = accent,
      radius = 10,
      paddingV = 8,
      justify = "center",
      align = "center",
      onClick = openPanel,
    }, {
      kit.label(noctalia.tr("popup.open"), {
        fontSize = 11,
        fontWeight = "bold",
        color = "#FFFFFF",
      }),
    }),
  }))
end

function onFrameTick(deltaMs)
  local step = math.min(tonumber(deltaMs) or 16, 100)
  local now = noctalia.nowMs()

  if phase == "in" then
    alpha = math.min(1, alpha + step / FADE_IN_MS)
    if alpha >= 1 then
      phase = "hold"
    end
    render()
  elseif phase == "hold" then
    if now >= deadline then
      phase = "out"
    end
  elseif phase == "out" then
    alpha = math.max(0, alpha - step / FADE_OUT_MS)
    render()
    if alpha <= 0 then
      phase = "done"
      noctalia.state.set("popup", { active = false, reason = reason })
      noctalia.layer.hide("popup")
    end
  end
end

noctalia.state.watch("popup", function(value)
  if type(value) ~= "table" or value.active ~= true then
    return
  end
  reason = value.reason or "connected"
  deadline = tonumber(value.until_ms) or (noctalia.nowMs() + 4000)
  alpha = 0
  phase = "in"
  render()
end)

noctalia.state.watch("buds", function(value)
  buds = value
  if phase == "in" or phase == "hold" then
    render()
  end
end)

noctalia.state.watch("accent", function(value)
  if value ~= nil and value ~= "" then
    accent = value
    if phase == "in" or phase == "hold" then
      render()
    end
  end
end)

if popupState.active == false then
  -- Shown by hand while no event is pending: act as a short preview.
  deadline = noctalia.nowMs() + 4000
end

layer.setNeedsFrameTick(true)
render()
