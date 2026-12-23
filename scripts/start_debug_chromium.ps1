# Launch Chromium with remote debugging enabled for CDP attach mode (Phase 1.1)
param(
    [int]$Port = 9222,
    [string]$ProfileDir = ""
)

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
if (-not $ProfileDir) {
    $ProfileDir = Join-Path $RepoRoot "data\browser-profile"
}
New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null

# Locate Playwright Chromium first, then Chrome/Edge fallbacks
$Candidates = @()
$PwDir = Join-Path $env:LOCALAPPDATA "ms-playwright"
if (Test-Path $PwDir) {
    $Candidates += Get-ChildItem -Path $PwDir -Recurse -Filter "chrome.exe" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName
}
$Candidates += @(
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
)

$BrowserExe = $Candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $BrowserExe) {
    Write-Error "No Chromium/Chrome/Edge executable found. Run: python -m playwright install chromium"
    exit 1
}

Write-Host "Starting debug browser: $BrowserExe"
Write-Host "  Port: $Port"
Write-Host "  ProfileDir: $ProfileDir"
Start-Process -FilePath $BrowserExe -ArgumentList @(
    "--remote-debugging-port=$Port",
    "--user-data-dir=$ProfileDir",
    "--no-first-run",
    "--no-default-browser-check"
)
