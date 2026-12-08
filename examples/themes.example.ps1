# Example modular theme registry (SFW starter template)
# Demonstrates composable pools: poses, extras, faces, scenes.

$P_SCENES = @{
  cafe     = "cozy cafe interior, warm ambient lighting, window seat, coffee cup"
  festival = "summer festival at night, glowing lanterns, fireworks in sky, bokeh"
  rainy    = "by a rainy window, raindrops on glass, soft overcast light, indoors"
  campus   = "golden hour sunset, school rooftop, warm rim light, lens flare"
}

$P_FACES = @{
  smile   = "gentle smile, bright eyes, looking at viewer"
  serene  = "peaceful expression, soft gaze, slight blush"
  cheer   = "cheerful grin, sparkling eyes, lively expression"
}

$THEMES = @{
  cozy_cafe = @{
    desc   = "Cozy afternoon cafe portrait"
    poses  = @("sitting at a wooden table, resting chin on hand, upper body", "holding a warm mug, relaxed posture, cowboy shot")
    faces  = @($P_FACES.smile, $P_FACES.serene)
    scenes = @($P_SCENES.cafe, $P_SCENES.rainy)
    pos    = "casual outfit, knit sweater, soft depth of field, cinematic lighting"
    neg    = "low quality, blurry, watermark, text"
  }
  festival_night = @{
    desc   = "Summer festival night portrait"
    poses  = @("standing under lantern light, turning back to viewer, upper body", "holding a paper fan, looking at viewer, cowboy shot")
    faces  = @($P_FACES.smile, $P_FACES.cheer)
    scenes = @($P_SCENES.festival)
    pos    = "yukata, glowing festival lights, vibrant night colors, crisp details"
    neg    = "low quality, blurry, watermark, text"
  }
}
