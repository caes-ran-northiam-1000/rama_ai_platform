param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\RamaLaunchpad')
)
$ErrorActionPreference = 'Stop'
$PackageDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DescriptorPath = Join-Path $PackageDir 'RAMA-PLATFORM.json'
if (-not (Test-Path -LiteralPath $DescriptorPath -PathType Leaf)) {
    throw 'Rama platform descriptor is missing; use a current release package.'
}
try {
    $Descriptor = Get-Content -LiteralPath $DescriptorPath -Raw | ConvertFrom-Json
} catch {
    throw 'Rama platform descriptor is not valid JSON.'
}
$Architecture = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString().ToLowerInvariant()
if ($Architecture -eq 'x64') { $Architecture = 'x86_64' }
if ($Architecture -eq 'aarch64') { $Architecture = 'arm64' }
$ExpectedAssetName = if ($Architecture -eq 'arm64') {
    'RamaLaunchpad-windows-arm64.zip'
} else {
    'RamaLaunchpad-windows-x64.zip'
}
$SupportedArchitecture = @('x86_64', 'arm64') -contains $Architecture
$ValidSchemaVersion = ($Descriptor.schema_version -is [int]) -or ($Descriptor.schema_version -is [long])
if (-not $ValidSchemaVersion -or $Descriptor.schema_version -ne 1 -or
    $Descriptor.platform -ne 'windows' -or -not $SupportedArchitecture -or
    $Descriptor.architecture -ne $Architecture -or
    $Descriptor.asset_name -ne $ExpectedAssetName -or
    $Descriptor.application -ne 'RamaLaunchpad.exe' -or
    $Descriptor.updater -ne 'rama-launchpad-update.exe') {
    throw "Package platform descriptor does not match this Windows/$Architecture host."
}
if (Get-Process -Name 'RamaLaunchpad' -ErrorAction SilentlyContinue) { throw 'Close Rama Launchpad before installing.' }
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
