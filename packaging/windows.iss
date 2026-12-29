; Установщик для Windows: ставится в папку пользователя, прав администратора не просит.
; Его собирает build-windows.ps1.
#define Name "Учёт сидения"
#define Command "-I -m sit_tracker"

[Setup]
AppId=sit-tracker
AppName={#Name}
AppVersion={#Version}
AppPublisher=Гарипов Азамат
AppPublisherURL=https://github.com/garipovazamat/sit-tracker
UninstallDisplayName={#Name}
PrivilegesRequired=lowest
DefaultDirName={autopf}\sit-tracker
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
; Работающую программу Windows просит закончить так же, как при выходе из сеанса, и только если
; она не послушалась, обрывает.
CloseApplications=force
RestartApplications=no
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
OutputDir=..\dist
OutputBaseFilename=sit-tracker_{#Version}_windows_x64

[Languages]
Name: ru; MessagesFile: compiler:Languages\Russian.isl

[InstallDelete]
; Файлы прежней версии, которых в новой нет.
Type: filesandordirs; Name: "{app}\Lib"

[Files]
Source: "{#App}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\sit-tracker.exe"; Parameters: "{#Command}"; \
    Comment: "Напоминает вставать из-за компьютера и ведёт журнал сидения"; \
    IconFilename: "{sys}\timedate.cpl"

[Registry]
; Имя для уведомлений программа записывает сама.
Root: HKCU; Subkey: "Software\Classes\AppUserModelId\sit-tracker"; Flags: dontcreatekey uninsdeletekey

[Run]
Filename: "{app}\sit-tracker.exe"; Parameters: "{#Command}"; \
    Description: "{cm:LaunchProgram,{#Name}}"; Flags: nowait postinstall skipifsilent

[Code]
{ Работающая программа держит файл замка открытым, и удалить его нельзя. }
function InitializeUninstall: Boolean;
var
  LockFile: String;
begin
  LockFile := ExpandConstant('{localappdata}\sit-tracker\sit-tracker.lock');
  Result := True;
  while Result and FileExists(LockFile) and not DeleteFile(LockFile) do
    Result := SuppressibleMsgBox(
      'Программа работает. Выйдите из неё через меню иконки и нажмите «ОК».',
      mbError, MB_OKCANCEL, IDCANCEL) = IDOK;
end;
