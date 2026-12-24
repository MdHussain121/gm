# Bench-signature gate (study round R27 process tooling).
# Runs `<engine> bench <Depth>` and compares the bench-signature + total-nodes
# against expected values. Exit 0 = match, 3 = mismatch, 2 = usage/parse error.
# Reference (current main, T01-B01 merged): shipped defaults
# 52bd11a23cf308b2 / 7192786.
# Historical (v1.1.0, candidate_final): 51067052ce0f9a5d / 6880120;
# Historical (release/opt1, 36865bc): 5c672c75f20864e3 / 5741032;
# StagedPick=0 equivalent d14080e2358fd631 / 5302475 (release/final).
# Override with -ExpectedSig/-ExpectedNodes for historical comparisons.
param(
    [Parameter(Mandatory = $true)][string]$Engine,
    [string]$ExpectedSig = "52bd11a23cf308b2",
    [long]$ExpectedNodes = 7192786,
    [int]$Depth = 12
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path $Engine)) { Write-Error "bench_check: engine not found: $Engine"; exit 2 }
$out = & $Engine bench $Depth 2>&1 | Out-String
if ($out -notmatch "bench-signature ([0-9a-f]+) total-nodes (\d+)") {
    Write-Output "bench_check: FAIL (no bench-signature line parsed)"
    Write-Output $out
    exit 2
}
$sig = $Matches[1]; $nodes = [long]$Matches[2]
if ($sig -eq $ExpectedSig -and $nodes -eq $ExpectedNodes) {
    Write-Output "bench_check: PASS sig=$sig nodes=$nodes depth=$Depth engine=$Engine"
    exit 0
}
Write-Output "bench_check: FAIL sig=$sig nodes=$nodes (expected sig=$ExpectedSig nodes=$ExpectedNodes) engine=$Engine"
exit 3
