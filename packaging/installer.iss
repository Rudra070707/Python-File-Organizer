; Inno Setup 6 per-user Windows installer script for Python File Organizer.
; Compiled and verified with Inno Setup 6.7.4 (C:\Program Files (x86)\Inno Setup 6\ISCC.exe).
;
; Build prerequisites (keep outputs isolated from frozen release-package artifacts):
;   1. Build the PyInstaller onedir bundle first into an isolated folder:
;      python -m PyInstaller --noconfirm --clean --distpath <dist> --workpath <work> FileOrganizer.spec
;   2. Compile with Inno Setup 6 (https://jrsoftware.org/isdl.php):
;      ISCC.exe /DAppVersion=3.0.0.dev0 /DAppFileVersion=3.0.0.0 /DSourceDistDir=<dist>\FileOrganizer /O<out_dir> packaging\installer.iss
;
; Design guarantees:
;   - Per-user install (no admin UAC prompt required): {autopf}\<AppFolder>
;     (resolves to {localappdata}\Programs\<AppFolder> under PrivilegesRequired=lowest)
;   - Clean upgrade & downgrade protection: fixed AppId GUID tracks existing installs;
;     InitializeSetup() parses full PEP 440-style versions (numeric core + prerelease
;     stage rank, distinguishing e.g. 3.0.0.dev0 < 3.0.0 even though AppFileVersion is
;     3.0.0.0 for both), blocks genuine downgrades, and handles missing/malformed
;     DisplayVersion metadata fail-closed in silent mode or with explicit confirmation.
;   - User-data preservation: uninstall NEVER deletes %LOCALAPPDATA%\FileOrganizer\
;     (settings, rules, profiles, history, Undo WAL journal, and logs stay intact).
;   - Approved B-7 Option 3 & B-4 Option C posture: retains "Python File Organizer" /
;     "File Organizer" published by "Rudra Bandekar" with PSF trademark attribution in
;     bundled THIRD_PARTY_NOTICES.txt and AboutDialog; initial releases are unsigned
;     with published SHA-256 verification checksums. Keep %LOCALAPPDATA%\FileOrganizer\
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
#ifndef AppCopyright
  #define AppCopyright "Copyright (c) 2026 Rudra Bandekar (MIT License)"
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
VersionInfoTextVersion={#AppVersion}
VersionInfoProductName={#AppFullName}
VersionInfoProductVersion={#AppFileVersion}
VersionInfoProductTextVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoCopyright={#AppCopyright}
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

[Code]
const
  PFO_UNINSTALL_SUBKEY = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8C3A7E4B-5D21-4E69-9A14-2B8F6C0D7E52}_is1';
  DECISION_FRESH = 0;
  DECISION_UPGRADE = 1;
  DECISION_REINSTALL = 2;
  DECISION_DOWNGRADE = 3;
  DECISION_MISSING_META = 4;
  DECISION_MALFORMED_INSTALLED = 5;
  DECISION_MALFORMED_TARGET = 6;

type
  TPfoVersion = record
    Core: array[0..3] of Integer;
    { 0=dev, 1=alpha/a, 2=beta/b, 3=rc/pre/preview, 4=stable, 5=post }
    StageRank: Integer;
    StageNum: Integer;
  end;

function IsAsciiDigit(const Ch: Char): Boolean;
begin
  Result := (Ch >= '0') and (Ch <= '9');
end;

function ParseUintSegment(const S: string; var Idx: Integer; var Value: Integer): Boolean;
var
  StartIdx: Integer;
  Digits: Integer;
  Acc: Integer;
  Digit: Integer;
begin
  Result := False;
  Value := 0;
  StartIdx := Idx;
  Digits := 0;
  Acc := 0;
  while (Idx <= Length(S)) and IsAsciiDigit(S[Idx]) do
  begin
    Digits := Digits + 1;
    if Digits > 9 then
      Exit;
    Digit := Ord(S[Idx]) - Ord('0');
    if Acc > 214748364 then
      Exit;
    if (Acc = 214748364) and (Digit > 7) then
      Exit;
    Acc := Acc * 10 + Digit;
    Idx := Idx + 1;
  end;
  if Idx = StartIdx then
    Exit;
  Value := Acc;
  Result := True;
end;

function MatchPrefix(const S: string; Idx: Integer; const Prefix: string): Boolean;
begin
  Result := Copy(S, Idx, Length(Prefix)) = Prefix;
end;

function ParsePfoVersion(const Raw: string; var Parsed: TPfoVersion): Boolean;
var
  S: string;
  Idx: Integer;
  SegCount: Integer;
  SegVal: Integer;
  Rem: Integer;
  StageLen: Integer;
  HasNum: Boolean;
begin
  Result := False;
  Parsed.Core[0] := 0;
  Parsed.Core[1] := 0;
  Parsed.Core[2] := 0;
  Parsed.Core[3] := 0;
  Parsed.StageRank := 4;
  Parsed.StageNum := 0;

  S := Lowercase(Trim(Raw));
  if S = '' then
    Exit;

  Idx := 1;
  if (S[Idx] = 'v') and (Length(S) >= 2) and IsAsciiDigit(S[Idx + 1]) then
    Idx := 2;

  SegCount := 0;
  while (Idx <= Length(S)) and (SegCount < 4) do
  begin
    if not IsAsciiDigit(S[Idx]) then
      Break;
    if not ParseUintSegment(S, Idx, SegVal) then
      Exit;
    Parsed.Core[SegCount] := SegVal;
    SegCount := SegCount + 1;
    if Idx > Length(S) then
      Break;
    if S[Idx] = '.' then
    begin
      if Idx = Length(S) then
        Exit; { trailing dot }
      if IsAsciiDigit(S[Idx + 1]) then
      begin
        if SegCount = 4 then
          Exit; { >4 numeric segments }
        Idx := Idx + 1;
      end
      else
      begin
        Idx := Idx + 1; { prerelease/post suffix follows dot }
        Break;
      end;
    end
    else
      Break;
  end;

  if SegCount < 2 then
    Exit;

  if Idx > Length(S) then
  begin
    Result := True;
    Exit;
  end;

  if (S[Idx] = '-') or (S[Idx] = '_') then
  begin
    Idx := Idx + 1;
    if Idx > Length(S) then
      Exit;
  end;

  StageLen := 0;
  if MatchPrefix(S, Idx, 'preview') then
  begin
    Parsed.StageRank := 3;
    StageLen := 7;
  end
  else if MatchPrefix(S, Idx, 'alpha') then
  begin
    Parsed.StageRank := 1;
    StageLen := 5;
  end
  else if MatchPrefix(S, Idx, 'beta') then
  begin
    Parsed.StageRank := 2;
    StageLen := 4;
  end
  else if MatchPrefix(S, Idx, 'post') then
  begin
    Parsed.StageRank := 5;
    StageLen := 4;
  end
  else if MatchPrefix(S, Idx, 'dev') then
  begin
    Parsed.StageRank := 0;
    StageLen := 3;
  end
  else if MatchPrefix(S, Idx, 'pre') then
  begin
    Parsed.StageRank := 3;
    StageLen := 3;
  end
  else if MatchPrefix(S, Idx, 'rc') then
  begin
    Parsed.StageRank := 3;
    StageLen := 2;
  end
  else if MatchPrefix(S, Idx, 'a') then
  begin
    Parsed.StageRank := 1;
    StageLen := 1;
  end
  else if MatchPrefix(S, Idx, 'b') then
  begin
    Parsed.StageRank := 2;
    StageLen := 1;
  end
  else
    Exit;

  Idx := Idx + StageLen;
  if Idx <= Length(S) then
  begin
    if (S[Idx] = '.') or (S[Idx] = '-') or (S[Idx] = '_') then
    begin
      Idx := Idx + 1;
      if (Idx > Length(S)) or (not IsAsciiDigit(S[Idx])) then
        Exit;
    end;
    HasNum := ParseUintSegment(S, Idx, Rem);
    if not HasNum then
      Exit;
    if Idx <= Length(S) then
      Exit; { trailing garbage }
    Parsed.StageNum := Rem;
  end;

  Result := True;
end;

function ComparePfoVersions(const Left, Right: TPfoVersion): Integer;
var
  I: Integer;
begin
  for I := 0 to 3 do
  begin
    if Left.Core[I] < Right.Core[I] then
    begin
      Result := -1;
      Exit;
    end;
    if Left.Core[I] > Right.Core[I] then
    begin
      Result := 1;
      Exit;
    end;
  end;
  if Left.StageRank < Right.StageRank then
    Result := -1
  else if Left.StageRank > Right.StageRank then
    Result := 1
  else if Left.StageNum < Right.StageNum then
    Result := -1
  else if Left.StageNum > Right.StageNum then
    Result := 1
  else
    Result := 0;
end;

function EvaluateInstallDecision(
  const SubkeyExists: Boolean;
  const HasDisplayVersion: Boolean;
  const InstalledRaw: string;
  const TargetRaw: string
): Integer;
var
  InstVer: TPfoVersion;
  TargVer: TPfoVersion;
  Cmp: Integer;
begin
  if not ParsePfoVersion(TargetRaw, TargVer) then
  begin
    Result := DECISION_MALFORMED_TARGET;
    Exit;
  end;
  if not SubkeyExists then
  begin
    Result := DECISION_FRESH;
    Exit;
  end;
  if (not HasDisplayVersion) or (Trim(InstalledRaw) = '') then
  begin
    Result := DECISION_MISSING_META;
    Exit;
  end;
  if not ParsePfoVersion(InstalledRaw, InstVer) then
  begin
    Result := DECISION_MALFORMED_INSTALLED;
    Exit;
  end;
  Cmp := ComparePfoVersions(InstVer, TargVer);
  if Cmp < 0 then
    Result := DECISION_UPGRADE
  else if Cmp = 0 then
    Result := DECISION_REINSTALL
  else
    Result := DECISION_DOWNGRADE;
end;

function ReadExistingInstallInfo(var HasDisplayVersion: Boolean; var InstalledRaw: string): Boolean;
begin
  Result := False;
  HasDisplayVersion := False;
  InstalledRaw := '';
  if RegKeyExists(HKEY_CURRENT_USER, PFO_UNINSTALL_SUBKEY) then
  begin
    Result := True;
    HasDisplayVersion := RegQueryStringValue(
      HKEY_CURRENT_USER, PFO_UNINSTALL_SUBKEY, 'DisplayVersion', InstalledRaw
    );
    Exit;
  end;
  if RegKeyExists(HKEY_LOCAL_MACHINE, PFO_UNINSTALL_SUBKEY) then
  begin
    Result := True;
    HasDisplayVersion := RegQueryStringValue(
      HKEY_LOCAL_MACHINE, PFO_UNINSTALL_SUBKEY, 'DisplayVersion', InstalledRaw
    );
  end;
end;

function InitializeSetup(): Boolean;
var
  SubkeyExists: Boolean;
  HasDisplayVersion: Boolean;
  InstalledRaw: string;
  TargetRaw: string;
  Decision: Integer;
  Msg: string;
begin
  Result := True;
  TargetRaw := '{#AppVersion}';
  SubkeyExists := ReadExistingInstallInfo(HasDisplayVersion, InstalledRaw);
  Decision := EvaluateInstallDecision(SubkeyExists, HasDisplayVersion, InstalledRaw, TargetRaw);

  case Decision of
    DECISION_FRESH, DECISION_UPGRADE, DECISION_REINSTALL:
      Result := True;
    DECISION_DOWNGRADE:
      begin
        Msg :=
          '{#AppFullName} ' + InstalledRaw + ' is already installed.' + #13#10 + #13#10 +
          'Installing older version ' + TargetRaw + ' over a newer installation is blocked ' +
          'to protect your settings, history, and Undo recovery journal.' + #13#10 + #13#10 +
          'Your existing installation and user data in %LOCALAPPDATA%\FileOrganizer\ have ' +
          'not been modified.';
        SuppressibleMsgBox(Msg, mbError, MB_OK, IDOK);
        Result := False;
      end;
    DECISION_MISSING_META:
      begin
        if WizardSilent() then
        begin
          Result := False;
          Exit;
        end;
        Msg :=
          'An existing {#AppFullName} installation was detected, but its installed version ' +
          'metadata (DisplayVersion) is missing.' + #13#10 + #13#10 +
          'Automatic downgrade protection cannot verify whether ' + TargetRaw + ' is newer. ' +
          'Your user data in %LOCALAPPDATA%\FileOrganizer\ will not be deleted.' + #13#10 + #13#10 +
          'Do you want to continue anyway?';
        Result := SuppressibleMsgBox(Msg, mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES;
      end;
    DECISION_MALFORMED_INSTALLED:
      begin
        if WizardSilent() then
        begin
          Result := False;
          Exit;
        end;
        Msg :=
          'An existing {#AppFullName} installation reports an unrecognized version string: "' +
          InstalledRaw + '".' + #13#10 + #13#10 +
          'Automatic downgrade protection cannot compare it safely against ' + TargetRaw + '. ' +
          'Your user data in %LOCALAPPDATA%\FileOrganizer\ will not be deleted.' + #13#10 + #13#10 +
          'Do you want to continue anyway?';
        Result := SuppressibleMsgBox(Msg, mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES;
      end;
    DECISION_MALFORMED_TARGET:
      begin
        SuppressibleMsgBox(
          'This installer contains an invalid version string: "' + TargetRaw + '". Setup cannot continue.',
          mbCriticalError,
          MB_OK,
          IDOK
        );
        Result := False;
      end;
  end;
end;
