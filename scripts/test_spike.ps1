# Spiking from 300 to 1000 req/min should raise rejections, not upstream API hits.
param([switch]$NoPause)
. "$PSScriptRoot/common.ps1"

$originalRpm = $env:REQUESTS_PER_MINUTE

Invoke-ClusterTest {
    Start-Cluster
    Write-Host "Cluster is live at 300 req/min. Open http://localhost:3000 to watch the dashboard."
    if (-not $NoPause) { Read-Host "Press Enter when ready to spike to 1000 req/min" }

    $env:REQUESTS_PER_MINUTE = "1000"
    Invoke-Docker compose up generator -d --no-deps --force-recreate

    $window = Wait-Window -NeedSeconds 60
    Write-Host "Window just reset, measuring for 55 seconds..."
    Start-Sleep -Seconds 55
    $status = $Ports | ForEach-Object { Get-Status $_ }

    $hits     = ($status | Measure-Object api_hits -Sum).Sum
    $rejected = ($status | Measure-Object rejected -Sum).Sum
    Check "stayed within one window" (-not ($status | Where-Object { $_.window -ne $window }))
    Check "API hits stay near $Limit" ($hits -ge ($Limit - 5) -and $hits -le $MaxAllowed) "hits=$hits"
    Check "the excess is rejected" ($rejected -ge 600) "rejected=$rejected (~800 expected)"
} -Cleanup { $env:REQUESTS_PER_MINUTE = $originalRpm }
