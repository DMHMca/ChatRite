@echo off
rem Installs the ChatRite (polish) script into its real folders, set to the cloud engine, and starts it.
if not exist "%LOCALAPPDATA%\ChatRite" mkdir "%LOCALAPPDATA%\ChatRite"
if not exist "%APPDATA%\ChatRite" mkdir "%APPDATA%\ChatRite"
copy /Y "D:\AI-Server\Projects\ChatRiteLenovo\app\cleanup.ahk" "%LOCALAPPDATA%\ChatRite\cleanup.ahk" >nul
if not exist "%APPDATA%\ChatRite\settings.ini" (
  >  "%APPDATA%\ChatRite\settings.ini" echo [Tidy]
  >> "%APPDATA%\ChatRite\settings.ini" echo Engine=cloud
)
start "" "%LOCALAPPDATA%\Programs\AutoHotkey\v2\AutoHotkey64.exe" "%LOCALAPPDATA%\ChatRite\cleanup.ahk"
