# Installs the setup file, looks at what it did, and takes it off again. For the build machine, not for your own PC.
param([Parameter(Mandatory)][string]$Setup)
$ErrorActionPreference = 'Stop'
if (-not $env:CI) { throw 'This is only for a build machine: it installs and removes the program.' }
$app = "$env:LOCALAPPDATA\Programs\Keyboard Lights"
$run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
function Wait-For($what, $text) { foreach ($i in 1..60) { if (& $what) { return }; Start-Sleep -Milliseconds 500 }; throw $text }
function State { try { Invoke-RestMethod http://127.0.0.1:8766/state } catch { $null } }
function Install { $p = Start-Process $Setup '/VERYSILENT /SUPPRESSMSGBOXES /TASKS=autostart' -PassThru -Wait; if ($p.ExitCode) { throw "setup ended with $($p.ExitCode)" } }

Install
if (-not (Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Keyboard Lights.lnk")) { throw 'no entry in the Start menu' }
if ((Get-ItemProperty $run).'Keyboard Lights' -notlike '*pythonw.exe*lights.py*') { throw 'no start at sign-in' }
& "$app\python\python.exe" "$app\program\lights.py" check
if ($LASTEXITCODE) { throw 'the installed program does not pass its own checks' }

# started the way Windows starts it at sign-in
$line = (Get-ItemProperty $run).'Keyboard Lights'
$null = $line -match '^"([^"]+)" (.+)$'
Start-Process $Matches[1] $Matches[2]
Wait-For { State } 'it does not start'
Wait-For { (State).problem -like 'Plug the keyboard in*' } 'without a keyboard it must say what to do'
if ((Invoke-WebRequest http://127.0.0.1:8766/ -UseBasicParsing).Content -notlike '*Keyboard lights*') { throw 'no page' }

# an update over the running program
Install
if (State) { throw 'an update must end the running program first' }
Start-Process $Matches[1] $Matches[2]
Wait-For { State } 'it does not start after an update'

$p = Start-Process "$app\unins000.exe" '/VERYSILENT /SUPPRESSMSGBOXES' -PassThru -Wait
Wait-For { -not (Test-Path "$app\program") -and -not (Test-Path "$app\python") } 'files are left behind'
if (State) { throw 'it still runs after it was removed' }
if ((Get-ItemProperty $run).'Keyboard Lights') { throw 'the start at sign-in is left behind' }
Write-Host 'setup OK: installs, starts, updates while running, and leaves nothing running or starting behind'
