# Shared helpers for the cluster tests. Dot-source this, then wrap the test in Invoke-ClusterTest.
$ErrorActionPreference = "Stop"

$Ports = @(8001, 8002, 8003, 8004)
$Limit = 100
# Nodes admit requests before gossip catches up, so allow some overshoot.
# Without any gossip these tests would admit every request, well above this.
$MaxAllowed = 125
$script:failures = 0

function Check([string]$Name, [bool]$Ok, [string]$Detail = "") {
    if (-not $Ok) { $script:failures++ }
    $label = if ($Ok) { "PASS" } else { "FAIL" }
    Write-Host "  [$label] $Name  $Detail"
}

function Get-Status([int]$Port) {
    Invoke-RestMethod "http://localhost:$Port/status" -TimeoutSec 5
}

function Wait-Until([scriptblock]$Condition, [int]$TimeoutSec = 10) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        try { if (& $Condition) { return $true } } catch { }  # node may not be up yet
        Start-Sleep -Milliseconds 200
    }
    return $false
}

function Invoke-Docker {
    docker @args | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "docker $args failed" }
}

# Starts from a clean cluster so counts begin at 0. No arguments = every service.
# If you pass services, include dashboard.
function Start-Cluster([string[]]$Services = @()) {
    Write-Host "Starting cluster..."
    Invoke-Docker compose down
    Invoke-Docker compose up --build -d @Services
    foreach ($port in $Ports) {
        if (-not (Wait-Until { Get-Status $port } 30)) { throw "node on port $port did not start" }
    }
    # it also serves the stub API, so requests fail until it is up
    if (-not (Wait-Until { Invoke-RestMethod "http://localhost:3000/aggregate" -TimeoutSec 5 } 30)) { throw "dashboard did not start" }
}

# Limits reset every minute. Make sure the test fits in one window, waiting for the next if needed.
function Wait-Window([int]$NeedSeconds, [int]$MaxTotal = $Limit) {
    $left = 60 - ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() % 60)
    $status = Get-Status 8001
    if ($left -lt $NeedSeconds -or $status.global_total -gt $MaxTotal) {
        Write-Host "Waiting ${left}s for the next window..."
        if (-not (Wait-Until { (Get-Status 8001).window -ne $status.window } 65)) { throw "window never reset" }
    }
    (Get-Status 8001).window
}

function Send-Requests([int[]]$To, [int]$Count) {
    $r = @{ allowed = 0; denied = 0; errors = 0 }
    for ($i = 0; $i -lt $Count; $i++) {
        $port = $To | Get-Random
        $resp = Invoke-RestMethod -Method Post -Uri "http://localhost:$port/request" `
            -ContentType "application/json" -Body '{"query":"test"}' -TimeoutSec 10 `
            -SkipHttpErrorCheck -StatusCodeVariable code
        if ($code -notin 200, 429) { throw "node on port $port returned HTTP $code" }  # 429 = rate limited
        if ($resp.allowed) { $r.allowed++ } else { $r.denied++ }
        if ($resp.error) { $r.errors++ }
        Start-Sleep -Milliseconds 40
    }
    $r
}

function Invoke-ClusterTest([scriptblock]$Test, [scriptblock]$Cleanup = {}) {
    try { & $Test }
    catch { Check "test ran to completion" $false "$_" }
    finally {
        Write-Host "Tearing down..."
        & $Cleanup
        docker compose down
    }
    if ($script:failures) { Write-Host "FAILED: $($script:failures) check(s)"; exit 1 }
    Write-Host "PASSED"
    exit 0
}
