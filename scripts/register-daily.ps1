[CmdletBinding()]
param([switch]$Register)

# Only register on explicit request. Re-running never overwrites an existing task.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$script = Join-Path $PSScriptRoot 'refresh-local.ps1'
$name = 'TCG Value Lab - Private daily collection'
if ((Get-TimeZone).Id -ne 'Pacific Standard Time') { throw 'Expected the Pacific Windows time zone' }
$exe = Join-Path $PSHOME 'powershell.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw 'Run this from Windows PowerShell' }
& $exe -NoProfile -NonInteractive -File $script -Daily
if ($LASTEXITCODE) { throw 'Daily dry run failed' }
if (-not $Register) { return }

$existing = Get-ScheduledTask | Where-Object {
    $_.TaskName -eq $name -or ($_.Actions.Arguments -like "*$script*")
}
if ($existing) { throw 'Existing refresh task detected. Review it before registering another.' }

$action = New-ScheduledTaskAction -Execute $exe -WorkingDirectory $root -Argument (
    '-NoProfile -NonInteractive -WindowStyle Hidden -File "' + $script + '" -Daily -Execute'
)
$first = [DateTime]::Today.AddHours(18)
if ($first -le (Get-Date)) { $first = $first.AddDays(1) }
$trigger = New-ScheduledTaskTrigger -Daily -At $first
# Keep the local clock time through Pacific daylight-saving transitions.
$trigger.StartBoundary = $first.ToString('yyyy-MM-ddTHH:mm:ss')
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 45) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description 'Private Standard tournament sample and backfill. Five events, 50 catalog requests maximum. Daily price sampling, 900 calls maximum.' |
    Select-Object TaskName, State
Get-ScheduledTaskInfo -TaskName $name | Select-Object NextRunTime, LastTaskResult
