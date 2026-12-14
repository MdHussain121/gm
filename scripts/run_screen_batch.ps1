# Parallel no-harm screen batch launcher (study round, PT rules).
# Launches several 100-game screens concurrently, ONE logical P-core per batch
# process (affinity set inside the child before it spawns python/engines, so
# children inherit it), plus optionally one control match (baseline vs itself).
# All matches go through scripts\run_match.ps1 with the study budget ledger, so
# the global cap/reserve is enforced per match. Subcaps (screens 800, control
# 200, verifier 100, bisect 100 of 1600) are enforced by the operator + ledger
# log tags; this script refuses batches that would exceed the parallel limit.
#
# Host: i7-12650H, P-core logicals {0,2,4,6,8,10} (one per physical P-core).
# Reserved for orchestrator/builds: logical 0 and 10. Match cores: 2,4,6,8.
# Parallel limit N must come from PT1 calibration (per-game nps within 3% of
# N=1); default cap here is 2 until calibration in a quiet window says more.
#
# Usage (one candidate per line in -Candidates "name|engine|aopt|bopt"):
#   powershell -ExecutionPolicy Bypass -File scripts\run_screen_batch.ps1 `
#     -Candidates "r02|C:\path\gm-r02.exe|QsearchTT 1|" -IncludeControl `
#     -BudgetFile <path-to-budget-ledger.txt> `
#     -OutRoot <path-to-output-dir>
# Candidate A = candidate engine (with -AOpt string passed to run_match),
# B = baseline engine (path via -Baseline, -BOpt usually empty).
param(
    [Parameter(Mandatory = $true)][string]$Candidates,
    [Parameter(Mandatory = $true)][string]$Baseline,
    [string]$BudgetFile = "",
    [Parameter(Mandatory = $true)][string]$OutRoot,
    [int]$Games = 100,
    [int]$Movetime = 60,
    [int]$Seed = 20261210,
    [int]$ParallelLimit = 2,
    [switch]$IncludeControl,
    [string]$RunMatch = ""
)
$ErrorActionPreference = "Stop"
$matchCores = @(2,4,6,8)
$items = @()
foreach ($c in ($Candidates -split ";")) {
    if (-not $c.Trim()) { continue }
    $p = $c -split "\|"
    if ($p.Count -lt 2) { throw "candidate spec must be name|engine|aopt|bopt : $c" }
    $items += @{ Name=$p[0]; Engine=$p[1]; AOpt=$(if ($p.Count -gt 2) { $p[2] } else { "" }); BOpt=$(if ($p.Count -gt 3) { $p[3] } else { "" }); Tag="SCREEN" }
}
if ($IncludeControl) {
    $items += @{ Name="control"; Engine=$Baseline; AOpt=""; BOpt=""; Tag="CONTROL" }
}
if ($items.Count -gt $ParallelLimit -or $items.Count -gt $matchCores.Count) {
    throw "BATCH REFUSED: $($items.Count) matches > parallel limit $ParallelLimit (PT1). Screen survivors in ranked order across batches; control budget is 200 games total."
}
if (-not $RunMatch) { $RunMatch = Join-Path $PSScriptRoot "run_match.ps1" }
if (-not $BudgetFile) { throw "BATCH REFUSED: pass -BudgetFile <study ledger> explicitly (never the opt1 ledger)." }
New-Item -ItemType Directory -Force -Path $OutRoot | Out-Null
Write-Output "screen batch: $($items.Count) matches (limit $ParallelLimit), games=$Games movetime=$Movetime budget=$BudgetFile"
$jobs = @()
for ($i = 0; $i -lt $items.Count; $i++) {
    $it = $items[$i]; $core = $matchCores[$i]; $mask = 1 -shl $core
    $out = Join-Path $OutRoot $it.Name
    $tag = $it.Tag
    $inner = "[Diagnostics.Process]::GetCurrentProcess().ProcessorAffinity=[IntPtr]$mask; & '$RunMatch' -A '$($it.Engine)' -B '$Baseline' -AName '$($it.Name)' -BName 'baseline-opt1' -AOpt '$($it.AOpt)' -BOpt '$($it.BOpt)' -Games $Games -Movetime $Movetime -Seed $Seed -FixedN -Out '$out' -BudgetFile '$BudgetFile' -BudgetTag $tag -ParallelSlots $($items.Count) -QueueTimeoutSec 120"
    $log = Join-Path $OutRoot "$($it.Name).log"
    $p = Start-Process powershell -ArgumentList @("-ExecutionPolicy","Bypass","-Command",$inner) -RedirectStandardOutput $log -RedirectStandardError "$log.err" -PassThru -NoNewWindow
    Write-Output "started $($it.Name) pid=$($p.Id) core=$core tag=$tag log=$log"
    $jobs += $p
}
$jobs | ForEach-Object { $_.WaitForExit() }
Write-Output "screen batch done. Logs in $OutRoot. Check control (baseline-vs-itself) Elo CI contains 0 before trusting screens (PT3)."
