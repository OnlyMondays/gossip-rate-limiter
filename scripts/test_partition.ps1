# Splits the cluster into {a,b} and {c,d}. Each side should only count its own requests, then
# all four should agree once the partition heals.
. "$PSScriptRoot/common.ps1"

$side = "rl_partition_side"

# Published ports stop working once a container leaves its original network, so talk to the
# nodes from inside the dashboard container, which can reach both sides.
function Invoke-InDashboard([string]$Python) {
    "import httpx`n$Python" | docker compose exec -T dashboard python -
    if ($LASTEXITCODE -ne 0) { throw "request from inside the cluster failed" }
}

function Get-Totals {
    Invoke-InDashboard "print(*[httpx.get(f'http://node_{n}:8000/status').json()['global_total'] for n in 'abcd'])"
}

function Send-ToNode([string]$Node, [int]$Count) {
    Invoke-InDashboard "for _ in range($Count): httpx.post('http://${Node}:8000/request', json={'query': 'test'}, timeout=10).raise_for_status()"
}

Invoke-ClusterTest {
    # no generator: this test needs exact counts
    Start-Cluster node_a, node_b, node_c, node_d, dashboard
    $id = @{}
    foreach ($svc in "node_a", "node_b", "dashboard") { $id[$svc] = docker compose ps -q $svc }
    $network = docker network ls --filter "label=com.docker.compose.network=rlnet" `
        --filter "name=$((docker compose config --format json | ConvertFrom-Json).name)" --format "{{.Name}}"

    $window = Wait-Window -NeedSeconds 35

    Write-Host "Partitioning {node_a, node_b} from {node_c, node_d}..."
    Invoke-Docker network create $side
    # the dashboard joins both sides, so every node can still reach the stub API
    foreach ($svc in "node_a", "node_b", "dashboard") { Invoke-Docker network connect --alias $svc $side $id[$svc] }
    foreach ($svc in "node_a", "node_b") { Invoke-Docker network disconnect $network $id[$svc] }

    Send-ToNode node_a 30
    Send-ToNode node_c 20
    Start-Sleep -Seconds 3
    $totals = Get-Totals
    Check "each side counts only its own requests" ($totals -eq "30 30 20 20") "totals=$totals"

    Write-Host "Healing partition..."
    foreach ($svc in "node_a", "node_b") {
        # without --alias the other services can no longer resolve the node by name
        Invoke-Docker network connect --alias $svc $network $id[$svc]
        Invoke-Docker network disconnect $side $id[$svc]
    }
    $null = Wait-Until { (Get-Totals) -eq "50 50 50 50" }
    $totals = Get-Totals
    Check "all nodes converge after healing" ($totals -eq "50 50 50 50") "totals=$totals"
    Check "stayed within one window" ((Get-Status 8001).window -eq $window)
} -Cleanup {
    if (docker network ls -q --filter "name=^$side$") {
        foreach ($c in docker network inspect $side --format '{{range $k, $v := .Containers}}{{$k}} {{end}}' | ForEach-Object { $_.Trim() -split ' ' }) {
            if ($c) { docker network disconnect -f $side $c }
        }
        docker network rm $side
    }
}
