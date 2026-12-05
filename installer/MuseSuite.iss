#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef UseDiskSpanning
  #define UseDiskSpanning "no"
#endif

[Setup]
AppId={{8D4F6A2E-9B73-4C1A-A521-4B8E9C10D2F8}
AppName=Muse Suite
AppVersion={#AppVersion}
AppVerName=Muse Suite v{#AppVersion}
AppPublisher=Muse Automation
DefaultDirName=C:\MuseSuite
DefaultGroupName=Muse Suite
AllowNoIcons=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\installer\muse_suite.ico
UninstallDisplayIcon={app}\MuseSuite.exe
OutputDir=..\dist
OutputBaseFilename=MuseSuite-FullOffline-Setup-v{#AppVersion}
Compression=lzma2/fast
SolidCompression=no
DiskSpanning={#UseDiskSpanning}
#if UseDiskSpanning == "yes"
DiskSliceSize=1500000000
#endif
WizardStyle=modern
DisableProgramGroupPage=yes
InfoBeforeFile=..\installer\README_HUONG_DAN.txt

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel1=Chào mừng đến với trình cài đặt Muse Suite v{#AppVersion}
WelcomeLabel2=Bộ cài đặt Full Offline này bao gồm:%n• Muse Suite Hub + Muse Tool (BlueStacks Auto)%n• Outlook Inbox Viewer + Muse Registration Studio (HTTP)%n• Muse APK + Urban VPN APK + Mihomo Proxy Kernel%n• BlueStacks 5.22.166.1003 + Android 11 (Rvc64) cấu hình sẵn%n%nKhuyến nghị chọn ổ đĩa còn trống ít nhất 15 GB (ví dụ D:\MuseSuite).
SelectDirLabel3=Chọn thư mục cài đặt Muse Suite (khuyến nghị ổ còn trống >= 15 GB):

[Tasks]
Name: "desktopicon"; Description: "Tạo shortcut Muse Suite trên Desktop"; GroupDescription: "Biểu tượng:"
Name: "desktopstudio"; Description: "Tạo shortcut Muse Tool (BlueStacks) trên Desktop"; GroupDescription: "Biểu tượng:"
Name: "setupbluestacks"; Description: "Cài đặt & cấu hình sẵn BlueStacks 5.22.166.1003 + Android 11 (Rvc64)"; GroupDescription: "Cấu hình môi trường:"

[Files]
Source: "..\staging\app\MuseSuite.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\staging\app\muse_suite.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\staging\app\suite_config.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\staging\app\README_HUONG_DAN.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\staging\app\tk.txt"; DestDir: "{app}"; Flags: onlyifdoesntexist; Permissions: users-modify
Source: "..\staging\app\ref.txt"; DestDir: "{app}"; Flags: onlyifdoesntexist; Permissions: users-modify
Source: "..\staging\app\ket_qua.txt"; DestDir: "{app}"; Flags: onlyifdoesntexist; Permissions: users-modify
Source: "..\staging\app\apps\*"; DestDir: "{app}\apps"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\staging\app\apk\*"; DestDir: "{app}\apk"; Flags: ignoreversion recursesubdirs createallsubdirs nocompression
Source: "..\staging\app\data\muse-http\bin\mihomo.exe"; DestDir: "{app}\data\muse-http\bin"; Flags: ignoreversion
Source: "..\staging\app\scripts\*"; DestDir: "{app}\scripts"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\staging\bluestacks_payload.7z"; DestDir: "{app}\_setup_cache"; Flags: ignoreversion nocompression

[Dirs]
Name: "{app}"; Permissions: users-modify
Name: "{app}\BlueStacks_nxt"; Permissions: users-modify
Name: "{app}\data"; Permissions: users-modify
Name: "{app}\data\muse-studio\work"; Permissions: users-modify
Name: "{app}\data\inbox-viewer"; Permissions: users-modify
Name: "{app}\data\muse-http"; Permissions: users-modify
Name: "{app}\logs"; Permissions: users-modify
Name: "{app}\logs\sessions"; Permissions: users-modify
Name: "{app}\logs\tabs"; Permissions: users-modify
Name: "{app}\logs\apps"; Permissions: users-modify
Name: "{app}\backups"; Permissions: users-modify

[Icons]
Name: "{group}\Muse Suite"; Filename: "{app}\MuseSuite.exe"; IconFilename: "{app}\muse_suite.ico"
Name: "{group}\Muse Tool (BlueStacks)"; Filename: "{app}\apps\muse-studio\MuseStudio.exe"; WorkingDir: "{app}\apps\muse-studio"; IconFilename: "{app}\muse_suite.ico"
Name: "{group}\Outlook Inbox Viewer"; Filename: "{app}\apps\inbox-viewer\InboxViewer.exe"; WorkingDir: "{app}\apps\inbox-viewer"; IconFilename: "{app}\muse_suite.ico"
Name: "{group}\Muse Registration Studio (HTTP)"; Filename: "{app}\apps\muse-http\MuseRegisterHTTP.exe"; WorkingDir: "{app}\apps\muse-http"; IconFilename: "{app}\muse_suite.ico"
Name: "{group}\Cấu hình lại BlueStacks"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\configure_bluestacks.ps1"" -InstallDir ""{app}"""; IconFilename: "{app}\muse_suite.ico"
Name: "{group}\Hướng dẫn sử dụng"; Filename: "{app}\README_HUONG_DAN.txt"
Name: "{group}\Gỡ cài đặt Muse Suite"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Muse Suite"; Filename: "{app}\MuseSuite.exe"; IconFilename: "{app}\muse_suite.ico"; Tasks: desktopicon
Name: "{autodesktop}\Muse Tool"; Filename: "{app}\apps\muse-studio\MuseStudio.exe"; WorkingDir: "{app}\apps\muse-studio"; IconFilename: "{app}\muse_suite.ico"; Tasks: desktopstudio

[Run]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\configure_bluestacks.ps1"" -InstallDir ""{app}"" -PayloadArchive ""{app}\_setup_cache\bluestacks_payload.7z"""; StatusMsg: "Đang giải nén & cấu hình BlueStacks 5.22.166.1003 + Android 11 (Rvc64)..."; Flags: runhidden waituntilterminated; Tasks: setupbluestacks
Filename: "{app}\MuseSuite.exe"; Description: "Mở Muse Suite ngay"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "taskkill.exe"; Parameters: "/F /IM MuseSuite.exe /IM MuseStudio.exe /IM MuseTool.exe /IM InboxViewer.exe /IM MuseRegisterHTTP.exe /IM mihomo.exe"; Flags: runhidden; RunOnceId: "StopMuseSuiteProcesses"
