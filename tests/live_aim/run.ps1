$t = $env:RUNNER_TEMP
Invoke-WebRequest https://www.amyuni.com/downloads/usbmmidd_v2.zip -OutFile "$t\m.zip"; Expand-Archive "$t\m.zip" $t -Force; Push-Location "$t\usbmmidd_v2"
.\deviceinstaller64.exe install usbmmidd.inf usbmmidd
$k = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\WUDF\Services\usbmmIdd\Parameters\Monitors'
if (Test-Path $k) { Set-ItemProperty $k -Name '(default)' -Value '2560,1600'; Set-ItemProperty $k -Name '0' -Value '2560,1600'; Get-ItemProperty $k | Out-String }
.\deviceinstaller64.exe enableidd 1
Pop-Location; Start-Sleep 6
python -u "$PSScriptRoot\measure.py"
exit 0
