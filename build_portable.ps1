# Builds dist/SmartSpine-portable-win64.zip from desktop/.
# Requires desktop/runtime/electron.exe (Electron runtime is not stored in git).
$ErrorActionPreference = 'Stop'

$root  = $PSScriptRoot
$src   = Join-Path $root 'desktop'
$out   = Join-Path $root 'dist'
$stage = Join-Path $out 'SmartSpine'

if (-not (Test-Path (Join-Path $src 'runtime\electron.exe'))) {
    throw 'desktop/runtime/electron.exe not found. Download the ready archive from Releases or add the Electron runtime to desktop/runtime.'
}

Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $stage | Out-Null

Copy-Item (Join-Path $src 'runtime') (Join-Path $stage 'runtime') -Recurse -Force
Copy-Item (Join-Path $src 'app')     (Join-Path $stage 'app')     -Recurse -Force

Get-ChildItem (Join-Path $stage 'app') -Filter 'selftest*' -ErrorAction SilentlyContinue | Remove-Item -Force

# Keep only the needed locales, saves about 45 MB.
$locales = Join-Path $stage 'runtime\locales'
if (Test-Path $locales) {
    $keep = @('ru.pak', 'en-US.pak', 'en-GB.pak', 'uk.pak')
    Get-ChildItem $locales -File | Where-Object { $keep -notcontains $_.Name } | Remove-Item -Force
}
Remove-Item (Join-Path $stage 'runtime\debug.log') -Force -ErrorAction SilentlyContinue

$launcher = '@echo off' + "`r`n" + 'start "" "%~dp0runtime\electron.exe" "%~dp0app"' + "`r`n"
Set-Content -Path (Join-Path $stage 'SmartSpine.bat') -Value $launcher -Encoding ASCII

$readme = @'
SmartSpine - posture control for PC users

Run: double-click SmartSpine.bat
Exit: right-click the tray icon -> Exit
Camera frames are processed locally; no internet is needed.
'@
Set-Content -Path (Join-Path $stage 'README.txt') -Value $readme -Encoding ASCII

$zip = Join-Path $out 'SmartSpine-portable-win64.zip'
Remove-Item $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path $stage -DestinationPath $zip -CompressionLevel Optimal

Write-Output ("built: " + $zip)
Write-Output ("size, MB: " + [math]::Round((Get-Item $zip).Length / 1MB, 1))
