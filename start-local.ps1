# Starts the already prepared Windows demonstration on loopback.
$ErrorActionPreference = 'Stop'
$serviceRoot = $PSScriptRoot
$localRuntime = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'LabShelf'
$control = Join-Path $localRuntime 'postgres-17.12\bin\pg_ctl.exe'
$data = Join-Path $localRuntime 'data'
$key = Join-Path $localRuntime 'pg.secret'
$python = Join-Path $serviceRoot 'backend\.venv\Scripts\python.exe'
$next = Join-Path $serviceRoot 'frontend\node_modules\next\dist\bin\next'
foreach ($item in @($control, (Join-Path $data 'PG_VERSION'), $key, $python, $next)) {
    if (-not (Test-Path -LiteralPath $item -PathType Leaf)) {
        throw 'Local runtime is missing. Use docker compose up --build as described in README.md.'
    }
}

function Test-Endpoint($Uri) {
    try {
        $response = Invoke-WebRequest -Uri $Uri -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        return $response.StatusCode -eq 200
    } catch {
        return $false
    }
}

function Wait-Endpoint($Uri, $Process) {
    for ($check = 0; $check -lt 25; $check++) {
        if (Test-Endpoint $Uri) { return }
        if ($Process.HasExited) { break }
        Start-Sleep -Seconds 1
    }
    throw ('Launch did not respond at ' + $Uri + '. See .runtime logs.')
}

& $control -D $data status | Out-Null
if ($LASTEXITCODE -ne 0) {
    & $control -D $data -l (Join-Path $localRuntime 'postgres.log') -w start -o '-h 127.0.0.1 -p 55432'
    if ($LASTEXITCODE -ne 0) { throw 'Could not start PostgreSQL.' }
}

$logDir = Join-Path $serviceRoot '.runtime'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$healthUrl = 'http://127.0.0.1:8200/api/health'
$viewUrl = 'http://127.0.0.1:3210/'
if (-not (Test-Endpoint $healthUrl)) {
    $localSecret = (Get-Content -LiteralPath $key -Raw).Trim()
    $names = @('DATABASE_URL', 'DEMO_MODE', 'COOKIE_SECURE', 'APP_ORIGIN')
    $previous = @{}
    foreach ($name in $names) { $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
    try {
        $env:DATABASE_URL = "postgresql://labshelf:$localSecret@127.0.0.1:55432/labshelf"
        $env:DEMO_MODE = 'true'
        $env:COOKIE_SECURE = 'false'
        $env:APP_ORIGIN = 'http://127.0.0.1:3210'
        $options = @{
            FilePath = $python
            ArgumentList = @('-m','uvicorn','app.api:app','--host','127.0.0.1','--port','8200')
            WorkingDirectory = Join-Path $serviceRoot 'backend'
            WindowStyle = 'Hidden'
            PassThru = $true
            RedirectStandardOutput = Join-Path $logDir 'api.out.log'
            RedirectStandardError = Join-Path $logDir 'api.err.log'
        }
        $api = Start-Process @options
    } finally {
        foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process') }
    }
    Wait-Endpoint $healthUrl $api
}
if (-not (Test-Endpoint $viewUrl)) {
    $options = @{
        FilePath = (Get-Command node.exe -ErrorAction Stop).Source
        ArgumentList = @('node_modules/next/dist/bin/next','dev','--hostname','127.0.0.1','--port','3210')
        WorkingDirectory = Join-Path $serviceRoot 'frontend'
        WindowStyle = 'Hidden'
        PassThru = $true
        RedirectStandardOutput = Join-Path $logDir 'web.out.log'
        RedirectStandardError = Join-Path $logDir 'web.err.log'
    }
    $web = Start-Process @options
    Wait-Endpoint $viewUrl $web
}
Write-Output $viewUrl
