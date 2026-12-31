; Inno Setup 6 per-user Windows installer script template for Python File Organizer.
; STATUS: IMPLEMENTED TEMPLATE — NOT COMPILED LOCALLY (ISCC.exe not installed on dev host).
;
; Build prerequisites (when authorized):
;   1. Build the PyInstaller onedir bundle first into an isolated folder:
;      python -m PyInstaller --noconfirm --clean --distpath dist --workpath build FileOrganizer.spec
;   2. Install Inno Setup 6.3+ (https://jrsoftware.org/isinfo.php) and compile:
;      ISCC.exe /DAppVersion=3.0.0.dev0 /DAppFileVersion=3.0.0.0 /DSourceDistDir=..\dist\FileOrganizer packaging\installer.iss
;
; Design guarantees:
;   - Per-user install (no admin UAC prompt required): {autopf}\<AppFolder>
;     (resolves to {localappdata}\Programs\<AppFolder> under PrivilegesRequired=lowest)
;   - Clean upgrade: fixed AppId GUID preserves upgrade detection across versions.
;   - User-data preservation: uninstall NEVER deletes %LOCALAPPDATA%\FileOrganizer\
;     (settings, rules, profiles, history, Undo WAL journal, and logs stay intact).
;   - Rebrand-ready: change AppName / AppFullName / AppExeName / AppFolderName defines here
;     only after final brand/trademark clearance. Keep %LOCALAPPDATA%\FileOrganizer\
;     compatibility-locked unless a tested data migration ships in the application.

#ifndef AppName
  #define AppName "File Organizer"
#endif
#ifndef AppFullName
  #define AppFullName "Python File Organizer"
#endif
#ifndef AppVersion
  #define AppVersion "3.0.0.dev0"
#endif
#ifndef AppFileVersion
  #define AppFileVersion "3.0.0.0"
#endif
#ifndef AppExeName
  #define AppExeName "FileOrganizer.exe"
#endif
#ifndef AppFolderName
  #define AppFolderName "FileOrganizer"
#endif
#ifndef AppPublisher
  #define AppPublisher "Rudra Bandekar"
#endif
#ifndef AppURL
  #define AppURL "https://github.com/Rudra070707/Python-File-Organizer"
#endif
#ifndef SourceDistDir
  #define SourceDistDir "..\dist\FileOrganizer"
#endif

[Setup]
; Fixed GUID identifies this product family for clean in-place upgrades.
; Do NOT regenerate between versions of the same product.
AppId={{8C3A7E4B-5D21-4E69-9A14-2B8F6C0D7E52}
AppName={#AppFullName}
AppVersion={#AppVersion}
AppVerName={#AppFullName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={autopf}\{#AppFolderName}
DefaultGroupName={#AppFullName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\artifacts\installer
OutputBaseFilename={#AppFolderName}-Setup-{#AppVersion}-x64
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppFullName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
LicenseFile=..\LICENSE
CloseApplications=yes
RestartApplications=no
; Note: CloseApplications=yes relies on Windows Restart Manager for locked files
; (not the app's named mutex, which is dynamically hashed per user SID and data dir:
; Global\PythonFileOrganizer-<sid32>-<dir32>). AppMutex is not set statically.
VersionInfoVersion={#AppFileVersion}
VersionInfoProductName={#AppFullName}
VersionInfoProductVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppFullName} Windows Installer

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppFullName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppFullName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppFullName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

; Deliberately NO [UninstallDelete] section for %LOCALAPPDATA%\FileOrganizer\:
; user settings, rules, profiles, history, Undo WAL journals, and logs are
; preserved on uninstall unless the user removes them manually.
