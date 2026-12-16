[Setup]
AppName=Music Remote
AppVersion=1.8.1
DefaultDirName={localappdata}\Programs\MusicRemote
DefaultGroupName=Music Remote
PrivilegesRequired=lowest
AppMutex=MusicRemoteTray
OutputBaseFilename=MusicRemoteSetup

[Files]
Source: "dist\MusicRemote\*"; DestDir: "{app}"; Flags: recursesubdirs

[Icons]
Name: "{group}\Music Remote"; Filename: "{app}\MusicRemote.exe"

[Run]
Filename: "{app}\MusicRemote.exe"; Description: "Start Music Remote"; Flags: postinstall nowait

[Registry]
; remove what the app registered when it is uninstalled
Root: HKCU; Subkey: "Software\Google\Chrome\NativeMessagingHosts\com.musicremote.launcher"; Flags: dontcreatekey uninsdeletekey
Root: HKCU; Subkey: "Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.musicremote.launcher"; Flags: dontcreatekey uninsdeletekey
Root: HKCU; Subkey: "Software\Microsoft\Edge\NativeMessagingHosts\com.musicremote.launcher"; Flags: dontcreatekey uninsdeletekey
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "MusicRemote"; Flags: dontcreatekey uninsdeletevalue
