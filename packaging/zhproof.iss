; zhproof 中文校对助手 — Inno Setup 7.1.1 安装脚本（每用户安装，默认免管理员权限）。
; 由 packaging\build-installer.ps1 调用：ISCC.exe /DAppVersion=<version> packaging\zhproof.iss
; 本文件必须保持 UTF-8 带 BOM 保存，避免中文消息乱码。

#ifndef AppVersion
#define AppVersion "0.5.4-beta4"
#endif

[Setup]
; 固定 AppId：升级安装时复用同一卸载项与安装目录。
AppId={{9F6C7A3D-5E2B-4C8E-9A4F-1D7B3E5C2A10}
AppName=zhproof 中文校对助手
AppVersion={#AppVersion}
AppVerName=zhproof 中文校对助手 {#AppVersion}
AppPublisher=zhproof
DefaultDirName={autopf}\zhproof
DefaultGroupName=zhproof 中文校对助手
UninstallDisplayName=zhproof 中文校对助手
UninstallDisplayIcon={app}\zhproof-desktop.exe
; 每用户安装：{autopf} 在非管理员模式下解析为 %LOCALAPPDATA%\Programs，安装免 UAC。
PrivilegesRequired=lowest
; 仅允许命令行覆盖安装范围（例如 /ALLUSERS），不向普通用户弹窗询问。
PrivilegesRequiredOverridesAllowed=commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
SetupIconFile=..\assets\zhproof.ico
OutputDir=..\out\installer
OutputBaseFilename=zhproof-Setup-{#AppVersion}
DisableProgramGroupPage=yes
; 不要让 Inno 自动关闭占用文件的程序（尤其不要强关 WPS）；旧实例由 [Code] 精准停止。
CloseApplications=no
VersionInfoCompany=zhproof
VersionInfoDescription=zhproof 中文校对助手 安装程序
VersionInfoProductName=zhproof

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："
Name: "autostart"; Description: "开机自动启动 zhproof 后台服务（推荐，打开 WPS 即可使用）"; GroupDescription: "附加任务："

[Files]
Source: "..\dist\zhproof-desktop\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\zhproof 中文校对助手"; Filename: "{app}\zhproof-desktop.exe"; WorkingDir: "{app}"
Name: "{group}\卸载 zhproof 中文校对助手"; Filename: "{uninstallexe}"
Name: "{autodesktop}\zhproof 中文校对助手"; Filename: "{app}\zhproof-desktop.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
; 只有勾选 autostart 任务时才写入开机自启；卸载时由 [Code] 无条件删除该值
; （即使用户后来在托盘菜单里手动开启了开机自启，或安装时未勾选 autostart）。
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "zhproof"; ValueData: """{app}\zhproof-desktop.exe"" --background"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\zhproof-desktop.exe"; Parameters: "--install-addin"; StatusMsg: "正在注册 WPS 文字加载项..."; Flags: runhidden waituntilterminated
Filename: "{app}\zhproof-desktop.exe"; Parameters: "--background"; Description: "启动 zhproof 后台服务（系统托盘）"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; 先优雅停止本产品自己的后台实例，再只移除 zhproof 的 WPS 加载项（不触碰其他插件）。
Filename: "{app}\zhproof-desktop.exe"; Parameters: "--stop-running"; Flags: runhidden waituntilterminated; RunOnceId: "StopZhProof"
Filename: "{app}\zhproof-desktop.exe"; Parameters: "--uninstall-addin"; Flags: runhidden waituntilterminated; RunOnceId: "UninstallZhProofAddin"

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunValueName = 'zhproof';

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  OldExe, ShellExe, ShellParams: String;
  StopCode, WaitCode: Integer;
begin
  Result := '';

  OldExe := ExpandConstant('{app}\zhproof-desktop.exe');
  if not FileExists(OldExe) then
    Exit;

  { 升级前先通知正在运行的托盘实例优雅退出，避免覆盖 zhproof-desktop.exe 时文件被占用。 }
  Log('zhproof: stopping the previous background instance before installing.');
  if Exec(OldExe, '--stop-running', ExtractFileDir(OldExe), SW_HIDE,
          ewWaitUntilTerminated, StopCode) then
    Log(Format('zhproof: --stop-running returned exit code %d.', [StopCode]))
  else
    Log(Format('zhproof: could not start --stop-running (error %d).', [StopCode]));

  { 防御性等待：CloseApplications=no，因此这里确认旧进程真正退出后 Setup 才会开始覆盖文件。 }
  ShellExe := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  if FileExists(ShellExe) then
  begin
    ShellParams := '-NoProfile -NonInteractive -Command "try { $p = Get-Process -Name ''zhproof-desktop'' -ErrorAction SilentlyContinue; if ($p) { $p | Wait-Process -Timeout 20 -ErrorAction Stop }; exit 0 } catch { exit 1 }"';
    if Exec(ShellExe, ShellParams, '', SW_HIDE, ewWaitUntilTerminated, WaitCode) then
    begin
      if WaitCode <> 0 then
      begin
        Result := 'zhproof 后台服务仍在运行，无法安全更新程序文件。' + #13#10 +
                  '请从系统托盘菜单选择“退出”，然后重新运行安装程序。';
        Exit;
      end;
    end
    else
      Log(Format('zhproof: could not run the process wait helper (error %d); continuing.', [WaitCode]));
  end
  else
    Log('zhproof: Windows PowerShell not found; skipped the defensive process wait.');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  UserDataDir: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    { 无条件清理 zhproof 的开机自启值，覆盖“安装后从托盘手动开启”的情况。 }
    if RegDeleteValue(HKEY_CURRENT_USER, RunKey, RunValueName) then
      Log('zhproof: removed HKCU Run autostart value.')
    else
      Log('zhproof: HKCU Run autostart value not present or not removed.');
  end;

  if CurUninstallStep = usPostUninstall then
  begin
    { 静默卸载（/VERYSILENT、软件管理器、脚本调用）绝不删除任何用户数据。 }
    if UninstallSilent then
    begin
      Log('zhproof: silent uninstall, keeping user data.');
      Exit;
    end;

    { 交互式卸载：默认“否”，只有用户明确点击“是”才删除 ~/.zhproof。 }
    UserDataDir := ExpandConstant('{%USERPROFILE}\.zhproof');
    if DirExists(UserDataDir) then
    begin
      if MsgBox('是否同时删除 zhproof 的用户配置与本地知识库？' + #13#10 + #13#10 +
                UserDataDir + #13#10 + #13#10 +
                '选择“否”将保留这些数据，重新安装 zhproof 后仍可继续使用。',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      begin
        if DelTree(UserDataDir, True, True, True) then
          Log('zhproof: removed user data directory: ' + UserDataDir)
        else
          Log('zhproof: failed to remove user data directory: ' + UserDataDir);
      end;
    end;
  end;
end;
