# 150 requests spread over 4 nodes should be limited to ~100 in total, not 100 per node.
. "$PSScriptRoot/common.ps1"

Invoke-ClusterTest {
    # dashboard serves the stub /cards API
    Start-Cluster node_a, node_b, node_c, node_d, dashboard
    $window = Wait-Window -NeedSeconds 25

    Write-Host "Firing 150 requests (limit=$Limit)..."
    $r = Send-Requests -To $Ports -Count 150
    Start-Sleep -Seconds 1
    $status = $Ports | ForEach-Object { Get-Status $_ }

    Check "stayed within one window" (-not ($status | Where-Object { $_.window -ne $window }))
    Check "allowed about $Limit" ($r.allowed -ge $Limit -and $r.allowed -le $MaxAllowed) "allowed=$($r.allowed) denied=$($r.denied)"
    Check "upstream calls succeeded" ($r.errors -eq 0) "errors=$($r.errors)"
    Check "all nodes agree on the total" (@($status.global_total | Select-Object -Unique).Count -eq 1) "totals=$($status.global_total)"
}
