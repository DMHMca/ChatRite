' Starts the ChatRite Dictate watchdog with no visible window.
CreateObject("WScript.Shell").Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""D:\AI-Server\Projects\ChatRiteLenovo\watchdog.ps1""", 0, False
