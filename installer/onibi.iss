[Setup]
AppId={{78F12A51-AC22-4E29-A668-C6D9876A2B10}
AppName=Onibi
AppVersion=0.1.78
AppPublisher=Onibi
DefaultDirName={localappdata}\Programs\Onibi
DefaultGroupName=Onibi
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release
OutputBaseFilename=Onibi-0.1.78-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\Onibi.exe

[Files]
Source: "..\dist\Onibi\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs


[Icons]
Name: "{group}\Onibi - Check Nioh 2"; Filename: "{cmd}"; Parameters: "/K """"{app}\Onibi.exe"" probe"""; WorkingDir: "{app}"
Name: "{group}\Onibi - Self-test"; Filename: "{cmd}"; Parameters: "/K """"{app}\Onibi.exe"" self-test"""; WorkingDir: "{app}"
Name: "{group}\Onibi - Mascot preview"; Filename: "{app}\mascot\demo.html"; WorkingDir: "{app}\mascot"
Name: "{group}\Onibi - Identify game build"; Filename: "{cmd}"; Parameters: "/K """"{app}\Onibi.exe"" probe --fingerprint"""; WorkingDir: "{app}"
Name: "{group}\Onibi - Inventory demo"; Filename: "{cmd}"; Parameters: "/K """"{app}\Onibi.exe"" inventory-demo"""; WorkingDir: "{app}"
Name: "{group}\Onibi - Gear demo"; Filename: "{cmd}"; Parameters: "/K """"{app}\Onibi.exe"" gear-demo"""; WorkingDir: "{app}"
Name: "{group}\Onibi - Character demo"; Filename: "{cmd}"; Parameters: "/K """"{app}\Onibi.exe"" character-demo"""; WorkingDir: "{app}"
Name: "{group}\Onibi - Set planner demo"; Filename: "{cmd}"; Parameters: "/K """"{app}\Onibi.exe"" planner-demo"""; WorkingDir: "{app}"
Name: "{group}\Onibi - Companion preview"; Filename: "{app}\dashboard.html"; WorkingDir: "{app}"
Name: "{group}\Onibi - Floating companion"; Filename: "{app}\Onibi.exe"; Parameters: "companion-preview"; WorkingDir: "{app}"
