# Разведчик на настоящей Windows: поддельные Illustrator, Photoshop и 1С настоящими окнами, Блокнот, Проводник и зависшая программа
$live = $PSScriptRoot
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
foreach ($n in 'Illustrator', 'Photoshop', '1cv8c', 'hang', 'toast') {
    & $csc /nologo /target:winexe /codepage:65001 "/out:$live\$n.exe" /r:System.Windows.Forms.dll /r:System.Drawing.dll "$live\Fake.cs"
}
$ids = @{ Illustrator = '{11111111-aaaa-4bbb-8ccc-000000000001}'; Photoshop = '{11111111-aaaa-4bbb-8ccc-000000000002}' }
foreach ($n in $ids.Keys) { $null = New-Item -Force "HKLM:\SOFTWARE\Classes\$n.Application\CLSID" -Value $ids[$n] }
$started = foreach ($n in 'Illustrator', 'Photoshop', '1cv8c', 'hang', 'toast') { Start-Process "$live\$n.exe" -WorkingDirectory $live -PassThru }
$started += Start-Process notepad.exe -PassThru
Start-Process explorer.exe 'C:\Windows'
Start-Sleep 6
$env:PYTHONUTF8 = 1
$clock = [Diagnostics.Stopwatch]::StartNew()
cmd /c "`"$live\..\..\tools\scout.bat`" --also hang.exe --also notepad.exe < nul"
"scout: $([int]$clock.Elapsed.TotalSeconds) s, exit $LASTEXITCODE"
Get-ChildItem "$live\..\..\tools\*.txt" | ForEach-Object { "--- $($_.Name)"; Get-Content $_.FullName -Encoding utf8 }
"чужих слов в отчёте: " + @(Get-ChildItem "$live\..\..\tools\*.txt" | Select-String -Pattern 'SECRET', 'MESSAGE', 'DRAWING', 'Иванов', 'Петров', 'Сидоренко', '45 ?200').Count
$started | Stop-Process -Force -ErrorAction SilentlyContinue
exit 0
