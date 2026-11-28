; Inno Setup 6 — installeur Windows d'ArchiVision
; Compiler : "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" packaging\installer.iss
; Prérequis : avoir lancé build.bat (dossier dist\ArchiVision).

#define AppName "ArchiVision"
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#define AppPublisher "Votre organisation"

[Setup]
AppId={{8E1C2B7A-4F0D-4B8E-9C3A-6A2F1D5E7B90}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
OutputDir=..\dist\installer
OutputBaseFilename=ArchiVision-{#AppVersion}-setup
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
PrivilegesRequired=admin
WizardStyle=modern
UninstallDisplayIcon={app}\ArchiVision.exe

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer une icône sur le Bureau"; GroupDescription: "Raccourcis :"

[Files]
Source: "..\dist\ArchiVision\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Dirs]
; Bibliothèque partagée de la machine : tous les comptes Windows doivent pouvoir y écrire.
; L'accès aux vidéos est ensuite contrôlé par les comptes et rôles d'ArchiVision.
Name: "{commonappdata}\{#AppName}"; Permissions: users-modify

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\ArchiVision.exe"
Name: "{group}\Désinstaller {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\ArchiVision.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ArchiVision.exe"; Description: "Lancer {#AppName}"; Flags: nowait postinstall skipifsilent

; La désinstallation conserve volontairement {commonappdata}\ArchiVision (base, vignettes, modèles).
