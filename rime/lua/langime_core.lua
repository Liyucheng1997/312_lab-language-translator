-- 语言学习输入法:候选标注和学习卡片共用的部分。
-- 在小狼毫的算法服务进程里运行,所有会话共用一份状态。
local M = {
  words = {},        -- 中文 → 外语
  version = nil,     -- 词库文件首行,变了就重新读
  checked = 0,
  pipe = nil,
  pipe_retry = 0,
}

local EVENTS = "\\\\.\\pipe\\langime-events"
local ASK = "\\\\.\\pipe\\langime-ask"

local function dir()
  return rime_api.get_user_data_dir() .. "/langime/"
end

local function load_words(name, into)
  local f = io.open(dir() .. name, "r")
  if not f then return end
  f:read("l")
  for line in f:lines() do
    local zh, tr = line:match("^([^\t]+)\t([^\t\r]+)")
    if zh then into[zh] = tr end
  end
  f:close()
end

-- 学习卡片切换语言或学到新词时会改写首行;最多每 2 秒看一眼
function M.refresh()
  local now = os.time()
  if now - M.checked < 2 then return end
  M.checked = now
  local f = io.open(dir() .. "glossary.txt", "r")
  if not f then
    M.words, M.version = {}, nil
    return
  end
  local head = f:read("l")
  f:close()
  if head ~= M.version then
    local words = {}
    load_words("glossary.txt", words)
    M.words, M.version = words, head
  end
end

local function clean(s)
  return (s:gsub("[\t\r\n]", " "))
end

-- 把事件发给学习卡片。卡片没开时直接丢掉,绝不影响打字
function M.send(kind, text)
  local line = kind .. "\t" .. clean(text or "") .. "\n"
  for _ = 1, 2 do
    if not M.pipe then
      if os.time() < M.pipe_retry then return end
      M.pipe = io.open(EVENTS, "r+b")
      if not M.pipe then
        M.pipe_retry = os.time() + 2
        return
      end
    end
    if M.pipe:write(line) and M.pipe:flush() then return end
    pcall(M.pipe.close, M.pipe)
    M.pipe = nil
  end
end

-- 向学习卡片要译文。卡片保证一秒内必有回应(可能是空的)
function M.ask(text)
  local f = io.open(ASK, "r+b")
  if not f then return nil end
  local reply
  if f:write(clean(text) .. "\n") and f:flush() then
    reply = f:read("l")
  end
  f:close()
  if reply and #reply > 0 then return reply end
  return nil
end

return M
