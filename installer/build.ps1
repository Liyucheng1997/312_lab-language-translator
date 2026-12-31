# 打包: 主程序 exe + 输入法内核 + 词库 → dist\LangIME-Setup-x.y.z.exe
# installer\vendor 里要有(不进 git,从各自的 GitHub Release 下载):
#   weasel-0.18.0.0-installer.exe   https://github.com/rime/weasel
#   rime-ice-full.zip (2026.06.30)  https://github.com/iDvel/rime-ice
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
Set-Location $root
$vendor = Join-Path $PSScriptRoot 'vendor'
$want = @{
  'weasel-0.18.0.0-installer.exe' = 'f2eebdc008df4516a3392fb581885974a1af4a66aef8609bbdc9f7910b9943a8'
  'rime-ice-full.zip'             = '675d23b070be00e1b800f9a6db033ef98f4493cd5b568ed8aa3b3541769c46ac'
}
foreach ($f in $want.Keys) {
  $hash = (Get-FileHash (Join-Path $vendor $f) -Algorithm SHA256).Hash
  if ($hash -ne $want[$f]) { throw "$f 校验值不对: $hash" }
}

# 输入法方案 = 雾凇拼音 + 本项目的学习层
$rime = Join-Path $root 'build\rime'
if (Test-Path $rime) { Remove-Item $rime -Recurse -Force }
Expand-Archive (Join-Path $vendor 'rime-ice-full.zip') $rime
Get-ChildItem $rime -Filter 'double_pinyin*' | Remove-Item
Remove-Item (Join-Path $rime 't9.schema.yaml'), (Join-Path $rime 'squirrel.yaml')
Copy-Item "$root\rime\*" $rime -Recurse -Force

python -m PyInstaller --noconfirm --clean --windowed --name LangIME `
  --icon "$root\icon.ico" --distpath dist --workpath build\pyi --specpath build `
  --hidden-import pystray._win32 --collect-submodules edge_tts `
  --exclude-module numpy --exclude-module matplotlib --exclude-module jedi --exclude-module IPython `
  --exclude-module pydantic --exclude-module setuptools --exclude-module opencc --exclude-module gi `
  --exclude-module PyQt5 --exclude-module PyQt6 --exclude-module PySide6 --exclude-module pandas `
  --add-data "$root\data;data" --add-data "$root\panel;panel" --add-data "$root\icon.ico;." `
  main.py
if ($LASTEXITCODE) { throw 'PyInstaller 失败' }

ISCC /Q "$PSScriptRoot\setup.iss"
if ($LASTEXITCODE) { throw 'Inno Setup 失败' }
Get-ChildItem dist\*.exe | Select-Object Name, Length
