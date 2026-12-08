; Instalador de Windows para PyLore (Inno Setup 6).
; Uso: iscc /DVersion=2.2.0 empaquetado\instalador.iss   (tras compilar dist\PyLore con PyInstaller)

#ifndef Version
  #define Version "2.2.0"
#endif

[Setup]
AppId={{6E0B7C2A-4A3B-4F5D-9C3E-5A1F0D2B7E11}
AppName=PyLore
AppVersion={#Version}
AppPublisher=jorgegutisego95
AppPublisherURL=https://github.com/jorgegutisego95/PyLore
AppSupportURL=https://github.com/jorgegutisego95/PyLore/issues
DefaultDirName={autopf}\PyLore
DefaultGroupName=PyLore
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=PyLore-{#Version}-Setup
SetupIconFile=icono.ico
UninstallDisplayIcon={app}\PyLore.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "escritorio"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"

[Files]
Source: "..\dist\PyLore\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\PyLore"; Filename: "{app}\PyLore.exe"
Name: "{group}\Desinstalar PyLore"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PyLore"; Filename: "{app}\PyLore.exe"; Tasks: escritorio

[Run]
Filename: "{app}\PyLore.exe"; Description: "Abrir PyLore"; Flags: nowait postinstall skipifsilent
