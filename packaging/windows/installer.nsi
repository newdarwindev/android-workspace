Unicode true
Name "Android Workspace"
OutFile "${OUTPUT_FILE}"
InstallDir "$LOCALAPPDATA\Programs\Android Workspace"
InstallDirRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "InstallLocation"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64
ShowInstDetails show
ShowUninstDetails show

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "nsDialogs.nsh"
!include "WinMessages.nsh"
!include "x64.nsh"
!include "${PAYLOAD_INCLUDE}"
!insertmacro GetOptions

!define MUI_ABORTWARNING
!define MUI_ICON "${NSISDIR}\Contrib\Graphics\Icons\modern-install.ico"
!define MUI_UNICON "${NSISDIR}\Contrib\Graphics\Icons\modern-uninstall.ico"
!define MUI_WELCOMEPAGE_TITLE "Android Workspace ${PRODUCT_VERSION}"
!define MUI_WELCOMEPAGE_TEXT "Install Android Workspace for your Windows account, or choose an all-users installation. App settings and local pairing data stay in your account's Local AppData."
!define MUI_FINISHPAGE_RUN "$INSTDIR\AndroidWorkspace.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Launch Android Workspace"

Var AllUsers
Var DesktopShortcut
Var VerifyFresh
Var ScopeDialog
Var CurrentRadio
Var AllRadio
Var DesktopCheck
Var Option

VIProductVersion "${VERSION_FILE}"
VIAddVersionKey /LANG=1033 "ProductName" "Android Workspace"
VIAddVersionKey /LANG=1033 "FileDescription" "Android Workspace installer"
VIAddVersionKey /LANG=1033 "ProductVersion" "${PRODUCT_VERSION}"
VIAddVersionKey /LANG=1033 "FileVersion" "${PRODUCT_VERSION}"
VIAddVersionKey /LANG=1033 "LegalCopyright" "Copyright Android Workspace contributors"

!insertmacro MUI_PAGE_WELCOME
Page custom ScopePageCreate ScopePageLeave
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "Android Workspace requires 64-bit Windows."
    Abort
  ${EndIf}
  StrCpy $AllUsers 0
  StrCpy $DesktopShortcut 0
  StrCpy $VerifyFresh 0
  ${GetOptions} $CMDLINE "/VERIFY-FRESH" $Option
  ${IfNot} ${Errors}
    StrCpy $VerifyFresh 1
  ${EndIf}
  ${GetOptions} $CMDLINE "/ALLUSERS" $Option
  ${IfNot} ${Errors}
    StrCpy $AllUsers 1
  ${EndIf}
  ${GetOptions} $CMDLINE "/DESKTOP" $Option
  ${IfNot} ${Errors}
    StrCpy $DesktopShortcut 1
  ${EndIf}
  ${If} $VerifyFresh == 1
    ${If} $AllUsers == 1
      MessageBox MB_ICONSTOP "The fresh verification install is current-user only."
      Abort
    ${EndIf}
    ReadRegStr $Option HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "InstallLocation"
    ${If} $Option != ""
      MessageBox MB_ICONSTOP "An Android Workspace installation already exists for this user. No files were changed."
      Abort
    ${EndIf}
    ReadRegStr $Option HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "InstallLocation"
    ${If} $Option != ""
      MessageBox MB_ICONSTOP "An all-users Android Workspace installation already exists. No files were changed."
      Abort
    ${EndIf}
    IfFileExists "$INSTDIR\." 0 verify_fresh_dir_empty
      MessageBox MB_ICONSTOP "The requested verification directory already exists. No files were changed."
      Abort
    verify_fresh_dir_empty:
    StrCpy $AllUsers 0
    StrCpy $DesktopShortcut 0
    SetShellVarContext current
    Return
  ${EndIf}
  ${If} $AllUsers == 1
    StrCpy $INSTDIR "$PROGRAMFILES64\Android Workspace"
  ${Else}
    ReadRegStr $Option HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "InstallLocation"
    ${If} $Option != ""
      StrCpy $INSTDIR $Option
    ${Else}
      ReadRegStr $Option HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "InstallLocation"
      ${If} $Option != ""
        StrCpy $AllUsers 1
        StrCpy $INSTDIR $Option
      ${Else}
        StrCpy $INSTDIR "$LOCALAPPDATA\Programs\Android Workspace"
      ${EndIf}
    ${EndIf}
  ${EndIf}
FunctionEnd

Function ScopePageCreate
  nsDialogs::Create 1018
  Pop $ScopeDialog
  ${If} $ScopeDialog == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 24u "Choose who can use this installation:"
  Pop $0
  ${NSD_CreateRadioButton} 0 34u 100% 18u "Just me (recommended)"
  Pop $CurrentRadio
  ${NSD_CreateRadioButton} 0 58u 100% 18u "Anyone who uses this computer (administrator permission required)"
  Pop $AllRadio
  ${NSD_CreateCheckbox} 0 94u 100% 18u "Create a desktop shortcut"
  Pop $DesktopCheck
  ${If} $AllUsers == 1
    ${NSD_Check} $AllRadio
  ${Else}
    ${NSD_Check} $CurrentRadio
  ${EndIf}
  ${If} $DesktopShortcut == 1
    ${NSD_Check} $DesktopCheck
  ${EndIf}
  nsDialogs::Show
FunctionEnd

Function ScopePageLeave
  ${NSD_GetState} $AllRadio $AllUsers
  ${NSD_GetState} $DesktopCheck $DesktopShortcut
  ${If} $AllUsers == ${BST_CHECKED}
    StrCpy $AllUsers 1
    UserInfo::GetAccountType
    Pop $0
    ${If} $0 != "Admin"
      StrCpy $Option "/ALLUSERS /S"
      ${If} $DesktopShortcut == ${BST_CHECKED}
        StrCpy $Option "$Option /DESKTOP"
      ${EndIf}
      ClearErrors
      ExecShell "runas" "$EXEPATH" $Option
      ${If} ${Errors}
        MessageBox MB_ICONEXCLAMATION "Windows did not start the elevated installer. No files were changed. You can continue with a current-user installation."
        StrCpy $AllUsers 0
        ${NSD_Check} $CurrentRadio
        Abort
      ${EndIf}
      Quit
    ${EndIf}
    SetShellVarContext all
    StrCpy $INSTDIR "$PROGRAMFILES64\Android Workspace"
  ${Else}
    StrCpy $AllUsers 0
    SetShellVarContext current
    StrCpy $INSTDIR "$LOCALAPPDATA\Programs\Android Workspace"
  ${EndIf}
FunctionEnd

Section "Android Workspace" InstallSection
  SetRegView 64
  ${If} $AllUsers == 1
    SetShellVarContext all
  ${Else}
    SetShellVarContext current
  ${EndIf}
  CreateDirectory "$INSTDIR"
  !insertmacro InstallPayload
  WriteUninstaller "$INSTDIR\uninstall.exe"
  CreateDirectory "$SMPROGRAMS\Android Workspace"
  CreateShortcut "$SMPROGRAMS\Android Workspace\Android Workspace.lnk" "$INSTDIR\AndroidWorkspace.exe"
  ${If} $DesktopShortcut == ${BST_CHECKED}
    CreateShortcut "$DESKTOP\Android Workspace.lnk" "$INSTDIR\AndroidWorkspace.exe"
  ${EndIf}
  ${If} $AllUsers == 1
    WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "DisplayName" "Android Workspace"
    WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "DisplayVersion" "${PRODUCT_VERSION}"
    WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "InstallLocation" "$INSTDIR"
    WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "UninstallString" '"$INSTDIR\uninstall.exe"'
    WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "NoModify" 1
    WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "NoRepair" 1
  ${Else}
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "DisplayName" "Android Workspace"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "DisplayVersion" "${PRODUCT_VERSION}"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "UninstallString" '"$INSTDIR\uninstall.exe"'
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "NoModify" 1
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "NoRepair" 1
  ${EndIf}
SectionEnd

Function un.onInit
  SetRegView 64
  ReadRegStr $0 HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace" "InstallLocation"
  ${If} $0 == $INSTDIR
    SetShellVarContext all
    StrCpy $AllUsers 1
    UserInfo::GetAccountType
    Pop $1
    ${If} $1 != "Admin"
      ClearErrors
      ExecShell "runas" "$EXEPATH"
      ${If} ${Errors}
        MessageBox MB_ICONEXCLAMATION "Windows did not start the elevated uninstaller. No files were changed."
      ${EndIf}
      Quit
    ${EndIf}
  ${Else}
    SetShellVarContext current
    StrCpy $AllUsers 0
  ${EndIf}
FunctionEnd

Section "Uninstall"
  SetRegView 64
  !insertmacro RemovePayload
  Delete "$INSTDIR\uninstall.exe"
  Delete "$SMPROGRAMS\Android Workspace\Android Workspace.lnk"
  RMDir "$SMPROGRAMS\Android Workspace"
  Delete "$DESKTOP\Android Workspace.lnk"
  ${If} $AllUsers == 1
    DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace"
  ${Else}
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AndroidWorkspace"
  ${EndIf}
  RMDir "$INSTDIR"
SectionEnd
