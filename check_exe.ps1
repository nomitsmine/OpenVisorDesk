# Opens the single-file .exe the way a person would, twice, and checks what it does. GitHub runs this after building.
# It unpacks to %LOCALAPPDATA%\OpenVisorDesk, so it refuses to run where the app is already in use.
$ErrorActionPreference = "Stop"
$exe = Get-ChildItem "$PSScriptRoot\dist\OpenVisorDesk-*.exe" | Sort-Object LastWriteTime | Select-Object -Last 1
$folder = "$env:LOCALAPPDATA\OpenVisorDesk"
if (Test-Path $folder) { throw "$folder already exists; not touching it." }

function Open-App {
    $run = Start-Process $exe.FullName -PassThru
    $title = ""
    [void]$run.Handle      # without this the exit code is lost
    $until = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $until) {
        $app = Get-Process pythonw -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -like "$folder\*" -and $_.MainWindowTitle -eq "OpenVisorDesk" }
        if ($app) { Write-Host "Window opened after $([int]((Get-Date) - $run.StartTime).TotalSeconds) s"; return $app }
        $run.Refresh()
        if ($run.HasExited -and $run.ExitCode -ne 0) { throw "The .exe stopped with code $($run.ExitCode)." }
        if (-not $run.HasExited -and $run.MainWindowTitle -ne $title) { $title = $run.MainWindowTitle; Write-Host "  .exe window: '$title'" }
        Start-Sleep -Milliseconds 300
    }
    throw "The app window did not appear."
}
function Close-App($app) {
    [void]$app.CloseMainWindow()
    if (-not $app.WaitForExit(15000)) { $app.Kill(); throw "The app did not close." }
}

Close-App (Open-App)
# A newer version replaces the program but keeps the settings.
Set-Content "$folder\app\setups.json" '{"Mine": {"screens": 2}}'
Set-Content "$folder\app\old.py" "# left over from an older version"
Set-Content "$folder\version.txt" "older"
Close-App (Open-App)
if (-not (Select-String -Quiet "Mine" "$folder\app\setups.json")) { throw "Settings were lost." }
if (Test-Path "$folder\app\old.py") { throw "Old program files were left behind." }
Write-Host "The single .exe works, and an update keeps the settings."
