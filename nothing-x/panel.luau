--!nonstrict
-- Main Nothing-style panel: battery, noise control, sound preset and
-- connection actions. Actions are JSON-RPC calls to the Python daemon, which
-- stays authoritative; the panel only shows an optimistic mode until the
-- confirmation refresh lands.

local common = require("./lib/common.luau")
local kit = require("./lib/kit.luau")
local fonts = require("./lib/fonts.luau")

local accent = noctalia.getConfig("accent") or common.ACCENT
local data = noctalia.state.get("buds")
local opened = false
local busy = false
local errorText = nil

local function config()
  return {
    poll_seconds = noctalia.getConfig("poll_seconds") or 30,
    monitor_seconds = 5,
    device_mac = noctalia.getConfig("device_mac") or "",
    device_name = noctalia.getConfig("device_name") or "",
    rfcomm_channel = tonumber(noctalia.getConfig("rfcomm_channel")) or 0,
  }
end

local function errorLabel(code)
  if code == nil or code == "" then
    return noctalia.tr("error.internal")
  end
  local key = "error." .. code
  local text = noctalia.tr(key)
  if text == key then
    return code
  end
  return text
end

-- Mutual recursion: handlers call applyResponse which re-renders, and the
-- rendered buttons call the handlers. Forward-declare both locals.
local render
local applyResponse

applyResponse = function(response)
  busy = false
  if response ~= nil and response.ok == true then
    errorText = nil
    if response.state ~= nil then
      data = response.state
    end
  else
    errorText = errorLabel(response and response.error)
  end
  render()
end

render = function()
  if not opened then
    return
  end

  local connected = common.isConnected(data)
  local linkOpen = common.isLinkOpen(data)
  local statusColor = linkOpen and accent or (connected and common.WARN or common.DIM)
  local hero = common.minLevel(data)
  local heroText = hero ~= nil and tostring(math.floor(hero + 0.5)) or "--"
  local heroColor = connected and common.batteryColor(hero) or common.DIM
  local mode = data ~= nil and data.anc ~= nil and data.anc.mode or "off"
  local level = data ~= nil and data.anc ~= nil and data.anc.level or "high"
  local firmware = data ~= nil and data.firmware or nil
  local preset = data ~= nil and data.eq ~= nil and data.eq.preset or nil

  local header = ui.row({ align = "center", justify = "space_between", gap = 8 }, {
    ui.row({ align = "center", gap = 9 }, {
      kit.dot(statusColor, 8),
      ui.column({ gap = 2 }, {
        kit.label(common.deviceName(data), { fontSize = 15, fontWeight = "bold" }),
        ui.row({ gap = 7, align = "center" }, {
          kit.label(noctalia.tr(common.statusKey(data)), {
            fontSize = 10,
            color = connected and common.MUTED or common.DIM,
          }),
          firmware ~= nil and firmware ~= "" and kit.mono(tostring(firmware), {
            fontSize = 9,
            color = common.DIM,
          }) or kit.label("", { fontSize = 9, color = common.DIM }),
        }),
      }),
    }),
    ui.button({
      glyph = "x",
      variant = "ghost",
      controlSize = "sm",
      glyphSize = 14,
      tooltip = noctalia.tr("actions.close"),
      onClick = function()
        panel.close()
      end,
    }),
  })

  local heroRow = ui.row({ align = "end", justify = "space_between", gap = 12 }, {
    ui.row({ align = "end", gap = 2 }, {
      kit.mono(heroText, {
        fontSize = 46,
        fontWeight = "medium",
        color = heroColor,
      }),
      kit.label("%", { fontSize = 14, color = common.MUTED }),
    }),
    ui.column({ gap = 3, align = "end" }, {
      kit.caps(noctalia.tr("mode.current")),
      kit.label(common.ancSummary(data), {
        fontSize = 12,
        color = mode == "off" and common.MUTED or common.TEXT,
        textAlign = "end",
      }),
    }),
  })

  local batteryLines = {
    kit.batteryLine(data, "left", noctalia.tr("battery.left")),
    kit.batteryLine(data, "right", noctalia.tr("battery.right")),
    kit.batteryLine(data, "case", noctalia.tr("battery.case")),
  }
  local leftEntry = common.batteryEntry(data, "left")
  if leftEntry ~= nil and leftEntry.stale == true then
    table.insert(batteryLines, kit.label(noctalia.tr("status.stale_hint"), {
      fontSize = 9,
      color = common.DIM,
      maxLines = 2,
    }))
  end

  local batteryBox = ui.column({
    gap = 8,
    fill = common.CARD_2,
    radius = 12,
    paddingH = 12,
    paddingV = 10,
  }, batteryLines)

  local modeButtons = {}
  for _, name in ipairs(common.ANC_MODES) do
    table.insert(modeButtons, {
      key = name,
      text = common.modeLabel(name),
      active = mode == name,
      accent = accent,
      onClick = function()
        if busy then
          return
        end
        if data ~= nil and data.anc ~= nil then
          data.anc.mode = name
        end
        render()
        busy = true
        errorText = nil
        common.setAnc(config(), name, name == "anc" and level or nil, applyResponse)
      end,
    })
  end

  local noiseRows = {
    kit.chipRow(modeButtons),
  }
  if mode == "anc" then
    local function makeLevelChip(name)
      return {
        key = name,
        text = common.levelLabel(name),
        active = level == name,
        accent = accent,
        onClick = function()
          if busy then
            return
          end
          if data ~= nil and data.anc ~= nil then
            data.anc.level = name
          end
          render()
          busy = true
          errorText = nil
          common.setAnc(config(), "anc", name, applyResponse)
        end,
      }
    end
    table.insert(noiseRows, kit.chipRow({ makeLevelChip("high"), makeLevelChip("adaptive") }))
    table.insert(noiseRows, kit.chipRow({ makeLevelChip("mid"), makeLevelChip("low") }))
  end

  local eqButtons = {}
  for _, name in ipairs(common.EQ_PRESETS) do
    table.insert(eqButtons, {
      key = name,
      text = noctalia.tr("eq." .. name),
      active = preset == name,
      accent = accent,
      onClick = function()
        if busy or preset == name then
          return
        end
        if data ~= nil and data.eq ~= nil then
          data.eq.preset = name
        end
        render()
        busy = true
        errorText = nil
        common.setEq(config(), name, applyResponse)
      end,
    })
  end

  local connectButton = ui.button({
    text = connected and noctalia.tr("actions.disconnect") or noctalia.tr("actions.connect"),
    glyph = connected and "plug-off" or "plug",
    variant = "outline",
    controlSize = "sm",
    glyphSize = 13,
    enabled = not busy,
    onClick = function()
      if busy then
        return
      end
      busy = true
      errorText = nil
      render()
      if connected then
        common.disconnect(config(), applyResponse)
      else
        common.connect(config(), applyResponse)
      end
    end,
  })

  local footer = ui.column({ gap = 8 }, {
    ui.row({ gap = 6, align = "center" }, {
      ui.button({
        text = noctalia.tr("actions.refresh"),
        glyph = "refresh",
        variant = "ghost",
        controlSize = "sm",
        glyphSize = 13,
        onClick = function()
          if busy then
            return
          end
          busy = true
          errorText = nil
          render()
          common.refresh(config(), applyResponse)
        end,
      }),
      connectButton,
      ui.spacer({}),
      ui.button({
        glyph = "settings",
        variant = "ghost",
        controlSize = "sm",
        glyphSize = 14,
        tooltip = noctalia.tr("actions.settings"),
        onClick = function()
          noctalia.openSettings()
        end,
      }),
    }),
    ui.row({ gap = 6, align = "center", justify = "space_between" }, {
      kit.caps("NOTHING X · RFCOMM", { fontSize = 8, color = common.DIM }),
      kit.mono(busy and noctalia.tr("status.working") or (connected and "LINK OK" or "LINK —"), {
        fontSize = 8,
        color = common.DIM,
      }),
    }),
  })

  local hint = nil
  if errorText ~= nil then
    hint = kit.label(errorText, { fontSize = 10, color = accent, maxLines = 2 })
  elseif not connected then
    hint = kit.label(noctalia.tr("status.hint_connect"), {
      fontSize = 10,
      color = common.DIM,
      maxLines = 2,
    })
  elseif not fonts.hasBrandFonts() then
    hint = kit.label(noctalia.tr("font.fallback_hint"), {
      fontSize = 8,
      color = common.DIM,
      maxLines = 2,
    })
  end

  local content = ui.column({ gap = 12 }, {
    header,
    heroRow,
    batteryBox,
    ui.separator({ color = common.LINE, spacing = 2 }),
    ui.column({ gap = 7 }, {
      kit.caps(noctalia.tr("mode.title")),
      ui.column({ gap = 6 }, noiseRows),
    }),
    ui.separator({ color = common.LINE, spacing = 2 }),
    ui.column({ gap = 7 }, {
      kit.caps(noctalia.tr("eq.title")),
      kit.chipRow({ eqButtons[1], eqButtons[2], eqButtons[3] }),
      kit.chipRow({ eqButtons[4], eqButtons[5], eqButtons[6] }),
    }),
    footer,
    hint,
  })

  panel.render(ui.column({
    fill = common.CARD,
    radius = 14,
    padding = 16,
    gap = 12,
    flexGrow = 1,
  }, {
    ui.scroll({ flexGrow = 1 }, { content }),
  }))
end

function onOpen(_context)
  opened = true
  data = noctalia.state.get("buds") or common.readState()
  errorText = nil
  render()
end

function onClose()
  opened = false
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
