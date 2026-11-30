$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $projectRoot '.env'
if (-not (Test-Path $envFile)) {
    throw "No se encontró el archivo de configuración: $envFile"
}

$dbConfig = @{}
foreach ($line in Get-Content $envFile) {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
        $name = $Matches[1]
        $value = $Matches[2].Trim()
        if ($value.Length -ge 2 -and
            (($value.StartsWith('"') -and $value.EndsWith('"')) -or
             ($value.StartsWith("'") -and $value.EndsWith("'")))) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        if ($name -in @(
            'DB_HOST', 'DB_NAME', 'DB_USER', 'DB_PASS', 'DB_PORT',
            'DB_SSLMODE', 'DB_SSLROOTCERT'
        )) {
            $dbConfig[$name] = $value
        }
    }
}

foreach ($name in @('DB_NAME', 'DB_USER', 'DB_PASS')) {
    if ([string]::IsNullOrWhiteSpace($dbConfig[$name])) {
        throw "Configura $name antes de ejecutar el respaldo."
    }
}

$backupDirectory = Join-Path $projectRoot 'backups'
New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null
$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$databaseName = $dbConfig['DB_NAME']
$backupFile = Join-Path $backupDirectory "$databaseName-$timestamp.dump"
$previousPgPassword = $env:PGPASSWORD

$pgDump = Get-Command pg_dump -ErrorAction SilentlyContinue
if ($pgDump) {
    $pgDumpPath = $pgDump.Source
}
else {
    $postgresRoot = Join-Path $env:ProgramFiles 'PostgreSQL'
    $installedVersions = @()
    if (Test-Path $postgresRoot) {
        $installedVersions = Get-ChildItem $postgresRoot -Directory |
            Where-Object { $_.Name -match '^\d+(\.\d+)*$' } |
            Sort-Object { [int]($_.Name -replace '^(\d+).*', '$1') } -Descending
    }
    foreach ($installedVersion in $installedVersions) {
        $candidate = Join-Path $installedVersion.FullName 'bin\pg_dump.exe'
        if (Test-Path $candidate) {
            $pgDumpPath = $candidate
            break
        }
    }
    if (-not $pgDumpPath) {
        throw 'No se encontró pg_dump en PATH ni en la instalación estándar de PostgreSQL.'
    }
}

$arguments = @(
    '--format=custom',
    '--no-owner',
    '--no-acl',
    '--host', $(if ($dbConfig['DB_HOST']) { $dbConfig['DB_HOST'] } else { 'localhost' }),
    '--port', $(if ($dbConfig['DB_PORT']) { $dbConfig['DB_PORT'] } else { '5432' }),
    '--username', $dbConfig['DB_USER'],
    '--dbname', $dbConfig['DB_NAME'],
    '--file', $backupFile
)
$databaseHost = if ($dbConfig['DB_HOST']) { $dbConfig['DB_HOST'] } else { 'localhost' }
$isLocalDatabase = $databaseHost.ToLowerInvariant() -in @('localhost', '127.0.0.1', '::1')
$sslMode = $dbConfig['DB_SSLMODE']
if ([string]::IsNullOrWhiteSpace($sslMode)) {
    $sslMode = if ($isLocalDatabase) { 'disable' } else { 'verify-full' }
}
if (-not $isLocalDatabase -and $sslMode -ne 'verify-full') {
    throw 'Las conexiones PostgreSQL remotas requieren DB_SSLMODE=verify-full.'
}
$previousPgSslMode = $env:PGSSLMODE
$previousPgSslRootCert = $env:PGSSLROOTCERT

try {
    $env:PGPASSWORD = $dbConfig['DB_PASS']
    $env:PGSSLMODE = $sslMode
    if ($dbConfig['DB_SSLROOTCERT']) {
        $env:PGSSLROOTCERT = $dbConfig['DB_SSLROOTCERT']
    }
    else {
        Remove-Item Env:\PGSSLROOTCERT -ErrorAction SilentlyContinue
    }
    & $pgDumpPath @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "pg_dump terminó con el código $LASTEXITCODE."
    }
    if (-not (Test-Path $backupFile) -or (Get-Item $backupFile).Length -eq 0) {
        throw "El archivo de respaldo no se creó correctamente."
    }
    Write-Output "Respaldo creado: $backupFile"
}
finally {
    if ($null -eq $previousPgPassword) {
        Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
    }
    else {
        $env:PGPASSWORD = $previousPgPassword
    }
    if ($null -eq $previousPgSslMode) {
        Remove-Item Env:\PGSSLMODE -ErrorAction SilentlyContinue
    }
    else {
        $env:PGSSLMODE = $previousPgSslMode
    }
    if ($null -eq $previousPgSslRootCert) {
        Remove-Item Env:\PGSSLROOTCERT -ErrorAction SilentlyContinue
    }
    else {
        $env:PGSSLROOTCERT = $previousPgSslRootCert
    }
}
