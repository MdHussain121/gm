# Match wrapper (round-2 Phase 0 housekeeping + opt1 Phase-0 PT/budget rules). Primary path (Windows).
# Runs tests\match.py exactly once per invocation, after acquiring one of N
# counting slot locks, so at most -ParallelSlots match batches run at once
# (default 1 = the old one-batch-at-a-time behaviour; the orchestrator passes
# the PT1-calibrated N for parallel testing -- PT rules are orchestrator-level;
# this wrapper only enforces the slot count it is given). Rationale: the
# reference host is an i7-12650H hybrid (6P+4E cores, 16 threads);
# MATCH_CONCURRENCY is pinned to P-cores-1 = 5 (see DECISIONS.md) as the
# historical default; with -ParallelSlots 1 the slot queue keeps total engine
# CPU use inside that pin.
#
# Slot lock (COUNTING, opt1 correction superseding the DECISIONS one-batch
# rule): <commonRoot>\scripts\.match-slots\slot0 .. slot(N-1) -- each a
# DIRECTORY created with New-Item (create-or-fail, atomic). A waiter tries
# every free slot each poll (1 s), records slot id + pid in the slot dir,
# and releases that slot in a finally block (also on match.py failure).
# Stale handling per slot as before: if a slot dir is >15 s old and the pid
# in it is dead, a waiter atomically renames it aside (only one stealer
# wins the rename), deletes it, and retries. <commonRoot> is resolved via
# `git rev-parse --git-common-dir` (parent of the shared .git dir), so ALL
# worktrees contend on the SAME slots under the main checkout's scripts\ --
# NOT the launching worktree's. Fallback (with warning) to the per-checkout
# scripts dir if git fails. -LockDir (testing) now denotes the SLOTS PARENT
# dir (it used to denote the single lockdir). scripts\run_match.sh uses the
# same slot paths/mechanism, so .ps1 and .sh callers contend correctly.
# Game budget (opt1): canonical ledger <commonRoot>\reports\budget.txt
# (global_cap / final_reserve / used / used_screen / used_final).
# Resolution order: (1) explicit -BudgetFile parameter; (2) env var
# GM_BUDGET_FILE; (3) <git-common-root>\reports\budget.txt (the current
# behaviour for the main checkout and for linked worktrees sharing .git);
# (4) fail closed with a clear error listing the searched paths -- never
# silently create a fresh ledger in a fresh independent clone (whose
# git-common-root is the clone itself and whose reports\budget.txt does
# not exist, the ledger being untracked) and never bypass. To run from
# such a clone, point at the canonical ledger in the ORIGINAL main
# checkout, e.g. -BudgetFile <main-checkout>\reports\budget.txt or
# $env:GM_BUDGET_FILE = "<main-checkout>\reports\budget.txt". -BudgetTag
# SCREEN (default): refuse (exit nonzero) if -Games exceeds
# cap-used-reserve; FINAL: refuse if -Games exceeds cap-used; CONTROL
# counts against the SCREEN pool (used_screen) like SCREEN. -ReserveGames
# (default 400; if not passed explicitly, the file's final_reserve wins).
# Concurrency: a short-lived budget lockdir
# <commonRoot>\scripts\.budget.lock (same atomic mkdir + stale-steal
# pattern) guards ONLY the read-check-write, never the whole match. At
# match start the wrapper RESERVES the requested games (used += Games in
# the right bucket, RESERVE log line); at match end it RECONCILES to the
# games actually played (summary.json n_games if parseable, else the
# reserved count -- conservative on crash) and appends a RECONCILED log
# line. A kill mid-match therefore leaves a conservative over-count the
# orchestrator can reconcile by hand from summary.json. -DryRun performs
# the budget check (and refuses if over budget) but reserves nothing,
# acquires no slot, and appends nothing. A missing budget file refuses a
# real run (fail-closed, searched paths listed) and only warns on -DryRun.
#
# The wrapper also records a config block (date, CPU, engines, movetime, Hash
# options, book, seed, games, sprt, git HEAD) to stdout AND <Out>\match-config.txt
# before running, then prints the RESULT line from summary.json afterwards --
# the same summary handling sprt.ps1 used to do inline. scripts\sprt.ps1 and
# scripts\gauntlet.ps1 delegate here instead of calling match.py directly.
#
# Usage (from repo root):
#   powershell -ExecutionPolicy Bypass -File scripts\run_match.ps1 -A tests\bin\gm.exe -B tests\bin\gm.exe -Out tests\results\matches\smoke -Games 4 -Movetime 10 -Seed 6 -DryRun
#   From a fresh independent clone, point at the canonical ledger, e.g.:
#   powershell -ExecutionPolicy Bypass -File scripts\run_match.ps1 -A .\gm.exe -B .\gm.exe -Out <out> -Games 100 -BudgetFile C:\path\to\main-checkout\reports\budget.txt
#   (or set $env:GM_BUDGET_FILE to that path instead of passing -BudgetFile).
# Exit semantics for nested calls (sprt/gauntlet): success/DryRun end with
# `return` (loop-safe); a match.py failure throws AFTER releasing the lock.

param(
    [Parameter(Mandatory = $true)][string]$A,
    [Parameter(Mandatory = $true)][string]$B,
    [string]$AName = "A",
    [string]$BName = "B",
    [string]$AOpt = "",
    [string]$BOpt = "",
    [int]$Games = 100,
    [int]$Movetime = 30,
    [int]$Seed = 1,
    [string]$Sprt = "0,5",
    [Parameter(Mandatory = $true)][string]$Out,
    [switch]$FixedN,
    [switch]$NoResign,
    [int]$MaxPlies = 300,
    [int]$BookOffset = 0,
    [switch]$DryRun,
    [string]$ResultPrefix = "",
    [int]$QueueTimeoutSec = 0,
    [string]$LockDir = "",
    [ValidateSet("SCREEN", "FINAL", "CONTROL")][string]$BudgetTag = "SCREEN",
    [int]$ReserveGames = 400,
    [int]$ParallelSlots = 1,
    [string]$BudgetFile = ""
)

$ErrorActionPreference = "Stop"

# Pinned concurrency: P-cores (6) - 1 = 5 on the reference i7-12650H host.
# The queue serialises batches; match.py itself runs one game at a time.
$MATCH_CONCURRENCY = 5

$RepoRoot = Split-Path $PSScriptRoot -Parent
if ($ParallelSlots -lt 1) { throw "BUDGET/QUEUE REFUSED: -ParallelSlots must be >= 1 (got $ParallelSlots)" }
if ($Games -lt 0) { throw "BUDGET REFUSED: -Games must be >= 0 (got $Games)" }
$BudgetTag = $BudgetTag.ToUpperInvariant()
# Shared repo-global locations: `git rev-parse --git-common-dir` returns the
# MAIN repo's .git (absolute in a linked worktree, relative ".git" in the
# main checkout); its parent is the common root shared by all worktrees.
$CommonRoot = $RepoRoot
$CommonScripts = $PSScriptRoot
$GitCommonResolved = $false
try {
    $commonDirRaw = (& git -C $RepoRoot rev-parse --git-common-dir 2>$null | Out-String).Trim()
    if ($LASTEXITCODE -eq 0 -and $commonDirRaw) {
        $commonDir = $commonDirRaw
        if (-not [System.IO.Path]::IsPathRooted($commonDir)) {
            $commonDir = Join-Path $RepoRoot $commonDir
        }
        $commonDir = [System.IO.Path]::GetFullPath($commonDir)
        $CommonRoot = Split-Path $commonDir -Parent
        $CommonScripts = Join-Path $CommonRoot "scripts"
        New-Item -ItemType Directory -Force -Path $CommonScripts | Out-Null
        $GitCommonResolved = $true
    }
} catch { }
if (-not $GitCommonResolved) {
    Write-Warning "could not resolve git common dir (git rev-parse --git-common-dir failed); falling back to per-checkout scripts under $PSScriptRoot"
}
# -LockDir (testing override) denotes the slots PARENT dir.
$SlotsDir = if ($LockDir) { [System.IO.Path]::GetFullPath($LockDir) } else { Join-Path $CommonScripts ".match-slots" }
New-Item -ItemType Directory -Force -Path $SlotsDir | Out-Null
$BudgetLockDir = Join-Path $CommonScripts ".budget.lock"
# Budget resolution order (verifier F1): (1) explicit -BudgetFile
# parameter; (2) env var GM_BUDGET_FILE; (3) <git-common-root>\reports\
# budget.txt (main checkout and linked worktrees sharing .git resolve the
# canonical ledger there); (4) if the resolved file does not exist, fail
# closed below listing the searched paths -- never silently create a
# fresh ledger in a fresh clone and never bypass. The first CONFIGURED
# source wins (an explicitly configured but missing path fails rather
# than silently falling back to a different ledger).
$candCommon = Join-Path $CommonRoot "reports\budget.txt"
$candCommon = [System.IO.Path]::GetFullPath($candCommon)
$BudgetSource = ""
$BudgetSearched = @()
if ($BudgetFile) {
    $BudgetFile = [System.IO.Path]::GetFullPath($BudgetFile)
    $BudgetSource = "-BudgetFile parameter"
    $BudgetSearched = @("1. -BudgetFile parameter: $BudgetFile")
} elseif ($env:GM_BUDGET_FILE) {
    $BudgetFile = [System.IO.Path]::GetFullPath($env:GM_BUDGET_FILE)
    $BudgetSource = "env GM_BUDGET_FILE"
    $BudgetSearched = @("1. -BudgetFile parameter: (not set)", "2. env GM_BUDGET_FILE: $BudgetFile")
} else {
    $BudgetFile = $candCommon
    $BudgetSource = "git-common-root reports\budget.txt"
    $BudgetSearched = @("1. -BudgetFile parameter: (not set)", "2. env GM_BUDGET_FILE: (not set)", "3. git-common-root: $candCommon")
}
$BudgetMissingDetail = "BUDGET REFUSED: budget file not found (fail-closed; no ledger created, no bypass).`n" +
    "Searched (in order):`n" + (($BudgetSearched | ForEach-Object { "  $_" }) -join "`n") + "`n" +
    "Resolved budget file: $BudgetFile (source: $BudgetSource)`n" +
    "Hint: point at the canonical ledger in the ORIGINAL main checkout, e.g. -BudgetFile <main-checkout>\reports\budget.txt or `$env:GM_BUDGET_FILE = '<main-checkout>\reports\budget.txt'`n" +
    "(linked worktrees of the main checkout resolve it automatically via git-common-dir; a fresh independent clone does not)."
$ReserveGamesExplicit = $PSBoundParameters.ContainsKey("ReserveGames")

function Stamp { (Get-Date).ToString("yyyy-MM-dd HH:mm:ss zzz") }
function Get-OptValue([string]$optStr, [string]$name) {
    if (-not $optStr) { return $null }
    foreach ($part in ($optStr -split ",")) {
        $p = $part.Trim()
        if ($p -like "$name=*") { return ($p -split "=", 2)[1].Trim() }
    }
    return $null
}

# ---- opt1 budget + counting-slot helpers -----------------------------------
# $MinAgeSec: minimum lock age before a stale steal is even considered.
# Match slots keep the historical 15s. The budget lock uses 120s: its
# read-modify-write critical section lasts milliseconds, so a live holder
# never needs stealing, and the wider window closes the check-then-rename
# race where a delayed stealer could rename aside a successor's fresh live
# lock (breaking mutual exclusion -> concurrent budget-file replaces).
function Try-StealStale([string]$Path, [int]$MinAgeSec = 15) {
    $pidPath = Join-Path $Path "pid"
    if (-not (Test-Path $pidPath)) { return $false }
    $ownerPid = 0
    try { $ownerPid = [int]((Get-Content $pidPath -Raw) -join "").Trim() } catch { $ownerPid = 0 }
    if ($ownerPid -le 0) { return $false }
    $ageSecs = ((Get-Date) - (Get-Item $Path).LastWriteTime).TotalSeconds
    if ($ageSecs -le $MinAgeSec) { return $false }
    if (Get-Process -Id $ownerPid -ErrorAction SilentlyContinue) { return $false }
    # Re-verify immediately before the rename: a concurrent stealer may
    # already have replaced this lockdir with a fresh live one since the
    # checks above. Only rename if it is still the same dead, old lock.
    try {
        $ownerPid2 = [int]((Get-Content $pidPath -Raw) -join "").Trim()
        $ageSecs2 = ((Get-Date) - (Get-Item $Path).LastWriteTime).TotalSeconds
        if ($ownerPid2 -ne $ownerPid -or $ageSecs2 -le $MinAgeSec) { return $false }
        if (Get-Process -Id $ownerPid2 -ErrorAction SilentlyContinue) { return $false }
    } catch { return $false }
    $stale = "$Path.stale.$PID.$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())"
    try {
        Move-Item -LiteralPath $Path -Destination $stale -ErrorAction Stop
        Write-Host "[MATCH-QUEUE] $(Stamp) stale lock stolen ($Path owner pid $ownerPid dead, age $([Math]::Round($ageSecs))s): renamed aside to $stale"
        Remove-Item -Recurse -Force $stale -ErrorAction SilentlyContinue
        return $true
    } catch { return $false }
}

function Acquire-DirLock([string]$Path, [int]$TimeoutSec, [int]$MinAgeSec = 15) {
    $start = Get-Date
    while ($true) {
        try {
            New-Item -ItemType Directory -Path $Path -ErrorAction Stop | Out-Null
            Set-Content -Path (Join-Path $Path "pid") -Value $PID -Encoding ASCII
            return $true
        } catch {
            Try-StealStale $Path $MinAgeSec | Out-Null
            if ($TimeoutSec -gt 0 -and ((Get-Date) - $start).TotalSeconds -gt $TimeoutSec) { return $false }
            Start-Sleep -Seconds 1
        }
    }
}

function Release-DirLock([string]$Path) {
    # Owner-checked release: if this lockdir was stolen and recreated by a
    # successor, its pid file names the successor -- never delete that.
    $pidPath = Join-Path $Path "pid"
    if (Test-Path $pidPath) {
        $ownerPid = 0
        try { $ownerPid = [int]((Get-Content $pidPath -Raw) -join "").Trim() } catch { $ownerPid = 0 }
        if ($ownerPid -gt 0 -and $ownerPid -ne $PID) {
            Write-Host "[MATCH-QUEUE] $(Stamp) release skipped for $Path (owner pid $ownerPid != $PID; lock was stolen/recreated)"
            return
        }
    }
    Remove-Item -Recurse -Force $Path -ErrorAction SilentlyContinue
}

function Read-BudgetFile {
    if (-not (Test-Path $BudgetFile)) { return $null }
    $h = @{ Cap = 0; ReserveFile = 400; ScreenCap = 0; Used = 0; UsedScreen = 0; UsedFinal = 0; Lines = @() }
    $lines = @(Get-Content $BudgetFile)
    $h.Lines = $lines
    foreach ($l in $lines) {
        if ($l -match '^\s*([A-Za-z_]+)\s*=\s*(-?\d+)\s*$') {
            $k = $Matches[1]; $v = [int]$Matches[2]
            switch ($k) {
                "global_cap" { $h.Cap = $v }
                "final_reserve" { $h.ReserveFile = $v }
                "screen_cap_per_candidate" { $h.ScreenCap = $v }
                "used" { $h.Used = $v }
                "used_screen" { $h.UsedScreen = $v }
                "used_final" { $h.UsedFinal = $v }
            }
        }
    }
    return $h
}

function Write-BudgetFile($snap, [int]$used, [int]$usedScreen, [int]$usedFinal) {
    $set = @{ used = $used; used_screen = $usedScreen; used_final = $usedFinal }
    $seen = @{}
    $outLines = @(foreach ($l in $snap.Lines) {
        if ($l -match '^(\s*)([A-Za-z_]+)(\s*=\s*).*$' -and $set.ContainsKey($Matches[2])) {
            $seen[$Matches[2]] = $true
            "$($Matches[1])$($Matches[2])$($Matches[3])$($set[$Matches[2]])"
        } else { $l }
    })
    foreach ($k in @("used", "used_screen", "used_final")) {
        if (-not $seen.ContainsKey($k)) { $outLines += "$k=$($set[$k])" }
    }
    # Unique temp name per write (pid + guid): even if mutual exclusion is
    # ever lost, two writers never share/truncate one temp file. The move
    # itself is retried: on Windows a concurrent replace (or AV/indexer
    # handle) can make Move-Item fail transiently with IOException
    # "Cannot create a file when that file already exists".
    $tmp = "$BudgetFile.tmp.$PID.$([Guid]::NewGuid().ToString('N'))"
    $outLines | Set-Content -Path $tmp -Encoding UTF8
    $moved = $false; $moveErr = $null
    for ($attempt = 1; $attempt -le 5 -and -not $moved; $attempt++) {
        try {
            Move-Item -Force $tmp $BudgetFile -ErrorAction Stop
            $moved = $true
        } catch {
            $moveErr = $_
            if ($attempt -lt 5) { Start-Sleep -Milliseconds 200 }
        }
    }
    if (-not $moved) {
        Remove-Item -Force $tmp -ErrorAction SilentlyContinue
        throw $moveErr
    }
}

function Append-BudgetLog([string]$line) {
    # Same transient-sharing retry as the replace above (still under lock).
    $appended = $false; $appendErr = $null
    for ($attempt = 1; $attempt -le 5 -and -not $appended; $attempt++) {
        try {
            Add-Content -Path $BudgetFile -Value $line -Encoding UTF8 -ErrorAction Stop
            $appended = $true
        } catch {
            $appendErr = $_
            if ($attempt -lt 5) { Start-Sleep -Milliseconds 200 }
        }
    }
    if (-not $appended) { throw $appendErr }
}

function Get-EffectiveReserve($snap) {
    if ($ReserveGamesExplicit) { return $ReserveGames }
    if ($null -ne $snap -and $null -ne $snap.ReserveFile) { return [int]$snap.ReserveFile }
    return $ReserveGames
}

function Invoke-BudgetGate([bool]$Reserve) {
    if (-not (Test-Path $BudgetFile)) { return @{ Ok = $false; Missing = $true } }
    # 120s stale floor for the budget lock only (slots keep 15s): the
    # read-modify-write below is milliseconds long, so never steal young.
    if (-not (Acquire-DirLock $BudgetLockDir 60 120)) { throw "BUDGET REFUSED: could not acquire budget lock $BudgetLockDir within 60s" }
    try {
        $snap = Read-BudgetFile
        $effRes = Get-EffectiveReserve $snap
        $avail = if ($BudgetTag -eq "FINAL") { $snap.Cap - $snap.Used } else { $snap.Cap - $snap.Used - $effRes }
        $ok = ($Games -le $avail)
        $info = @{ Ok = $ok; Cap = $snap.Cap; Used = $snap.Used; UsedScreen = $snap.UsedScreen; UsedFinal = $snap.UsedFinal; ReserveFile = $snap.ReserveFile; EffectiveReserve = $effRes; Available = $avail; Reserved = 0 }
        if ($ok -and $Reserve) {
            $used2 = $snap.Used + $Games
            $us = $snap.UsedScreen; $uf = $snap.UsedFinal
            if ($BudgetTag -eq "FINAL") { $uf += $Games } else { $us += $Games }
            Write-BudgetFile $snap $used2 $us $uf
            Append-BudgetLog "#log $(Stamp) | $BudgetTag | requested=$Games | played=0 | out=$Out | RESERVE reserved=$Games used_now=$used2 note=reserved-at-start"
            $info.Reserved = $Games; $info.UsedAfter = $used2
        }
        return $info
    } finally { Release-DirLock $BudgetLockDir }
}

function Invoke-BudgetReconcile([int]$Reserved, [int]$Played) {
    if ($Reserved -le 0) { return }
    if (-not (Acquire-DirLock $BudgetLockDir 60 120)) {
        Write-Warning "BUDGET RECONCILE FAILED: could not acquire budget lock $BudgetLockDir; counters still hold reservation of $Reserved games (tag=$BudgetTag out=$Out) -- reconcile by hand"
        return
    }
    try {
        $snap = Read-BudgetFile
        if ($null -ne $snap) {
            $delta = $Played - $Reserved
            $used2 = [Math]::Max(0, $snap.Used + $delta)
            $us = $snap.UsedScreen; $uf = $snap.UsedFinal
            if ($BudgetTag -eq "FINAL") { $uf = [Math]::Max(0, $uf + $delta) } else { $us = [Math]::Max(0, $us + $delta) }
            Write-BudgetFile $snap $used2 $us $uf
            Append-BudgetLog "#log $(Stamp) | $BudgetTag | requested=$Games | played=$Played | out=$Out | RECONCILED reserved=$Reserved delta=$delta used_now=$used2"
            Write-Host "[BUDGET] $(Stamp) reconciled tag=$BudgetTag reserved=$Reserved played=$Played delta=$delta used_now=$used2 file=$BudgetFile"
        }
    } finally { Release-DirLock $BudgetLockDir }
}

function Acquire-MatchSlot {
    $start = Get-Date
    while ($true) {
        for ($i = 0; $i -lt $ParallelSlots; $i++) {
            $p = Join-Path $SlotsDir "slot$i"
            try {
                New-Item -ItemType Directory -Path $p -ErrorAction Stop | Out-Null
                Set-Content -Path (Join-Path $p "pid") -Value $PID -Encoding ASCII
                Set-Content -Path (Join-Path $p "slot") -Value $i -Encoding ASCII
                return @{ Index = $i; Path = $p }
            } catch { Try-StealStale $p | Out-Null }
        }
        if ($QueueTimeoutSec -gt 0 -and ((Get-Date) - $start).TotalSeconds -gt $QueueTimeoutSec) { return $null }
        Start-Sleep -Seconds 1
    }
}

foreach ($bin in @($A, $B)) {
    if (-not (Test-Path $bin)) { throw "engine binary not found: $bin (build it first, e.g. mingw32-make / mingw32-make release)" }
}
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python3 -ErrorAction SilentlyContinue).Source }
if (-not $py) { throw "python not found on PATH (tests\match.py needs it plus python-chess)" }
& $py -c "import chess" 2>$null
if ($LASTEXITCODE -ne 0) { throw "python-chess not importable by $py -- install with: pip install python-chess" }

$matchArgs = @("tests\match.py", "--a", $A, "--a-name", $AName, "--b", $B, "--b-name", $BName,
               "--games", $Games, "--movetime", $Movetime, "--seed", $Seed, "--sprt", $Sprt, "--out", $Out,
               "--max-plies", $MaxPlies, "--book-offset", $BookOffset)
if ($AOpt) { $matchArgs += @("--a-opt", $AOpt) }
if ($BOpt) { $matchArgs += @("--b-opt", $BOpt) }
if ($FixedN) { $matchArgs += @("--fixed-n") }
if ($NoResign) { $matchArgs += @("--no-resign") }

$cpuName = "unknown"; $cpuCores = "unknown"; $cpuThreads = "unknown"
try {
    $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
    if ($cpu) {
        $cpuName = ($cpu.Name).Trim()
        $cpuCores = $cpu.NumberOfCores
        $cpuThreads = $cpu.NumberOfLogicalProcessors
    }
} catch { }
$gitHead = "unknown"
try {
    $h = git -C $RepoRoot rev-parse --short HEAD 2>$null
    if ($LASTEXITCODE -eq 0 -and $h) { $gitHead = ($h | Out-String).Trim() }
} catch { }
$hashA = Get-OptValue $AOpt "Hash"; if ($null -eq $hashA) { $hashA = "(not passed; engine default 128)" }
$hashB = Get-OptValue $BOpt "Hash"; if ($null -eq $hashB) { $hashB = "(not passed; engine default 128)" }

$SlotIdForConfig = "none (not acquired)"
$BudgetInfoForConfig = "not checked"
$BudgetReservedForConfig = 0
function Emit-Config([string]$queueState, [double]$waitSecs) {
    $lines = @(
        "== MATCH CONFIG (run_match.ps1 queue wrapper) ==",
        "date=$(Stamp)",
        "host=$env:COMPUTERNAME",
        "cpu_model=$cpuName",
        "cpu_cores_total=$cpuCores cpu_threads=$cpuThreads cpu_p_cores=6 (i7-12650H hybrid reference topology)",
        "match_concurrency=$MATCH_CONCURRENCY (pinned: P-cores(6)-1; counting slots enforce at most ParallelSlots match batches at once)",
        "engine_a=$A name=$AName opts=$AOpt",
        "engine_b=$B name=$BName opts=$BOpt",
        "hash_a=$hashA",
        "hash_b=$hashB",
        "movetime_ms=$Movetime",
        "book=24-opening (tests/match.py builtin)",
        "seed=$Seed games=$Games sprt=$Sprt fixed_n=$($FixedN.IsPresent) no_resign=$($NoResign.IsPresent) max_plies=$MaxPlies book_offset=$BookOffset",
        "git_head=$gitHead",
        "lock=$SlotsDir (counting slots slot0..slot$($ParallelSlots - 1); state=$queueState wait_seconds=$([Math]::Round($waitSecs, 1)))",
        "slot=$SlotIdForConfig parallel_slots=$ParallelSlots",
        "budget_tag=$BudgetTag budget_file=$BudgetFile games_reserved=$BudgetReservedForConfig budget_info=$BudgetInfoForConfig",
        "out=$Out",
        "match_command=$py $($matchArgs -join ' ')",
        "== END MATCH CONFIG =="
    )
    foreach ($l in $lines) { Write-Host $l }
    New-Item -ItemType Directory -Force -Path $Out | Out-Null
    $lines | Set-Content -Path (Join-Path $Out "match-config.txt") -Encoding UTF8
}

# ---- budget gate (opt1): pre-check, fail fast before any slot wait ----
$budgetGate = $null
if (-not (Test-Path $BudgetFile)) {
    if ($DryRun) {
        Write-Warning "BUDGET: $BudgetMissingDetail (DryRun only warns; a real run would be refused fail-closed)"
        $BudgetInfoForConfig = "MISSING file=$BudgetFile"
    } else {
        throw $BudgetMissingDetail
    }
} else {
    $budgetGate = Invoke-BudgetGate $false
    $BudgetInfoForConfig = "tag=$BudgetTag cap=$($budgetGate.Cap) used=$($budgetGate.Used) used_screen=$($budgetGate.UsedScreen) used_final=$($budgetGate.UsedFinal) reserve=$($budgetGate.EffectiveReserve) available=$($budgetGate.Available) requested=$Games"
    Write-Host "[BUDGET] $(Stamp) gate tag=$BudgetTag requested=$Games cap=$($budgetGate.Cap) used=$($budgetGate.Used) reserve=$($budgetGate.EffectiveReserve) available=$($budgetGate.Available) file=$BudgetFile"
    if (-not $budgetGate.Ok) {
        throw "BUDGET REFUSED: tag=$BudgetTag requested $Games games exceeds available $($budgetGate.Available) (cap=$($budgetGate.Cap) used=$($budgetGate.Used) reserve=$($budgetGate.EffectiveReserve) file=$BudgetFile)"
    }
}

if ($DryRun) {
    Write-Host "[MATCH-QUEUE] $(Stamp) DRY-RUN: not acquiring slot ($SlotsDir); printing config + command only."
    Emit-Config "dry-run (slot not acquired)" 0
    return
}

# ---- acquire a counting slot (atomic create-or-fail), with stale steal ----
$waitStart = Get-Date
Write-Host "[MATCH-QUEUE] $(Stamp) waiting for a free slot in $SlotsDir (ParallelSlots=$ParallelSlots; MATCH_CONCURRENCY=$MATCH_CONCURRENCY)"
$slot = Acquire-MatchSlot
if ($null -eq $slot) { throw "timed out after ${QueueTimeoutSec}s waiting for a free match slot in $SlotsDir (ParallelSlots=$ParallelSlots)" }
$waitSecs = ((Get-Date) - $waitStart).TotalSeconds
$SlotIdForConfig = "$($slot.Index) path=$($slot.Path)"
$acquiredAt = Get-Date
Write-Host "[MATCH-QUEUE] $(Stamp) acquired slot $($slot.Index) ($($slot.Path)) after waiting $([Math]::Round($waitSecs, 1))s (pid=$PID)"

# ---- reserve the requested games under the short budget lock (authoritative) ----
$reserveGate = Invoke-BudgetGate $true
if (-not $reserveGate.Ok) {
    Release-DirLock $slot.Path
    throw "BUDGET REFUSED: tag=$BudgetTag requested $Games games exceeds available $($reserveGate.Available) at reservation time (cap=$($reserveGate.Cap) used=$($reserveGate.Used) reserve=$($reserveGate.EffectiveReserve) file=$BudgetFile)"
}
$BudgetReservedForConfig = $reserveGate.Reserved
$usedAfterReserve = if ($reserveGate.ContainsKey("UsedAfter")) { $reserveGate.UsedAfter } else { $reserveGate.Used }
$BudgetInfoForConfig = "tag=$BudgetTag cap=$($reserveGate.Cap) used_before=$($reserveGate.Used) used_after_reserve=$usedAfterReserve reserve=$($reserveGate.EffectiveReserve) available_before=$($reserveGate.Available) requested=$Games"
Write-Host "[BUDGET] $(Stamp) reserved tag=$BudgetTag games=$Games used_now=$usedAfterReserve file=$BudgetFile"

$matchRc = 0
$gamesPlayed = $null
try {
    Emit-Config "acquired slot $($slot.Index) at $(Stamp)" $waitSecs
    if (Test-Path "$Out\summary.json") { Write-Host "WARNING: $Out already has a summary.json; match.py will overwrite its games/summary files." }
    & $py @matchArgs
    $matchRc = $LASTEXITCODE
    if ($matchRc -eq 0) {
        $s = Get-Content "$Out\summary.json" -Raw | ConvertFrom-Json
        $gamesPlayed = [int]$s.n_games
        $verdict = "n/a (SPRT off or fixed-n)"
        if ($s.sprt) { $verdict = "$($s.sprt.verdict) (LLR=$('{0:N3}' -f $s.sprt.llr), bounds [$('{0:N3}' -f $s.sprt.lower), $('{0:N3}' -f $s.sprt.upper)])" }
        Write-Host ("RESULT {0}Elo={1:N1} 95%CI=[{2:N1},{3:N1}] games={4} WDL(A)={5}-{6}-{7} verdict={8}" -f `
            $ResultPrefix, $s.elo, $s.ci95[0], $s.ci95[1], $s.n_games, $s.wdl_a[0], $s.wdl_a[1], $s.wdl_a[2], $verdict)
    }
} finally {
    try {
        $playedForBudget = $Games
        if ($null -ne $gamesPlayed) { $playedForBudget = [int]$gamesPlayed }
        elseif (Test-Path "$Out\summary.json") {
            try { $playedForBudget = [int]((Get-Content "$Out\summary.json" -Raw | ConvertFrom-Json).n_games) } catch { $playedForBudget = $Games }
        }
        Invoke-BudgetReconcile $BudgetReservedForConfig $playedForBudget
    } catch { Write-Warning "BUDGET RECONCILE FAILED (continuing to slot release): $($_.Exception.Message)" }
    Release-DirLock $slot.Path
    Write-Host "[MATCH-QUEUE] $(Stamp) released slot $($slot.Index) ($($slot.Path)) (held $([Math]::Round(((Get-Date) - $acquiredAt).TotalSeconds, 1))s)"
}
if ($matchRc -ne 0) { throw "tests\match.py failed with exit code $matchRc (run via run_match queue wrapper; slot released, budget reconciled)" }
