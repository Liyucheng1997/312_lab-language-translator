; 语言学习输入法安装包。先跑 installer\build.ps1,不要单独编译。
#define AppName "语言学习输入法"
#define AppVer "2.0.0"
#define AppExe "LangIME.exe"

[Setup]
AppId={{8C1E7B52-5C0E-4E55-9B3C-312312312001}
AppName={#AppName}
AppVersion={#AppVer}
DefaultDirName={autopf}\LangIME
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
OutputDir=..\dist
OutputBaseFilename=LangIME-Setup-{#AppVer}
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no

[Languages]
Name: "zh"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel1=安装{#AppName}
WelcomeLabel2=打中文的时候，候选词旁边直接显示外语，打完一句给出整句译文。%n%n会一起安装开源的小狼毫输入法和雾凇拼音词库。你原来的输入法会保留，按 Win+空格 随时切换。
ReadyLabel1=准备安装
ReadyLabel2a=点“安装”开始，大约一分钟。
ReadyLabel2b=点“安装”开始，大约一分钟。
FinishedHeadingLabel=安装好了
FinishedLabel=按 Win+空格 切到“小狼毫”，打几个拼音试试。%n%n打字时按 Tab，直接把外语打进输入框。
FinishedLabelNoIcons=按 Win+空格 切到“小狼毫”，打几个拼音试试。%n%n打字时按 Tab，直接把外语打进输入框。
ClickFinish=
ButtonNext=下一步
ButtonInstall=安装
ButtonBack=上一步
ButtonCancel=取消
ButtonFinish=完成
SetupAppTitle=安装
SetupWindowTitle=安装 %1
UninstallAppTitle=卸载
UninstallAppFullTitle=卸载 %1
ConfirmUninstall=要卸载 %1 吗？学习记录会保留，小狼毫输入法需要另外卸载。
UninstalledAll=%1 已经卸载。
WizardReady=准备安装
WizardPreparing=正在准备
PreparingDesc=正在准备安装 [name]。
CannotContinue=现在不能继续安装，请点“取消”退出。
WizardInstalling=正在安装
InstallingLabel=请稍等。
ExitSetupTitle=退出安装
ExitSetupMessage=还没有装完，确定退出吗？
StatusExtractFiles=正在复制文件…

[Files]
Source: "..\dist\LangIME\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "vendor\weasel-0.18.0.0-installer.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall
; 输入法内核的方案和词库
Source: "..\build\rime\*"; DestDir: "{userappdata}\Rime"; Flags: recursesubdirs ignoreversion uninsneveruninstall
; 从旧版带过来的学习记录(安装包放在项目 dist 目录里时才有)
Source: "{src}\..\history.tsv"; DestDir: "{localappdata}\LangIME"; Flags: external skipifsourcedoesntexist onlyifdoesntexist uninsneveruninstall

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "LangIME"; ValueData: """{app}\{#AppExe}"""; Flags: uninsdeletevalue

[Run]
Filename: "{tmp}\weasel-0.18.0.0-installer.exe"; Parameters: "/S"; StatusMsg: "正在安装输入法内核…"; Check: NeedWeasel; Flags: waituntilterminated
Filename: "{code:WeaselRoot}\WeaselDeployer.exe"; Parameters: "/deploy"; StatusMsg: "正在编译词库，约半分钟…"; Flags: waituntilterminated
Filename: "{code:WeaselRoot}\WeaselServer.exe"; Flags: nowait runasoriginaluser
Filename: "{app}\{#AppExe}"; Flags: nowait runasoriginaluser

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im {#AppExe}"; Flags: runhidden; RunOnceId: "StopApp"

[Code]
function WeaselRoot(Param: String): String;
begin
  Result := '';
  if not RegQueryStringValue(HKLM32, 'Software\Rime\Weasel', 'WeaselRoot', Result) then
    RegQueryStringValue(HKLM64, 'Software\Rime\Weasel', 'WeaselRoot', Result);
end;

{ 已经装了够新的小狼毫就不重装 }
function NeedWeasel: Boolean;
var
  Ver: String;
  Packed, Wanted: Int64;
begin
  Result := True;
  if (WeaselRoot('') <> '') and GetVersionNumbersString(WeaselRoot('') + '\WeaselServer.exe', Ver) then
    if StrToVersion(Ver, Packed) and StrToVersion('0.17.0.0', Wanted) then
      Result := ComparePackedVersion(Packed, Wanted) < 0;
end;

{ 用户本来就在用 Rime 的话,先把原来的配置整个备份 }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  Dir: String;
begin
  Result := '';
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /im {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Dir := ExpandConstant('{userappdata}\Rime');
  if DirExists(Dir) and not FileExists(Dir + '\lua\langime_core.lua') then
    if not RenameFile(Dir, Dir + '_backup_' + GetDateTimeString('yyyymmdd_hhnnss', #0, #0)) then
      Result := '原有的 Rime 配置正被占用，请先退出小狼毫（右键托盘图标 → 退出算法服务），再重新安装。';
end;
