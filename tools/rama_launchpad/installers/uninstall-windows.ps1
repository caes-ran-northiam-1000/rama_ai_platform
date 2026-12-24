param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\RamaLaunchpad')
)
$ErrorActionPreference = 'Stop'
if (Get-Process -Name 'RamaLaunchpad' -ErrorAction SilentlyContinue) { throw 'Close Rama Launchpad before uninstalling.' }
$ShortcutPath = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Rama Launchpad.lnk'
Remove-Item -LiteralPath $ShortcutPath -Force -ErrorAction SilentlyContinue
if (Test-Path -LiteralPath $InstallDir) {
    Remove-Item -LiteralPath $InstallDir -Recurse -Force
}
Write-Host 'Rama Launchpad application files removed. User data and repositories were not touched.'
