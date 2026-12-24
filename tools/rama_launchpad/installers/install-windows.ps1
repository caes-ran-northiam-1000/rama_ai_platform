param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\RamaLaunchpad')
)
$ErrorActionPreference = 'Stop'
if (Get-Process -Name 'RamaLaunchpad' -ErrorAction SilentlyContinue) { throw 'Close Rama Launchpad before installing.' }
$PackageDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppSource = Join-Path $PackageDir 'RamaLaunchpad.exe'
$UpdaterSource = Join-Path $PackageDir 'rama-launchpad-update.exe'
if (-not (Test-Path -LiteralPath $AppSource -PathType Leaf)) { throw 'RamaLaunchpad.exe is missing.' }
if (-not (Test-Path -LiteralPath $UpdaterSource -PathType Leaf)) { throw 'rama-launchpad-update.exe is missing.' }

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$Stage = Join-Path $InstallDir ('.install-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $Stage | Out-Null
try {
    Copy-Item -LiteralPath $AppSource -Destination (Join-Path $Stage 'RamaLaunchpad.exe')
    Copy-Item -LiteralPath $UpdaterSource -Destination (Join-Path $Stage 'rama-launchpad-update.exe')
    $Uninstaller = Join-Path $PackageDir 'uninstall.ps1'
    if (Test-Path -LiteralPath $Uninstaller -PathType Leaf) {
        Copy-Item -LiteralPath $Uninstaller -Destination (Join-Path $Stage 'uninstall.ps1')
    }
    foreach ($Name in @('RamaLaunchpad.exe', 'rama-launchpad-update.exe', 'uninstall.ps1')) {
        if (-not (Test-Path -LiteralPath (Join-Path $Stage $Name) -PathType Leaf)) { continue }
        $Target = Join-Path $InstallDir $Name
        $Backup = "$Target.previous"
        if (Test-Path -LiteralPath $Target -PathType Leaf) {
            Copy-Item -LiteralPath $Target -Destination "$Backup.tmp" -Force
            Move-Item -LiteralPath "$Backup.tmp" -Destination $Backup -Force
        }
        try {
            Move-Item -LiteralPath (Join-Path $Stage $Name) -Destination $Target -Force
        } catch {
            throw "Could not replace $Name. Close Rama Launchpad and retry. $($_.Exception.Message)"
        }
    }
    $StartMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
    New-Item -ItemType Directory -Force -Path $StartMenu | Out-Null
    $ShortcutPath = Join-Path $StartMenu 'Rama Launchpad.lnk'
    $Shell = New-Object -ComObject WScript.Shell
    $Shortcut = $Shell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = Join-Path $InstallDir 'RamaLaunchpad.exe'
    $Shortcut.WorkingDirectory = $InstallDir
    $Shortcut.Description = 'Launch the Rama AI platform'
    $Shortcut.Save()
    Write-Host "Rama Launchpad installed to $InstallDir"
} finally {
    Remove-Item -LiteralPath $Stage -Recurse -Force -ErrorAction SilentlyContinue
}
