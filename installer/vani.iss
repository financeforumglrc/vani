; Deep installer (Inno Setup). Build:  ISCC.exe installer\vani.iss  ->  dist\DeepSetup.exe
; Installs per user (no admin), sets up Python + packages with uv, adds desktop / Start menu shortcuts
; and offers optional start at sign-in. API keys are never bundled: they live in .env on the user's PC.

#define AppName "Deep"
#define AppVersion "0.54.0"

[Setup]
AppId={{7A1D3C55-2B7E-4B7F-9E0C-5A7A1E5C0D11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Deep
DefaultDirName={localappdata}\Programs\Deep
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=DeepSetup
SetupIconFile=..\assets\vani.ico
UninstallDisplayIcon={app}\assets\vani.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Files]
Source: "..\vani\*.py"; DestDir: "{app}\vani"; Flags: ignoreversion
Source: "..\vani\page_skills\*.js"; DestDir: "{app}\vani\page_skills"; Flags: ignoreversion
Source: "..\vani\plugin_store\*"; DestDir: "{app}\vani\plugin_store"; Flags: ignoreversion recursesubdirs
Source: "..\assets\vani.ico"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\assets\vani.png"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\assets\pwa-192.png"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\assets\pwa-512.png"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\assets\DeepPhone.apk"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\assets\DeepPhone.json"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\chrome-extension\*"; DestDir: "{app}\chrome-extension"; Flags: ignoreversion recursesubdirs
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\DEEP_LONG_TASKS.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\deep-long-task.png"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\.env.example"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\installer_uv.exe"; DestDir: "{app}\tools"; DestName: "uv.exe"; Flags: ignoreversion
Source: "setup.cmd"; DestDir: "{app}\tools"; Flags: ignoreversion

[Tasks]
Name: "startup"; Description: "Start Deep when I sign in to Windows"; Flags: unchecked

[Icons]
Name: "{userdesktop}\Deep"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m vani --supervise"; WorkingDir: "{app}"; IconFilename: "{app}\assets\vani.ico"
Name: "{userprograms}\Deep"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m vani --supervise"; WorkingDir: "{app}"; IconFilename: "{app}\assets\vani.ico"
Name: "{userstartup}\Deep"; Tasks: startup; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m vani --supervise"; WorkingDir: "{app}"; IconFilename: "{app}\assets\vani.ico"

[Run]
; Python 3.12 + packages (first install downloads them; a few minutes). Log: {app}\setup.log
Filename: "{app}\tools\setup.cmd"; WorkingDir: "{app}"; StatusMsg: "Installing Deep's components (speech, AI, Chrome control)... this takes a few minutes"; Flags: runhidden waituntilterminated
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m vani --supervise"; WorkingDir: "{app}"; Description: "Start Deep now"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\python"
Type: files; Name: "{app}\setup.log"
Type: filesandordirs; Name: "{app}\vani\__pycache__"
