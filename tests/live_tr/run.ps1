$t = $env:RUNNER_TEMP
foreach ($i in 1..6) { try { Invoke-WebRequest https://www.amyuni.com/downloads/usbmmidd_v2.zip -OutFile "$t\m.zip" -TimeoutSec 60; break } catch { "попытка ${i}: $_"; Start-Sleep 10 } }
if (-not (Test-Path "$t\m.zip")) { "второго экрана не будет"; python -u "$PSScriptRoot\measure.py"; exit 0 }
Expand-Archive "$t\m.zip" $t -Force; Push-Location "$t\usbmmidd_v2"
.\deviceinstaller64.exe install usbmmidd.inf usbmmidd
$k = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\WUDF\Services\usbmmIdd\Parameters\Monitors'
if (Test-Path $k) { Set-ItemProperty $k -Name '(default)' -Value '2560,1600'; Set-ItemProperty $k -Name '0' -Value '2560,1600'; Get-ItemProperty $k | Out-String }
.\deviceinstaller64.exe enableidd 1
Pop-Location; Start-Sleep 6
python -u "$PSScriptRoot\measure.py"
exit 0
