[Setup]
AppId={{78F12A51-AC22-4E29-A668-C6D9876A2B10}
AppName=Onibi
AppVersion=0.1.0
AppPublisher=Onibi
DefaultDirName={localappdata}\Programs\Onibi
DefaultGroupName=Onibi
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release
OutputBaseFilename=Onibi-0.1.0-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\Onibi.exe

[Files]
Source: "..\dist\Onibi\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Onibi - Check Nioh 2"; Filename: "{cmd}"; Parameters: "/K """"{app}\Onibi.exe"" probe"""; WorkingDir: "{app}"
Name: "{group}\Onibi - Self-test"; Filename: "{cmd}"; Parameters: "/K """"{app}\Onibi.exe"" self-test"""; WorkingDir: "{app}"
