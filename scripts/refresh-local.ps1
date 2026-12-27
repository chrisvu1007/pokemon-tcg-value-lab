[CmdletBinding()]
param(
    [ValidatePattern('^\.env\.[a-zA-Z0-9_-]+$')][string]$EnvFile = '.env.private',
    [ValidatePattern('^[a-z0-9][a-z0-9_-]+$')][string]$Project = 'tcg-private',
    [switch]$Daily,
    [switch]$Execute
)

# Run in a dedicated powershell.exe -NoProfile process. Default is an offline dry run.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $root
$logDir = Join-Path $root '.local\refresh'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$lockPath = Join-Path $logDir "$Project.lock"
try {
    $lock = [System.IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
} catch [System.IO.IOException] {
    Write-Warning 'Could not acquire the refresh lock.'
    exit 1
}

$exitCode = 1
try {
    if (-not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) { throw 'Missing configuration' }
    # Compose gives the shell precedence over its selected file.
    foreach ($line in Get-Content -LiteralPath '.env.example') {
        if ($line -match '^([A-Z_]+)=') {
            [Environment]::SetEnvironmentVariable($Matches[1], $null, 'Process')
        }
    }
    $env:TCG_ENV_FILE = $EnvFile
    $env:COMPOSE_PROJECT_NAME = $Project
    $dc = @('compose', '-f', 'compose.yaml', '--env-file', $EnvFile, '-p', $Project)
    $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffffffZ')
    $log = Join-Path $logDir "$Project-$stamp.log"
    Get-ChildItem -LiteralPath $logDir -Filter "$Project-*.log" -File |
        Where-Object Name -Match ('^' + [regex]::Escape($Project) + '-\d{8}T\d{13}Z\.log$') |
        Sort-Object Name -Descending | Select-Object -Skip 13 |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName }
    for ($attempt = 1; $attempt -le 4; $attempt++) {
        docker info --format '{{.ServerVersion}}' *> $null
        if ($LASTEXITCODE -eq 0) { break }
        if ($attempt -eq 4) { throw 'Docker is unavailable' }
        Start-Sleep -Seconds (5 * $attempt)
    }
    $options = @('run','--rm','--no-deps','-T')
    if ($Daily) {
        if ($Project -ne 'tcg-private' -or $EnvFile -ne '.env.private') {
            throw 'Daily profile requires the private project'
        }
        $options += @('-e','MAX_TOURNAMENTS=5','-e','RECENT_TOURNAMENTS=2',
            '-e','MAX_PAGES=2','-e','CATALOG_MAX_CALLS=50','-e','MAX_PRICE_CALLS=900','-e','PRICE_PROVIDER=tcgdex','-e','PRICE_COLLECT_DAILY=true',
            '-e','ENABLE_PUBLIC_LIVE_DATA=false')
    }
    $options += @('bootstrap','tcg','refresh')
    if ($Daily) {
        # Fail closed if an old local image ignores the newer settings.
        $plan = docker @dc @options --dry-run
        if ($LASTEXITCODE) { throw 'Daily preflight failed' }
        $check = $plan | ConvertFrom-Json
        if ($check.mode -ne 'live' -or $check.app_env -ne 'local' -or
            $check.format -ne 'STANDARD' -or $check.price_provider -ne 'tcgdex' -or
            $check.max_tournaments -ne 5 -or $check.max_pages -ne 2 -or
            $check.recent_tournaments -ne 2 -or $check.catalog_max_calls -ne 50 -or $check.max_price_calls -ne 900 -or $check.price_collect_daily -ne $true) {
            throw 'Daily settings differ'
        }
        if (-not $Execute) { $plan; exit 0 }
    }
    if ($Execute) {
        docker @dc exec -T db pg_isready -h 127.0.0.1 *> $null
        if ($LASTEXITCODE) { throw 'Database is unavailable' }
        if ($Daily) {
            $identity = docker @dc exec -T db psql -X -At -U tcg -d tcg_private -c 'SELECT current_database(),mode FROM dataset WHERE id=1'
            if ($LASTEXITCODE -or $identity -ne 'tcg_private|live') { throw 'Daily dataset differs' }
        }
    } else {
        $options += '--dry-run'
    }
    # Never replay a provider call or renew the request budget on partial completion.
    $result = docker @dc @options
    $exitCode = $LASTEXITCODE
    $result | Set-Content -LiteralPath $log -Encoding UTF8
    $result
    "Exit $exitCode at $([DateTime]::UtcNow.ToString('o'))" | Add-Content -LiteralPath $log
} catch {
    if ($log) {
        "Wrapper failed at $([DateTime]::UtcNow.ToString('o')). Check Docker, database and daily profile." |
            Add-Content -LiteralPath $log -Encoding UTF8
    }
    Write-Warning 'Refresh wrapper failed. Check the selected file, Docker and database readiness.'
    $exitCode = 1
} finally {
    $lock.Dispose()
}
exit $exitCode
