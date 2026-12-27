# Run an isolated copy of the scheduling wrapper. No production env file,
# credentials, Compose services or Docker CLI are available to the copied script.
$ErrorActionPreference = 'Stop'
$root = Join-Path $PSScriptRoot '..'
$work = Join-Path $root ('.local\simulation-' + [guid]::NewGuid().ToString('N'))
$dir = Join-Path $work 'scripts'
New-Item -ItemType Directory -Path $dir -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'refresh-local.ps1') -Destination $dir
Copy-Item -LiteralPath (Join-Path $root '.env.example') -Destination $work
Set-Content -LiteralPath (Join-Path $work '.env.private') -Value 'DATA_MODE=live'
$wrapper = Join-Path $dir 'refresh-local.ps1'
$env:Path = $PSHOME
$env:PRICE_PROVIDER = 'fixture'
$env:MAX_TOURNAMENTS = '99'
$simulation = @{executions = 0; wrongDb = $false; wrongPricing = $false}

function Invoke-SimulatedDocker {
    $global:LASTEXITCODE = 0
    $cmd = $args -join ' '
    if ($cmd.StartsWith('info ')) { return }
    if (-not $cmd.StartsWith('compose -f compose.yaml --env-file .env.private -p tcg-private ')) {
        throw 'Unexpected Compose profile'
    }
    if ($cmd.Contains('pg_isready')) { return }
    if ($cmd.Contains('SELECT current_database(),mode')) {
        if ($simulation.wrongDb) { return 'fixture_db|fixture' }
        return 'tcg_private|live'
    }
    if ($env:MAX_TOURNAMENTS -or $env:PRICE_PROVIDER) { throw 'Leaked shell override' }
    foreach ($item in @('MAX_TOURNAMENTS=5','RECENT_TOURNAMENTS=2','MAX_PAGES=2',
            'CATALOG_MAX_CALLS=50','MAX_PRICE_CALLS=900','PRICE_PROVIDER=tcgdex','PRICE_COLLECT_DAILY=true','ENABLE_PUBLIC_LIVE_DATA=false')) {
        if (-not $cmd.Contains("-e $item ")) { throw "Missing $item" }
    }
    if ($cmd.EndsWith('bootstrap tcg refresh --dry-run')) {
        $plan = '{"mode":"live","app_env":"local","format":"STANDARD","price_provider":"tcgdex","max_tournaments":5,"recent_tournaments":2,"max_pages":2,"catalog_max_calls":50,"max_price_calls":900,"price_collect_daily":true}'
        if ($simulation.wrongPricing) { return $plan.Replace('"tcgdex"', '"none"') }
        return $plan
    }
    if ($cmd.EndsWith('bootstrap tcg refresh')) {
        $simulation.executions++
        $global:LASTEXITCODE = 2
        return '{"run_id":1,"status":"partial"}'
    }
    throw 'Unexpected simulated operation'
}
Set-Alias -Name docker -Value Invoke-SimulatedDocker -Scope Script
& $wrapper -Daily -Execute
if ($LASTEXITCODE -ne 2 -or $simulation.executions -ne 1) { throw 'Expected exactly one partial run' }
$logs = Get-ChildItem -LiteralPath (Join-Path $work '.local\refresh') -Filter '*.log'
if ($logs.Count -ne 1 -or (Get-Content -LiteralPath $logs.FullName -Raw) -notmatch 'Exit 2 at') {
    throw 'Unexpected log output'
}
$simulation.wrongPricing = $true
& $wrapper -Daily -Execute -WarningAction SilentlyContinue
if ($LASTEXITCODE -ne 1 -or $simulation.executions -ne 1) { throw 'Expected pricing rejection' }
$simulation.wrongPricing = $false
$simulation.wrongDb = $true
& $wrapper -Daily -Execute -WarningAction SilentlyContinue
if ($LASTEXITCODE -ne 1 -or $simulation.executions -ne 1) { throw 'Expected wrong database rejection' }
'Wrapper simulation passed. Partial exit logged once, no retry, pricing and incorrect database blocked.'
exit 0
