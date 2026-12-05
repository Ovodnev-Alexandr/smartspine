$ErrorActionPreference = 'Stop'
$src = $PSScriptRoot
$install = Join-Path $env:LOCALAPPDATA 'SmartSpine'

if (Test-Path $install) { Remove-Item $install -Recurse -Force }
New-Item -ItemType Directory -Path $install | Out-Null

Copy-Item (Join-Path $src 'runtime') (Join-Path $install 'runtime') -Recurse -Force
Copy-Item (Join-Path $src 'app') (Join-Path $install 'app') -Recurse -Force

$appCopy = Join-Path $install 'app'
Get-ChildItem $appCopy -Filter 'selftest*' -ErrorAction SilentlyContinue | Remove-Item -Force

# Оставляем только русский и английский языки — экономит ~45 МБ
$locales = Join-Path $install 'runtime\locales'
if (Test-Path $locales) {
  $keep = @('ru.pak', 'en-US.pak', 'en-GB.pak', 'uk.pak')
  Get-ChildItem $locales -File | Where-Object { $keep -notcontains $_.Name } | Remove-Item -Force
}
Remove-Item (Join-Path $install 'runtime\debug.log') -Force -ErrorAction SilentlyContinue

$ws = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'SmartSpine.lnk'
$lnk = $ws.CreateShortcut($lnkPath)
$lnk.TargetPath = Join-Path $install 'runtime\electron.exe'
$lnk.Arguments = '"' + (Join-Path $install 'app') + '"'
$lnk.WorkingDirectory = Join-Path $install 'runtime'
$lnk.IconLocation = (Join-Path $install 'app\icon.ico') + ',0'
$lnk.Description = 'SmartSpine'
$lnk.Save()

$exe = Join-Path $install 'runtime\electron.exe'
$appDir = Join-Path $install 'app'
& $exe $appDir --enable-autostart | Out-Null

Write-Output ("installed: " + $install)
Write-Output ("shortcut target exists: " + (Test-Path (Join-Path $install 'runtime\electron.exe')))
Write-Output ("autostart: " + (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run').SmartSpine)
