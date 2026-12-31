-- 在每个候选词旁边标出外语
local core = require("langime_core")

local function filter(input, env)
  core.refresh()
  local words = core.words
  local on = env.engine.context:get_option("langime_gloss")
  for cand in input:iter() do
    if on and cand.comment == "" then
      local tr = words[cand.text]
      if tr then cand:get_genuine().comment = tr end
    end
    yield(cand)
  end
end

return filter
