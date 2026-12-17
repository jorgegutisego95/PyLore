; Instalador de Windows (Inno Setup 6). Lo compila packaging/build.py con la carpeta de PyInstaller:
;     ISCC /DVersion=X.Y.Z /DOrigen=<dist\PyLore> /DSalida=<dist> packaging\pylore.iss
;
; Se instala solo para el usuario, sin pedir administrador: así PyLore puede actualizarse a sí mismo.
; Los ajustes, claves, historial y traducciones van a la carpeta del usuario, no a la del programa:
; ni actualizar ni desinstalar los toca. (La versión portable guarda junto a PyLore.exe.)

#ifndef Version
  #error Falta /DVersion
#endif

[Setup]
; No cambiar nunca: es lo que permite reconocer la instalación anterior al actualizar.
AppId={{8F3C2A51-6B0E-4C7D-9A12-5E4B7D1C9F20}
AppName=PyLore
AppVersion={#Version}
AppVerName=PyLore {#Version}
AppPublisher=jorgegutisego95
AppPublisherURL=https://github.com/jorgegutisego95/PyLore
AppSupportURL=https://github.com/jorgegutisego95/PyLore/issues
DefaultDirName={localappdata}\Programs\PyLore
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
AppMutex=PyLore-en-marcha
CloseApplications=yes
UninstallDisplayIcon={app}\PyLore.exe
UninstallDisplayName=PyLore
SetupIconFile=icon.ico
OutputDir={#Salida}
OutputBaseFilename=PyLore-{#Version}-Windows-x64-Setup
Compression=lzma2
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; La carpeta interna de PyInstaller es solo del programa: se vacía para no mezclar versiones.
Type: filesandordirs; Name: "{app}\_internal"
; Instalada encima de una portable, debe guardar en la carpeta del usuario.
Type: files; Name: "{app}\portable.txt"

[Files]
Source: "{#Origen}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\PyLore"; Filename: "{app}\PyLore.exe"
Name: "{autodesktop}\PyLore"; Filename: "{app}\PyLore.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PyLore.exe"; Description: "{cm:LaunchProgram,PyLore}"; Flags: nowait postinstall skipifsilent
