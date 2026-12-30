# Killing a node must not stop enforcement, and it must get its count back from its peers on restart.
param([switch]$NoPause)
. "$PSScriptRoot/common.ps1"

Invoke-ClusterTest {
    Start-Cluster
    Write-Host "Cluster is live. Open http://localhost:3000 to watch the dashboard."
    if (-not $NoPause) { Read-Host "Press Enter when ready to kill node_b" }

    $window = Wait-Window -NeedSeconds 45 -MaxTotal 40
    $null = Send-Requests -To 8002 -Count 20
    Start-Sleep -Seconds 1
    $before = (Get-Status 8001).counts.node_b

    Write-Host "Killing node_b (its peers have seen $before requests from it)..."
    Invoke-Docker compose stop -t 2 node_b
    $alive = @(8001, 8003, 8004)
    $r = Send-Requests -To $alive -Count 150
    Start-Sleep -Seconds 1
    $total = (Get-Status 8001).global_total
    Check "survivors still enforce the limit" ($r.denied -gt 0 -and $total -ge $Limit -and $total -le $MaxAllowed) "total=$total denied=$($r.denied)"

    Write-Host "Restarting node_b..."
    Invoke-Docker compose start node_b
    $recovered = Wait-Until { (Get-Status 8002).counts.node_b -ge $before }
    $b = Get-Status 8002
    # 'allowed' only counts since the restart, so a lower value means the rest came from peers
    Check "node_b recovered its count from peers" ($recovered -and $b.allowed -lt $before) "slot=$($b.counts.node_b) before=$before allowed_since_restart=$($b.allowed)"
    Check "stayed within one window" ($b.window -eq $window)
}
