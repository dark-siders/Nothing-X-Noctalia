--!nonstrict
-- Font discovery with a graceful fallback.
--
-- Doto (SIL OFL, bundled in assets/fonts) is the guaranteed dot-matrix face.
-- Ndot 55/57 and Nothing Type are proprietary, so they are not shipped: drop
-- them into assets/fonts with the names below and they are picked up on the
-- next plugin reload.

local M = {}

local function pluginPath(relative)
  local dir = noctalia.pluginDir()
  if dir == nil or dir == "" then
    return relative
  end
  return dir .. "/" .. relative
end

local function load(relative)
  local path = pluginPath(relative)
  if not noctalia.fileExists(path) then
    return nil
  end
  local ok, family = pcall(noctalia.loadFont, path)
  if ok and family ~= nil and family ~= "" then
    return family
  end
  noctalia.log("nothing-x: could not load font " .. relative)
  return nil
end

local function first(paths)
  for _, relative in ipairs(paths) do
    local family = load(relative)
    if family ~= nil then
      return family
    end
  end
  return nil
end

M.doto = load("assets/fonts/Doto.ttf")
M.ndot55 = first({ "assets/fonts/Ndot55.ttf", "assets/fonts/Ndot-55.ttf" })
M.ndot57 = first({ "assets/fonts/Ndot57.ttf", "assets/fonts/Ndot-57.ttf" })
M.nothingType = first({ "assets/fonts/NothingType.ttf", "assets/fonts/Nothing-Type.ttf" })

-- Numbers: Ndot 57 when installed, otherwise Doto. Both are dot-matrix.
M.numbers = M.ndot57 or M.doto

-- Display text: Nothing Type is the brand voice, but it is Latin-only, so
-- Ndot 55 (which ships Cyrillic) comes first for a Russian UI.
M.display = M.ndot55 or M.nothingType
M.body = M.ndot55 or M.nothingType

--- True when one of the optional proprietary faces was found.
function M.hasBrandFonts()
  return M.ndot55 ~= nil or M.ndot57 ~= nil or M.nothingType ~= nil
end

--- Directory documented in the README for optional fonts.
function M.assetsDir()
  return pluginPath("assets/fonts")
end

return M
