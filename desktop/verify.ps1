$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'SmartSpine.lnk'
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($lnkPath)
Write-Output ("lnk exists: " + (Test-Path $lnkPath))
Write-Output ("target exists: " + (Test-Path $s.TargetPath))
Write-Output ("app exists: " + (Test-Path (Join-Path $PSScriptRoot 'app')))
Write-Output ("icon exists: " + (Test-Path (Join-Path $PSScriptRoot 'app\icon.ico')))
