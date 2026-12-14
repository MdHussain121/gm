# Thin wrapper around tests\match.py for an A/B SPRT match (Phase 0, INFRA-4).
# Does not reimplement matching/statistics: match.py owns the referee (python-chess),
# Elo/CI and Wald SPRT ([0,5] default, bounds +-log(19)); this script only supplies
# sensible GM defaults, checks prerequisites, runs it, and prints the verdict line
# from summary.json (Elo, 95% CI, games, WDL, SPRT verdict/LLR).
#
# Usage (from repo root):
#   powershell -ExecutionPolicy Bypass -File scripts\sprt.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\sprt.ps1 -A tests\bin\gm_new.exe -B tests\bin\gm_baseline.exe -Games 400 -Movetime 40 -Seed 6 -DryRun
# Defaults mirror tests\README_MATCHES.md B1/B2: 400 games, 40 ms, seed 6, SPRT 0,5.
# NOTE: match.py overwrites games.* / summary.json inside -Out (mkdir exist_ok).
# A 400-game match at 40 ms takes ~27 min (~880 games/hour measured); use -Games 2
# for a smoke test. Long matches are the caller's explicit choice.
# Round-2: delegates to scripts\run_match.ps1 (queue wrapper: exclusive
# lockdir scripts\.match-queue.lock, one batch at a time, config block to
# <Out>\match-config.txt, RESULT line from summary.json printed there).

param(
    [string]$A = "tests\bin\gm.exe",
    [string]$B = "tests\bin\gm_baseline.exe",
    [string]$AName = "candidate",
    [string]$BName = "baseline",
    [string]$AOpt = "",
    [string]$BOpt = "",
    [int]$Games = 400,
    [int]$Movetime = 40,
    [int]$Seed = 6,
    [string]$Sprt = "0,5",
    [string]$Out = "tests\results\matches\sprt_manual",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

foreach ($bin in @($A, $B)) {
    if (-not (Test-Path $bin)) { throw "engine binary not found: $bin (build it first, e.g. mingw32-make / mingw32-make release)" }
}
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python3 -ErrorAction SilentlyContinue).Source }
if (-not $py) { throw "python not found on PATH (tests\match.py needs it plus python-chess)" }
& $py -c "import chess" 2>$null
if ($LASTEXITCODE -ne 0) { throw "python-chess not importable by $py -- install with: pip install python-chess" }

Write-Host "== SPRT: A=$AName ($A) vs B=$BName ($B) games=$Games movetime=${Movetime}ms seed=$Seed sprt=$Sprt out=$Out (via scripts\run_match.ps1 queue wrapper)"
# Queue wrapper: waits for scripts\.match-queue.lock, records the config
# block to stdout + <Out>\match-config.txt, runs tests\match.py, prints the
# RESULT line from summary.json, releases the lock in finally. -DryRun is
# delegated too (prints config + command, acquires nothing).
& "$PSScriptRoot\run_match.ps1" -A $A -B $B -AName $AName -BName $BName -AOpt $AOpt -BOpt $BOpt `
    -Games $Games -Movetime $Movetime -Seed $Seed -Sprt $Sprt -Out $Out -DryRun:$DryRun
