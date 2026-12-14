# Thin wrapper around tests\match.py for a Stockfish gauntlet (Phase 0, INFRA-4).
# Runs GM vs Stockfish at each nominal UCI_Elo level (default 2100,2300,2500,2700,
# the Section-6 grid) and prints one Elo/CI/games line per level from summary.json.
# CRITICAL (measured, tests\README_MATCHES.md): the LucasChessR Stockfish 19 build
# ignores UCI_Elo unless UCI_LimitStrength=true is ALSO set -- this wrapper always
# sends both ("UCI_LimitStrength=true,UCI_Elo=<level>"). Do not remove that.
# Nominal Elo is the SF CCRL-Blitz anchor, not a measured GM-vs-SF Elo at this TC.
#
# Usage (from repo root):
#   powershell -ExecutionPolicy Bypass -File scripts\gauntlet.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\gauntlet.ps1 -Levels "2100,2500" -Games 30 -Movetime 50 -DryRun
# Stockfish resolution order: -Stockfish param, then $env:STOCKFISH, then
# `stockfish` on PATH.
# Defaults mirror Section 6: 30 games/level, 50 ms, seed 21 (~2 min/level).
# Round-2: each level delegates to scripts\run_match.ps1 (queue wrapper:
# exclusive lockdir, one batch at a time, <out>\match-config.txt, RESULT line
# printed there with a "level=<n> " prefix via -ResultPrefix).

param(
    [string]$A = "tests\bin\gm.exe",
    [string]$AName = "GM",
    [string]$Stockfish = "",
    [int]$Games = 30,
    [int]$Movetime = 50,
    [int]$Seed = 21,
    [string]$Levels = "2100,2300,2500,2700",
    [string]$OutRoot = "tests\results\matches",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $A)) { throw "engine binary not found: $A (build it first, e.g. mingw32-make)" }
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python3 -ErrorAction SilentlyContinue).Source }
if (-not $py) { throw "python not found on PATH (tests\match.py needs it plus python-chess)" }
& $py -c "import chess" 2>$null
if ($LASTEXITCODE -ne 0) { throw "python-chess not importable by $py -- install with: pip install python-chess" }

if (-not $Stockfish -and $env:STOCKFISH) { $Stockfish = $env:STOCKFISH }
if (-not $Stockfish) {
    $cmd = Get-Command stockfish -ErrorAction SilentlyContinue
    if ($cmd) { $Stockfish = $cmd.Source }
    else { throw "Stockfish not found: pass -Stockfish <path>, set STOCKFISH, or put stockfish on PATH" }
}
if (-not (Test-Path $Stockfish)) { throw "Stockfish binary not found: $Stockfish" }

Write-Host "== Gauntlet: A=$AName ($A) vs Stockfish ($Stockfish) levels=$Levels games=$Games movetime=${Movetime}ms seed=$Seed"
foreach ($level in ($Levels -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ })) {
    $out = Join-Path $OutRoot "gauntlet_$level"
    $bOpt = "UCI_LimitStrength=true,UCI_Elo=$level"
    # Queue wrapper per level: lockdir scripts\.match-queue.lock (one batch
    # at a time), config block to <out>\match-config.txt, RESULT printed by
    # the wrapper with the level prefix. Elo is per-level relative to the SF
    # nominal level (SPRT off), as before. -DryRun delegates (no lock taken).
    & "$PSScriptRoot\run_match.ps1" -A $A -B $Stockfish -AName $AName -BName "SF_Elo$level" -BOpt $bOpt `
        -Games $Games -Movetime $Movetime -Seed $Seed -Sprt "off" -Out $out `
        -ResultPrefix "level=$level " -DryRun:$DryRun
}
Write-Host "Gauntlet Elo is per-level relative Elo vs the SF nominal; a single GM rating needs a grid fit (see tests\README_MATCHES.md, Section 6: ~2569 nominal)."
