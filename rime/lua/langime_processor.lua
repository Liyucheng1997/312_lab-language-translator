-- 1. 把正在打的内容告诉学习卡片
-- 2. Tab:不上屏中文,改为上屏外语译文
local core = require("langime_core")
local M = {}

local kAccepted, kNoop = 1, 2
local FORWARD = { BackSpace = true, Return = true, KP_Enter = true,
                  Escape = true }

local function chinese(ctx)
  return not ctx:get_option("ascii_mode")
end

function M.init(env)
  local ctx = env.engine.context
  env.composing = false
  ctx:set_option("langime_gloss", true)

  env.on_commit = ctx.commit_notifier:connect(function(c)
    if chinese(c) then core.send("M", c:get_commit_text()) end
  end)
  env.on_update = ctx.update_notifier:connect(function(c)
    if not chinese(c) then return end
    if c:is_composing() then
      env.composing = true
      local text = c:get_commit_text()
      if text ~= "" then core.send("C", text) end
    elseif env.composing then
      env.composing = false
      core.send("X")
    end
  end)
end

function M.fini(env)
  env.on_commit:disconnect()
  env.on_update:disconnect()
end

function M.func(key, env)
  if key:release() then return kNoop end
  local ctx = env.engine.context
  if not chinese(ctx) then return kNoop end

  local name = key:repr()
  if ctx:is_composing() then
    if name == "Tab" and ctx:has_menu() then
      local zh = ctx:get_commit_text()
      local tr = core.words[zh] or core.ask(zh)
      if tr then
        core.send("F", zh .. " => " .. tr)
        env.engine:commit_text(tr)
        ctx:clear()
      end
      return kAccepted     -- 译文还没回来就先留着,再按一次即可
    end
    return kNoop
  end

  if FORWARD[name] then
    core.send("K", name)
  elseif name:match("^[0-9]$") then
    core.send("D", name)
  end
  return kNoop
end

return M
