@echo off
rem Copies the settings into the real %APPDATA%\ChatRite and records where that is.
if not exist "%APPDATA%\ChatRite" mkdir "%APPDATA%\ChatRite"
copy /Y "D:\AI-Server\Projects\ChatRiteLenovo\dictate.ini" "%APPDATA%\ChatRite\dictate.ini" >nul
echo %APPDATA% > "D:\AI-Server\Projects\ChatRiteLenovo\appdata-check.txt"
dir "%APPDATA%\ChatRite" >> "D:\AI-Server\Projects\ChatRiteLenovo\appdata-check.txt"
