# One-step GitHub / local installer for AirPilot on Windows
param(
    [string]$RepoUrl = "https://github.com/Aakash-kashiyani/Airpilot.git",
    [string]$InstallDir = "$env:LOCALAPPDATA\AirPilotApp"
)

$ErrorActionPreference = "Stop"

# If run inside a cloned repo, install in-place; otherwise clone from GitHub first (supports irm ... | iex).
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "airpilot\main.py"))) {
    $TargetDir = $PSScriptRoot
} else {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Host "Git not found — downloading AirPilot source archive directly from GitHub..."
        $ZipUrl = ($RepoUrl -replace '\.git$', '') + "/archive/refs/heads/main.zip"
        $TmpZip = Join-Path $env:TEMP "airpilot-src.zip"
        $TmpExt = Join-Path $env:TEMP "airpilot-extract"
        Invoke-WebRequest -Uri $ZipUrl -OutFile $TmpZip -UseBasicParsing
        if (Test-Path $TmpExt) { Remove-Item -Recurse -Force $TmpExt }
        Expand-Archive -Path $TmpZip -DestinationPath $TmpExt -Force
        $Inner = Get-ChildItem $TmpExt -Directory | Select-Object -First 1
        if (Test-Path $InstallDir) { Remove-Item -Recurse -Force $InstallDir }
        Move-Item -Path $Inner.FullName -Destination $InstallDir
    } else {
        if (Test-Path (Join-Path $InstallDir ".git")) {
            git -C $InstallDir pull --ff-only
        } else {
            if (Test-Path $InstallDir) { Remove-Item -Recurse -Force $InstallDir }
            git clone $RepoUrl $InstallDir
        }
    }
    $TargetDir = $InstallDir
}

Write-Host "Installing AirPilot in $TargetDir ..."
$VenvDir = Join-Path $TargetDir ".venv"
if (-not (Test-Path $VenvDir)) {
    python -m venv $VenvDir
}
$Py = Join-Path $VenvDir "Scripts\python.exe"
$Pyw = Join-Path $VenvDir "Scripts\pythonw.exe"
& $Py -m pip install --upgrade pip
& $Py -m pip install -r (Join-Path $TargetDir "requirements.txt")
& $Py -m pip install --no-deps -e $TargetDir

# Create Desktop & Start Menu shortcuts so AirPilot launches like a normal Windows application
$WshShell = New-Object -ComObject WScript.Shell
$Links = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "AirPilot.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "AirPilot.lnk")
)
$IcoPath = Join-Path $TargetDir "assets\airpilot.ico"
foreach ($LinkPath in $Links) {
    $sc = $WshShell.CreateShortcut($LinkPath)
    $sc.TargetPath = $Pyw
    $sc.Arguments = "-m airpilot.main"
    $sc.WorkingDirectory = $TargetDir
    if (Test-Path $IcoPath) { $sc.IconLocation = $IcoPath }
    $sc.Description = "AirPilot — Voice & Vision Desktop Copilot"
    $sc.Save()
}

Write-Host "AirPilot installed! Launch from your Desktop shortcut ('AirPilot') or run: $TargetDir\run_windows.bat"
