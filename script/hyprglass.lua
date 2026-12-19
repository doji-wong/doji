-- Doji's settings for hyprglass (https://github.com/hyprnux/hyprglass), the optional plugin that makes its
-- pill and cards liquid glass. README.md ("Liquid glass") says how to load this from hyprland.lua.
-- Without the plugin this file does nothing, and Doji is frosted glass.

if not (hl.plugin and hl.plugin.hyprglass) then return end
local hg = hl.plugin.hyprglass

hg.config({ layers = { enabled = true } })

-- Neutral on purpose: Doji paints the light or dark tint itself, by what is behind it.
hg.preset("doji", {
  blur_strength = 0.4,
  blur_iterations = 5,
  edge_thickness_px = 13,
  edge_height = 30,
  refraction_strength = 0.6,
  chromatic_aberration = 0.5,
  fresnel_strength = 0.3,
  fresnel_reflection = 0.35,
  specular_strength = 0.35,
  bevel_strength = 1.0,
  bevel_size = 1.5,
  bevel_angle = 325,
  tint_color = 0xffffff00,
  brightness = 1.0,
  contrast = 1.0,
  saturation = 1.15,
  vibrancy = 0.15,
  adaptive_dim = 0.0,
  adaptive_boost = 0.0,
})

-- Every piece gets its own edge. The threshold is below Doji's thinnest tint (DojiGlass.qml).
hg.layer("doji-companion", { preset = "doji", mask_mode = "contour", mask_threshold = 0.05, mask_feather = 0.06 })

-- Tells Doji that its glass is here.
doji_glass = true
