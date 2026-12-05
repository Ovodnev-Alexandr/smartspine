$ws = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'SmartSpine.lnk'
$runtime = Join-Path $PSScriptRoot 'runtime'
$appDir = Join-Path $PSScriptRoot 'app'
$electron = Join-Path $runtime 'electron.exe'
$icon = Join-Path $appDir 'icon.ico'

$lnk = $ws.CreateShortcut($lnkPath)
$lnk.TargetPath = $electron
$lnk.Arguments = '"' + $appDir + '"'
$lnk.WorkingDirectory = $runtime
$lnk.IconLocation = $icon + ',0'
$lnk.Description = 'SmartSpine'
$lnk.Save()

$check = $ws.CreateShortcut($lnkPath)
Write-Output ("Target: " + $check.TargetPath)
Write-Output ("Args: " + $check.Arguments)
Write-Output ("Icon: " + $check.IconLocation)
