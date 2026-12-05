; SPDX-License-Identifier: GPL-3.0-or-later
; Copyright 2026 The Lux Acris authors
; No hard-coded fallback version: it would silently mislabel builds after a bump.
#ifndef AppVersion
  #error Build with scripts/build_installer.py, or pass /DAppVersion=<pyproject version>.
#endif
#ifndef BundleDir
  #define BundleDir "..\dist\bundle\LuxAcris"
#endif
; The list of the bundle's files that the next upgrade removes (installer/payload.iss). Without
; it an upgrade could not tell this install's files from a user's own in the same folder.
#if !FileExists(AddBackslash(BundleDir) + "installed-files.txt")
  #error The bundle has no installed-files.txt: build with scripts/build_installer.py.
#endif
; Video types the local player (LuxAcris.exe) offers to open. The only copy of this list:
; [Registry] and [Code] expand it. Must equal luxacris.local_media.ASSOCIATED_EXTENSIONS
; (tests/test_installer_build.py). Never .ts (TypeScript sources).
#define LocalExts ".mkv .mk3d .m2ts .mts .mp4 .m4v .mov .avi .webm .wmv .mpg .mpeg .vob .ogv .flv .3gp .m2t .tp .trp .m2p .mpe .evo .asf .wtv .rm .rmvb .3g2 .divx .qt .mxf .dv .f4v .ogm"
; The IDs Windows and the browsers key on, never shown as text. Equal to luxacris.app_ids (the
; registry root and data folder, the exe names), luxacris.app_identity (the AppUserModelIDs) and
; luxacris.browser_protocol (the host name): tests/test_installer_build.py.
#define Organization "LuxAcris"
#define RegistryRoot "Software\" + Organization
#define CapabilitiesKey RegistryRoot + "\LocalPlayerCapabilities"
; The Default Apps entry's value name under Software\RegisteredApplications.
#define RegisteredName "Lux Acris"
#define BrowserExe "LuxAcris-Browser.exe"
#define LocalExe "LuxAcris.exe"
#define BrowserAppId "LuxAcris.BrowserPlayer"
#define LocalAppId "LuxAcris.LocalPlayer"
#define HostName "com.luxacris.player"
#define LocalProgId "LuxAcris.LocalPlayer.Video"
; The folder entry's verb; an internal name, spelled like the ProgID.
#define LocalFolderVerb "Software\Classes\Directory\shell\LuxAcris.LocalPlayer.Play"
; Names shown in Windows.
; The product (both players: the uninstall entry, wizard, Start menu folder) and the local
; player are "Lux Acris"; the browser player and the browser extension are "Lux Acris for the
; browser" (luxacris/brand.py). Always two words where a user reads it.
#define AppTitle "Lux Acris"
#define YouTubeTitle "Lux Acris for the browser"
#define LocalTitle "Lux Acris"
#define GroupName "Lux Acris"

[Setup]
AppId={{CE122D64-91DB-4DEA-8F00-785F82988A2D}
AppName={#AppTitle}
AppVersion={#AppVersion}
AppPublisher={#AppTitle}
AppVerName={#AppTitle} {#AppVersion}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppTitle}
VersionInfoDescription={#AppTitle} Setup
; Fresh installs only: an upgrade stays in its previous folder (UsePreviousAppDir).
DefaultDirName={localappdata}\Programs\{#AppTitle}
DefaultGroupName={#GroupName}
; Always this group, never one an earlier install was given.
UsePreviousGroup=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=LuxAcris-Setup-{#AppVersion}-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
; Our own check instead (NextButtonClick): a warning only for a folder that already holds files.
DirExistsWarning=no
UninstallDisplayIcon={app}\{#BrowserExe}
#ifdef SetupIcon
; build_installer.py passes the Breakout icon it gives the launchers (scripts/app_icon.py).
SetupIconFile={#SetupIcon}
#endif
#ifdef WizardImages
; The Breakout mark, rendered by scripts/app_icon.py at each size Inno picks from (100-250 %
; scale): the installer's one brand image per page.
WizardImageFile={#WizardImages}
WizardSmallImageFile={#WizardSmallImages}
#endif
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
; Refreshes Explorer after the optional "Open with" registration changes.
ChangesAssociations=yes
InfoBeforeFile=extension-setup.txt
#ifdef SignTool
; build_installer.py --sign-command defines this tool with ISCC /S.
SignTool={#SignTool}
SignedUninstaller=yes
#endif

[Messages]
; One brand appearance per page (docs/dev/names.md, "Installer pages"): the Breakout mark
; (WizardImageFile on the last page, WizardSmallImageFile in every other page's header) and the
; name in the window caption ("Setup - Lux Acris <version>"), as the players show their mark in
; the window and their name in its title. So the page text says "the players", never [name].
; Inno's own wording otherwise (Default.isl); the Welcome page is off (DisableWelcomePage).
SelectDirDesc=Where should the players be installed?
SelectDirLabel3=Setup will install the players into the following folder.
SelectTasksLabel2=Select the additional tasks you would like Setup to perform, then click Next.
ReadyLabel1=Setup is now ready to install the players on your computer.
PreparingDesc=Setup is preparing to install the players on your computer.
InstallingLabel=Please wait while Setup installs the players on your computer.
FinishedHeadingLabel=Setup is complete
FinishedLabelNoIcons=Setup has finished installing the players on your computer.
FinishedLabel=Setup has finished installing the players on your computer. Open them from the Start menu.
FinishedRestartLabel=To complete the installation, Setup must restart your computer. Would you like to restart now?
FinishedRestartMessage=To complete the installation, Setup must restart your computer.%n%nWould you like to restart now?
WelcomeLabel1=Welcome to Setup
WelcomeLabel2=This will install the players on your computer.%n%nIt is recommended that you close all other applications before continuing.
PreviousInstallNotCompleted=The installation/removal of a previous program was not completed. You will need to restart your computer to complete that installation.%n%nAfter restarting your computer, run Setup again to complete the installation of the players.
PrepareToInstallNeedsRestart=Setup must restart your computer. After restarting your computer, run Setup again to complete the installation of the players.%n%nWould you like to restart now?

[Tasks]
Name: "edge"; Description: "Enable the Microsoft Edge connection"; GroupDescription: "Browser connections (add the extension after installation):"
Name: "chrome"; Description: "Enable the Google Chrome connection"; GroupDescription: "Browser connections (add the extension after installation):"
Name: "firefox"; Description: "Enable the Firefox connection"; GroupDescription: "Browser connections (add the extension after installation):"; Check: FirefoxInstalled
Name: "openwith"; Description: "Add the local-files player to ""Open with"" for video files (your default apps are not changed)"; GroupDescription: "Local files:"
Name: "folderentry"; Description: "Add ""Play with"" the local-files player to folders in Explorer"; GroupDescription: "Local files:"
Name: "desktop"; Description: "Create a desktop shortcut for the browser player"; GroupDescription: "Shortcuts:"; Flags: unchecked
Name: "desktoplocal"; Description: "Create a desktop shortcut for the local-files player"; GroupDescription: "Shortcuts:"; Flags: unchecked

[InstallDelete]
; Nothing in {app}: an upgrade removes the earlier install's files in [Code] (CurStepChanged,
; installer/payload.iss), by the list that install wrote, so files dropped by a newer build do
; not linger and a user's own files in the same folder stay.

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "firefox-native-host.json"; DestDir: "{app}"; Tasks: firefox; Flags: ignoreversion; AfterInstall: RecordFirefoxManifest

[UninstallDelete]
; The yt-dlp and Deno the player downloaded when the user asked, their updates, mpv updates and their check state
; (luxacris/component_updates.py, luxacris/deno_runtime.py, luxacris/mpv_updates.py).
; Player settings live in the registry and are kept; so are startup logs.
Type: filesandordirs; Name: "{localappdata}\{#Organization}\Updates"
Type: dirifempty; Name: "{localappdata}\{#Organization}"

[Icons]
; Both apps run as luxacris-core.exe; each sets its explicit AppUserModelID (luxacris.app_identity),
; and its shortcuts carry the same ID, so its taskbar button and pins are its own and a
; pinned button starts its launcher. Browser setup has none: it shows under the player's
; button, and a pin of that button starts the player.
Name: "{group}\{#YouTubeTitle}"; Filename: "{app}\{#BrowserExe}"; WorkingDir: "{app}"; AppUserModelID: "{#BrowserAppId}"
Name: "{group}\Browser setup"; Filename: "{app}\{#BrowserExe}"; Parameters: "--extension-setup"; WorkingDir: "{app}"
Name: "{autodesktop}\{#YouTubeTitle}"; Filename: "{app}\{#BrowserExe}"; Tasks: desktop; WorkingDir: "{app}"; AppUserModelID: "{#BrowserAppId}"
Name: "{group}\{#LocalTitle}"; Filename: "{app}\{#LocalExe}"; WorkingDir: "{app}"; AppUserModelID: "{#LocalAppId}"
Name: "{autodesktop}\{#LocalTitle}"; Filename: "{app}\{#LocalExe}"; Tasks: desktoplocal; WorkingDir: "{app}"; AppUserModelID: "{#LocalAppId}"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Edge\NativeMessagingHosts\{#HostName}"; ValueType: string; ValueName: ""; ValueData: "{app}\edge-native-host.json"; Tasks: edge
Root: HKCU; Subkey: "Software\Google\Chrome\NativeMessagingHosts\{#HostName}"; ValueType: string; ValueName: ""; ValueData: "{app}\chrome-native-host.json"; Tasks: chrome
Root: HKCU; Subkey: "Software\Mozilla\NativeMessagingHosts\{#HostName}"; ValueType: string; ValueName: ""; ValueData: "{app}\firefox-native-host.json"; Tasks: firefox
; "Open with" for the local player, per user. Only adds a choice: never the
; default value of a .ext key and never UserChoice, so default apps stay as
; they are. Removed by RemoveOwnFileAssociations ([Code]), never by flags.
Root: HKCU; Subkey: "Software\Classes\{#LocalProgId}"; ValueType: string; ValueName: ""; ValueData: "Video (Lux Acris)"; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\{#LocalProgId}\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#LocalExe},0"; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\{#LocalProgId}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#LocalExe}"" ""%1"""; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\Applications\{#LocalExe}"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "{#LocalTitle}"; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\Applications\{#LocalExe}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#LocalExe}"" ""%1"""; Tasks: openwith
; Default Apps capabilities. Not {#RegistryRoot}\LocalPlayer: that is the player's settings key.
Root: HKCU; Subkey: "{#CapabilitiesKey}"; ValueType: string; ValueName: "ApplicationName"; ValueData: "{#LocalTitle}"; Tasks: openwith
Root: HKCU; Subkey: "{#CapabilitiesKey}"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "Plays local video files, Blu-ray and UHD remuxes among them, with GPU picture processing."; Tasks: openwith
Root: HKCU; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "{#RegisteredName}"; ValueData: "{#CapabilitiesKey}"; Tasks: openwith
; Per extension, expanded from LocalExts. An empty string value in OpenWithProgids
; (ValueType: none would create only the key, not the value).
#define LocalRest LocalExts + " "
#sub LocalExtension
  #define Ext Copy(LocalRest, 1, Pos(" ", LocalRest) - 1)
Root: HKCU; Subkey: "Software\Classes\{#Ext}\OpenWithProgids"; ValueType: string; ValueName: "{#LocalProgId}"; ValueData: ""; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\Applications\{#LocalExe}\SupportedTypes"; ValueType: string; ValueName: "{#Ext}"; ValueData: ""; Tasks: openwith
Root: HKCU; Subkey: "{#CapabilitiesKey}\FileAssociations"; ValueType: string; ValueName: "{#Ext}"; ValueData: "{#LocalProgId}"; Tasks: openwith
#endsub
#for {LocalRest; Len(LocalRest) > 0; LocalRest = Copy(LocalRest, Pos(" ", LocalRest) + 1)} LocalExtension
; "Play with Lux Acris" on a folder's right-click menu (Windows 11: under Show more options): the
; folder and its subfolders become the playlist. A verb key of its own, per user; removed by
; RemoveOwnFolderEntry ([Code]) when it starts this installation's player, never by flags.
Root: HKCU; Subkey: "{#LocalFolderVerb}"; ValueType: string; ValueName: ""; ValueData: "Play with {#LocalTitle}"; Tasks: folderentry
Root: HKCU; Subkey: "{#LocalFolderVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#LocalExe},0"; Tasks: folderentry
Root: HKCU; Subkey: "{#LocalFolderVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Tasks: folderentry
Root: HKCU; Subkey: "{#LocalFolderVerb}\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#LocalExe}"" ""%1"""; Tasks: folderentry

[Run]
Filename: "{app}\{#BrowserExe}"; Parameters: "--extension-setup"; Description: "Open the browser extension setup guide (recommended)"; Flags: nowait postinstall skipifsilent

[Code]
#include "payload.iss"

const
  LocalExts = '{#LocalExts}';
  LocalProgId = '{#LocalProgId}';
  BrowserLauncher = '{#BrowserExe}';
  LocalLauncher = '{#LocalExe}';
  HostName = '{#HostName}';
  LocalApplicationKey = 'Software\Classes\Applications\{#LocalExe}';
  LocalFolderVerbKey = '{#LocalFolderVerb}';
  LocalCapabilitiesKey = '{#CapabilitiesKey}';
  LocalRegisteredName = '{#RegisteredName}';
  SHCNE_ASSOCCHANGED = $08000000;
  SHCNF_IDLIST = 0;

// Setup notifies Explorer once when it finishes (ChangesAssociations), which
// can come before [Code] removes the "Open with" entries; removal notifies itself.
procedure SHChangeNotify(EventId: Integer; Flags: Cardinal; Item1, Item2: Integer);
  external 'SHChangeNotify@shell32.dll stdcall';

function StopPlayer: Boolean;
var
  ExitCode: Integer;
  Launcher: String;
begin
  Launcher := ExpandConstant('{app}\') + BrowserLauncher;
  Result := True;
  if FileExists(Launcher) then
    Result := Exec(Launcher, '--shutdown', ExpandConstant('{app}'), SW_HIDE,
                   ewWaitUntilTerminated, ExitCode) and (ExitCode = 0);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not StopPlayer then
    Result := 'Close both players and their browser connection, then retry installation.';
end;

function FirefoxIn(Root: Integer): Boolean;
var
  Exe: String;
begin
  Result := RegQueryStringValue(Root, 'Software\Microsoft\Windows\CurrentVersion\App Paths\firefox.exe', '', Exe)
            and FileExists(RemoveQuotes(Exe));
end;

function FirefoxInstalled: Boolean;
begin
  Result := FirefoxIn(HKCU64) or FirefoxIn(HKLM64) or FirefoxIn(HKCU32) or FirefoxIn(HKLM32);
end;

procedure RecordFirefoxManifest;
begin
  if not SaveStringToFile(ExpandConstant('{app}\') + PayloadManifest, 'firefox-native-host.json' + #13#10, True) then
    RaiseException('Could not record the installed Firefox connection.');
end;

procedure RemoveOwnConnection(Vendor, Browser: String);
var
  Key, Value: String;
begin
  Key := 'Software\' + Vendor + '\NativeMessagingHosts\' + HostName;
  if RegQueryStringValue(HKCU, Key, '', Value) then
    if CompareText(Value, ExpandConstant('{app}\') + Browser + '-native-host.json') = 0 then
    begin
      RegDeleteValue(HKCU, Key, '');
      RegDeleteKeyIfEmpty(HKCU, Key);
    end;
end;

function StartsOwnLocalPlayer(Key: String): Boolean;
var
  Command: String;
begin
  Result := RegQueryStringValue(HKCU, Key + '\shell\open\command', '', Command) and
            (Pos(Lowercase('"' + ExpandConstant('{app}\') + LocalLauncher + '"'), Lowercase(Command)) = 1);
end;

// Only this installation's registration: its ProgID command starts this
// folder's LuxAcris.exe. Another copy's registration is left alone. When the
// ProgID is already gone, the Applications entry's command decides instead.
function OwnsFileAssociations: Boolean;
begin
  if RegKeyExists(HKCU, 'Software\Classes\' + LocalProgId) then
    Result := StartsOwnLocalPlayer('Software\Classes\' + LocalProgId)
  else
    Result := StartsOwnLocalPlayer(LocalApplicationKey);
end;

procedure RemoveOwnFileAssociations;
var
  Rest, Ext, Key, Value: String;
  Space: Integer;
begin
  if not OwnsFileAssociations then
    Exit;
  Rest := LocalExts + ' ';
  while Rest <> '' do
  begin
    Space := Pos(' ', Rest);
    Ext := Copy(Rest, 1, Space - 1);
    Rest := Copy(Rest, Space + 1, Length(Rest));
    if Ext <> '' then
    begin
      Key := 'Software\Classes\' + Ext + '\OpenWithProgids';
      RegDeleteValue(HKCU, Key, LocalProgId);
      RegDeleteKeyIfEmpty(HKCU, Key);
      RegDeleteKeyIfEmpty(HKCU, 'Software\Classes\' + Ext);
    end;
  end;
  if RegQueryStringValue(HKCU, 'Software\RegisteredApplications', LocalRegisteredName, Value) then
    if CompareText(Value, LocalCapabilitiesKey) = 0 then
      RegDeleteValue(HKCU, 'Software\RegisteredApplications', LocalRegisteredName);
  RegDeleteKeyIncludingSubkeys(HKCU, LocalCapabilitiesKey);
  RegDeleteKeyIncludingSubkeys(HKCU, LocalApplicationKey);
  // Last: the ProgID is what marks the rest as ours, so a partial removal is retried.
  RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Classes\' + LocalProgId);
  SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, 0, 0);
end;

procedure RemoveOwnFolderEntry;
// The folder entry, only when its command starts this installation's LuxAcris.exe:
// another copy's entry is left alone.
var
  Command: String;
begin
  if RegQueryStringValue(HKCU, LocalFolderVerbKey + '\command', '', Command) and
     (Pos(Lowercase('"' + ExpandConstant('{app}\') + LocalLauncher + '"'), Lowercase(Command)) = 1) then
    RegDeleteKeyIncludingSubkeys(HKCU, LocalFolderVerbKey);
end;

function UpgradingInPlace: Boolean;
begin
  Result := (WizardForm.PrevAppDir <> '') and
            (CompareText(RemoveBackslashUnlessRoot(WizardForm.PrevAppDir),
                         RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) = 0);
end;

// First install into a folder that already holds files: say what happens to them. Setup keeps
// them; same-named files are replaced. Silent installs go ahead only with /SUPPRESSMSGBOXES (the default answer is then Yes);
// without it the box still shows.
function NextButtonClick(CurPageID: Integer): Boolean;
var
  Dir: String;
begin
  Result := True;
  if CurPageID <> wpSelectDir then
    Exit;
  Dir := RemoveBackslashUnlessRoot(WizardDirValue);
  if (WizardForm.PrevAppDir <> '') and (CompareText(RemoveBackslashUnlessRoot(WizardForm.PrevAppDir), Dir) = 0) then
    Exit;
  if DirExists(Dir) and FolderHasEntries(Dir) then
    Result := SuppressibleMsgBox('This folder already contains files:' + #13#10 + #13#10 + Dir + #13#10 + #13#10 +
      'Setup keeps them, and upgrades and uninstall remove only the files Setup installed. ' +
      'Files with the same names as the players'' files are replaced.' + #13#10 + #13#10 +
      'Install into this folder anyway?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDYES) = IDYES;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  // Upgrade: the earlier install's own files go before the new ones are copied (payload.iss).
  if (CurStep = ssInstall) and UpgradingInPlace then
    RemovePreviousPayload(ExpandConstant('{app}'));
  // A browser left unselected on upgrade must stop launching this copy.
  if CurStep = ssPostInstall then
  begin
    if not WizardIsTaskSelected('edge') then
      RemoveOwnConnection('Microsoft\Edge', 'edge');
    if not WizardIsTaskSelected('chrome') then
      RemoveOwnConnection('Google\Chrome', 'chrome');
    if not WizardIsTaskSelected('firefox') then
      RemoveOwnConnection('Mozilla', 'firefox');
    // Likewise "Open with" left unselected on upgrade.
    if not WizardIsTaskSelected('openwith') then
      RemoveOwnFileAssociations;
    if not WizardIsTaskSelected('folderentry') then
      RemoveOwnFolderEntry;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    if not StopPlayer then
      RaiseException('Close both players and their browser connection, then try uninstalling again.' + #13#10 +
        'If a player does not close, end luxacris-core.exe in Task Manager.');
    RemoveOwnConnection('Microsoft\Edge', 'edge');
    RemoveOwnConnection('Google\Chrome', 'chrome');
    RemoveOwnConnection('Mozilla', 'firefox');
    RemoveOwnFileAssociations;
    RemoveOwnFolderEntry;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  // Set as the last page shows: Inno picks its own finished text then (shortcuts made, restart needed).
  // With a restart asked for, Inno's restart text stays. The page's brand is its Breakout image
  // ([Messages]): the text says "the players".
  if (CurPageID = wpFinished) and not WizardForm.YesRadio.Visible then
  begin
    WizardForm.FinishedLabel.Caption := 'Both players are installed.' + #13#10 + #13#10 +
      'Add the browser extension using the guide below. Then refresh YouTube and turn on the switch next to the gear.' + #13#10 + #13#10 +
      'Web videos play through yt-dlp, a separate program that is not included (some sites also need Deno, not included either): use your own copies, or download them in Browser setup.';
    WizardForm.AdjustLabelHeight(WizardForm.FinishedLabel);
    WizardForm.RunList.Top := WizardForm.FinishedLabel.Top + WizardForm.FinishedLabel.Height + ScaleY(12);
  end;
end;

#ifdef PreprocessedFile
// Tests pass /DPreprocessedFile=<path> to check the expanded script.
#expr SaveToFile(PreprocessedFile)
#endif
