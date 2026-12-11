[Setup]
AppName=Video Text Remover
AppVersion=1.0
DefaultDirName={autopf}\VideoTextRemover
DefaultGroupName=Video Text Remover
OutputDir=Output
OutputBaseFilename=VideoTextRemover-Setup
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\VideoTextRemover.exe

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Files]
Source: "dist\VideoTextRemover\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Video Text Remover"; Filename: "{app}\VideoTextRemover.exe"
Name: "{autodesktop}\Video Text Remover"; Filename: "{app}\VideoTextRemover.exe"

[Run]
Filename: "{app}\VideoTextRemover.exe"; Description: "Lancer Video Text Remover"; Flags: nowait postinstall skipifsilent
