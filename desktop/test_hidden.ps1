$runtime = Join-Path $PSScriptRoot 'runtime'
$appDir = Join-Path $PSScriptRoot 'app'
$exe = Join-Path $runtime 'electron.exe'

$before = @(Get-Process -Name electron -ErrorAction SilentlyContinue).Count
$p = Start-Process -FilePath $exe -ArgumentList @('"' + $appDir + '"', '--hidden') -PassThru
Start-Sleep -Seconds 5
$after = @(Get-Process -Name electron -ErrorAction SilentlyContinue).Count
$alive = -not $p.HasExited
Write-Output ("electron processes before: " + $before)
Write-Output ("started pid: " + $p.Id + " alive: " + $alive)
Write-Output ("electron processes after: " + $after)
if (-not $p.HasExited) {
  & taskkill /PID $p.Id /T /F | Out-Null
  Start-Sleep -Milliseconds 800
}
$left = @(Get-Process -Name electron -ErrorAction SilentlyContinue).Count
Write-Output ("electron processes left: " + $left)
