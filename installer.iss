; Inno Setup Script for AI CPU Carbon Footprint Analyzer
; Compile with Inno Setup Compiler (ISCC.exe) after running build_exe.bat

[Setup]
AppId={{8F4C2E1A-9B3D-4A7C-B1E2-3D4F5A6B7C8D}
AppName=AI CPU Carbon Footprint Analyzer
AppVersion=1.0.0
AppPublisher=Dhina
UninstallDisplayName=AI CPU Carbon Footprint Analyzer
UninstallDisplayIcon={app}\CarbonFootprintAnalyzer.exe
CreateUninstallRegKey=yes
DefaultDirName={autopf}\CarbonFootprintAnalyzer
DefaultGroupName=AI CPU Carbon Footprint Analyzer
OutputDir=dist
OutputBaseFilename=CarbonFootprintAnalyzer_Setup
SetupIconFile=reference\WattSeal\resources\icon.ico
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\CarbonFootprintAnalyzer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\AI CPU Carbon Footprint Analyzer"; Filename: "{app}\CarbonFootprintAnalyzer.exe"
Name: "{autodesktop}\AI CPU Carbon Footprint Analyzer"; Filename: "{app}\CarbonFootprintAnalyzer.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\CarbonFootprintAnalyzer.exe"; Description: "{cm:LaunchProgram,AI CPU Carbon Footprint Analyzer}"; Flags: nowait postinstall skipifsilent
