# Keeps ChatRite Dictate running. Restarts it if it crashes; a normal quit (exit code 0) stays quit.
$created = $false
$mutex = New-Object System.Threading.Mutex($true, 'Local\ChatRiteLenovoWatchdog', [ref]$created)
if (-not $created) { exit }
$py  = 'D:\AI-Server\Projects\ChatRiteLenovo\venv\Scripts\pythonw.exe'
$app = 'D:\AI-Server\Projects\ChatRiteLenovo\app\dictate.py'
while ($true) {
    $p = Start-Process -FilePath $py -ArgumentList "`"$app`"" -WorkingDirectory 'D:\AI-Server\Projects\ChatRiteLenovo\app' -PassThru -WindowStyle Hidden
    $p.WaitForExit()
    if ($p.ExitCode -eq 0) { break }
    Start-Sleep -Seconds 5
}
