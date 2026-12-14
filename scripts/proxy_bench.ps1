# Paired interleaved bench proxy (opt1 Phase 0). Runs `<engine> bench <Depth>`
# for A and B in alternating order (AB BA AB BA ...), optionally pinning every
# run to ONE logical processor, and reports median engine-ms / nodes / nps /
# spread and the per-pair A-faster count. Timing source is the engine-reported
# `total-ms` from the bench-signature line (search ms summed over positions;
# excludes process startup), with wall-clock recorded as a secondary column.
# For a self-vs-self baseline the nodes + signature MUST be identical on every
# run (deterministic bench); a mismatch with A==B is a hard error (exit 3).
#
# P-core pinning (Windows): logical processors are classified with
# GetLogicalProcessorInformationEx (kernel32, RELATIONSHIP_PROCESSOR_CORE):
# each core record carries Flags (bit0 = SMT sibling present), an
# EfficiencyClass byte (higher = more performant core type) and a processor
# mask. On the reference i7-12650H this yields 6 cores with EfficiencyClass 1
# (P-cores, 2 logical each: 0-11) and 4 with EfficiencyClass 0 (E-cores,
# logical 12-15). P-cores = cores at the maximum EfficiencyClass; the pinned
# logical processor defaults to the lowest logical index of the first P-core.
# Fallbacks, in order: (1) SMT heuristic -- cores whose mask has popcount 2
# are P-cores (true for Intel hybrid parts where only P-cores are SMT);
# (2) logical processor 0 with a warning. -Core overrides everything;
# -NoPin disables pinning (affinity is set via [Process]::ProcessorAffinity
# immediately after Start-Process; the ~ms before the pin lands is startup
# only, outside the engine's search-ms accounting). Limitation: masks are
# read as processor-group 0 affinity; hosts with >64 logical processors /
# multiple groups are not expected on this bench host.
#
# -Baseline appends a dated section to <commonRoot>\reports\opt1\baselines.md
# (<commonRoot> resolved via `git rev-parse --git-common-dir`, i.e. the MAIN
# checkout -- reports/ is gitignored and shared across worktrees).
#
# Usage (from repo root):
#   powershell -ExecutionPolicy Bypass -File scripts\proxy_bench.ps1 -A gm_tools.exe -B gm_tools.exe -Pairs 8 -Depth 12
#   powershell -ExecutionPolicy Bypass -File scripts\proxy_bench.ps1 -Baseline
param(
    [string]$A = "",
    [string]$B = "",
    [int]$Pairs = 8,
    [int]$Depth = 12,
    [int]$Core = -1,
    [switch]$NoPin,
    [int]$Warmup = 1,
    [switch]$Baseline,
    [string]$BaselineFile = "",
    [string]$JsonOut = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path $PSScriptRoot -Parent

function Stamp { (Get-Date).ToString("yyyy-MM-dd HH:mm:ss zzz") }

function Resolve-Engine([string]$given, [string]$which) {
    if ($given) { return $given }
    foreach ($cand in @("gm_tools.exe", "gm.exe", "tests\bin\gm.exe")) {
        $p = Join-Path $RepoRoot $cand
        if (Test-Path $p) { return $p }
    }
    throw "proxy_bench: no engine for $which (pass -$which <path>, or build gm_tools.exe/gm.exe first)"
}
$A = Resolve-Engine $A "A"
if (-not $B) { $B = $A } else { $B = Resolve-Engine $B "B" }
foreach ($bin in @($A, $B)) {
    if (-not (Test-Path $bin)) { throw "proxy_bench: engine binary not found: $bin" }
}
if ($Pairs -lt 1) { throw "proxy_bench: -Pairs must be >= 1" }
if ($Depth -lt 1) { throw "proxy_bench: -Depth must be >= 1" }

# ---- hybrid topology via GetLogicalProcessorInformationEx ------------------
function Get-HybridTopology {
    $code = @'
using System;
using System.Runtime.InteropServices;
public static class GmProxyCpuInfo {
  [DllImport("kernel32.dll", SetLastError=true)]
  public static extern bool GetLogicalProcessorInformationEx(int RelationshipType, IntPtr Buffer, ref uint ReturnedLength);
  static int Pop(ulong x){ int n=0; while(x!=0){ n++; x&=x-1; } return n; }
  // Returns one "effClass|mask" line per ProcessorCore record (group 0 masks).
  public static string DumpCores(){
    uint len=0; GetLogicalProcessorInformationEx(0xffff, IntPtr.Zero, ref len);
    if(len==0) return "";
    IntPtr buf=Marshal.AllocHGlobal((int)len);
    try{
      if(!GetLogicalProcessorInformationEx(0xffff, buf, ref len)) return "";
      var sb=new System.Text.StringBuilder(); uint off=0;
      while(off<len){
        int rel=Marshal.ReadInt32(buf,(int)off);
        uint sz=(uint)Marshal.ReadInt32(buf,(int)off+4);
        if(sz==0) break;
        if(rel==0){
          byte eff=Marshal.ReadByte(buf,(int)off+9);
          ulong mask=(ulong)Marshal.ReadInt64(buf,(int)off+32);
          sb.AppendLine(eff.ToString() + "|" + mask.ToString());
        }
        off+=sz;
      }
      return sb.ToString();
    } finally { Marshal.FreeHGlobal(buf); }
  }
}
'@
    try {
        Add-Type -TypeDefinition $code -Language CSharp -ErrorAction Stop
        $raw = [GmProxyCpuInfo]::DumpCores()
        if (-not $raw) { throw "empty topology dump" }
        $cores = @()
        foreach ($line in ($raw -split "`n")) {
            $line = $line.Trim()
            if (-not $line) { continue }
            $parts = $line -split "\|"
            $mask = [uint64]$parts[1]
            $logical = @()
            for ($i = 0; $i -lt 64; $i++) { if ($mask -band ([uint64]1 -shl $i)) { $logical += $i } }
            $cores += @{ Eff = [int]$parts[0]; Mask = $mask; Logical = $logical }
        }
        if ($cores.Count -eq 0) { throw "no ProcessorCore records" }
        $maxEff = ($cores | ForEach-Object { $_.Eff } | Measure-Object -Maximum).Maximum
        $pCores = @($cores | Where-Object { $_.Eff -eq $maxEff })
        $method = "GetLogicalProcessorInformationEx EfficiencyClass (max=$maxEff = P-core)"
        if (@($cores | Where-Object { $_.Eff -ne $maxEff }).Count -eq 0 -or $pCores.Count -eq $cores.Count) {
            # Homogeneous host (or API collapsed classes): SMT heuristic.
            $smt = @($cores | Where-Object { $_.Logical.Count -ge 2 })
            if ($smt.Count -gt 0 -and $smt.Count -lt $cores.Count) {
                $pCores = $smt
                $method = "SMT heuristic fallback (cores with >=2 logical processors = P)"
            } else {
                $pCores = $cores
                $method = "homogeneous topology (no P/E split detected)"
            }
        }
        $pLogical = @($pCores | ForEach-Object { $_.Logical } | Sort-Object)
        $pFirst = @($pCores | ForEach-Object { ($_.Logical | Sort-Object)[0] } | Sort-Object)
        return @{ Cores = $cores; PCores = $pCores; PLogical = $pLogical; PFirstLogical = $pFirst; Method = $method }
    } catch {
        Write-Warning "proxy_bench: hybrid topology detection failed ($($_.Exception.Message)); falling back to logical processor 0"
        return @{ Cores = @(); PCores = @(); PLogical = @(0); PFirstLogical = @(0); Method = "fallback: logical processor 0 (detection failed)" }
    }
}

$topo = Get-HybridTopology
$pinCore = $Core
if ($NoPin) { $pinCore = -1 }
elseif ($pinCore -lt 0) { $pinCore = [int]$topo.PFirstLogical[0] }
Write-Host "[PROXY] $(Stamp) topology: $($topo.Cores.Count) physical cores, P-logical=[$($topo.PLogical -join ',')] method=$($topo.Method)"
Write-Host "[PROXY] $(Stamp) pinning to logical processor $pinCore (NoPin=$($NoPin.IsPresent)); A=$A B=$B pairs=$Pairs depth=$Depth"

function Median([double[]]$xs) {
    if ($xs.Count -eq 0) { return [double]::NaN }
    $s = @($xs | Sort-Object)
    $n = $s.Count
    if ($n % 2 -eq 1) { return [double]$s[[int](($n - 1) / 2)] }
    return [double](($s[$n / 2 - 1] + $s[$n / 2]) / 2.0)
}

function Invoke-BenchRun([string]$engine, [string]$label) {
    $outFile = Join-Path ([System.IO.Path]::GetTempPath()) ("gmproxy_{0}_{1}.out" -f $PID, [Guid]::NewGuid().ToString("N"))
    $errFile = "$outFile.err"
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $p = Start-Process -FilePath $engine -ArgumentList @("bench", "$Depth") -PassThru -NoNewWindow `
        -RedirectStandardOutput $outFile -RedirectStandardError $errFile
    if ($pinCore -ge 0) {
        try { $p.ProcessorAffinity = [IntPtr]::new([int64]1 -shl $pinCore) }
        catch { Write-Warning "proxy_bench: could not pin pid $($p.Id) to core $pinCore : $($_.Exception.Message)" }
    }
    $p.WaitForExit()
    $sw.Stop()
    $text = ""
    if (Test-Path $outFile) { $text = Get-Content $outFile -Raw }
    Remove-Item $outFile, $errFile -Force -ErrorAction SilentlyContinue
    $m = [regex]::Match($text, "bench-signature\s+(\S+)\s+total-nodes\s+(\d+)\s+total-ms\s+(\d+)\s+nps\s+(\d+)\s+positions\s+(\d+)\s+depth\s+(\d+)")
    if (-not $m.Success) { throw "proxy_bench: could not parse bench output for $label ($engine); got: $($text.Substring(0, [Math]::Min(300, $text.Length)))" }
    return @{
        Label = $label; Engine = $engine; Sig = $m.Groups[1].Value
        Nodes = [long]$m.Groups[2].Value; Ms = [long]$m.Groups[3].Value
        Nps = [long]$m.Groups[4].Value; Positions = [int]$m.Groups[5].Value
        DepthSeen = [int]$m.Groups[6].Value; WallMs = [long]$sw.Elapsed.TotalMilliseconds
    }
}

for ($w = 0; $w -lt $Warmup; $w++) {
    $null = Invoke-BenchRun $A "warmup"
    Write-Host "[PROXY] $(Stamp) warmup $($w + 1)/$Warmup done (discarded)"
}

$runs = @()
$aFaster = 0
for ($i = 0; $i -lt $Pairs; $i++) {
    $pairRuns = @{}
    $order = if ($i % 2 -eq 0) { @("A", "B") } else { @("B", "A") }
    foreach ($which in $order) {
        $eng = if ($which -eq "A") { $A } else { $B }
        $r = Invoke-BenchRun $eng $which
        $r.Pair = $i; $r.Order = ($order -join "")
        $pairRuns[$which] = $r
        $runs += $r
        Write-Host ("[PROXY] pair={0} order={1} run={2} ms={3} wall_ms={4} nodes={5} nps={6} sig={7}" -f $i, $r.Order, $which, $r.Ms, $r.WallMs, $r.Nodes, $r.Nps, $r.Sig)
    }
    if ($pairRuns["A"].Ms -lt $pairRuns["B"].Ms) { $aFaster++ }
}

$aRuns = @($runs | Where-Object { $_.Label -eq "A" })
$bRuns = @($runs | Where-Object { $_.Label -eq "B" })
$medA = Median @($aRuns | ForEach-Object { [double]$_.Ms })
$medB = Median @($bRuns | ForEach-Object { [double]$_.Ms })
$medWallA = Median @($aRuns | ForEach-Object { [double]$_.WallMs })
$allMs = @($runs | ForEach-Object { [double]$_.Ms })
$medAll = Median $allMs
$sortedAll = @($allMs | Sort-Object)
$spreadMin = $sortedAll[0]; $spreadMax = $sortedAll[-1]
$medNpsA = Median @($aRuns | ForEach-Object { [double]$_.Nps })
$medNpsB = Median @($bRuns | ForEach-Object { [double]$_.Nps })
$nodesA = @($aRuns | ForEach-Object { $_.Nodes } | Sort-Object -Unique)
$nodesB = @($bRuns | ForEach-Object { $_.Nodes } | Sort-Object -Unique)
$sigA = @($aRuns | ForEach-Object { $_.Sig } | Sort-Object -Unique)
$sigB = @($bRuns | ForEach-Object { $_.Sig } | Sort-Object -Unique)
$sameBinary = $false
try { $sameBinary = ([System.IO.Path]::GetFullPath($A) -eq [System.IO.Path]::GetFullPath($B)) } catch { }
$nodesIdentical = ($nodesA.Count -eq 1 -and $nodesB.Count -eq 1 -and $nodesA[0] -eq $nodesB[0] -and $sigA.Count -eq 1 -and $sigB.Count -eq 1 -and $sigA[0] -eq $sigB[0])
$diffPct = if ($medA -gt 0) { 100.0 * ($medB - $medA) / $medA } else { [double]::NaN }

Write-Host "== PROXY BENCH SUMMARY =="
Write-Host ("engine_a={0} engine_b={1} same_binary={2}" -f $A, $B, $sameBinary)
Write-Host ("depth={0} pairs={1} pin_core={2} method={3}" -f $Depth, $Pairs, $pinCore, $topo.Method)
Write-Host ("nodes A=[{0}] B=[{1}] identical={2} sig A=[{3}] B=[{4}]" -f ($nodesA -join ","), ($nodesB -join ","), $nodesIdentical, ($sigA -join ","), ($sigB -join ","))
Write-Host ("median_ms A={0:N1} B={1:N1} B-vs-A={2:N2}% pooled_median={3:N1} spread_min={4:N0} spread_max={5:N0}" -f $medA, $medB, $diffPct, $medAll, $spreadMin, $spreadMax)
Write-Host ("median_nps A={0:N0} B={1:N0} median_wall_ms A={2:N1}" -f $medNpsA, $medNpsB, $medWallA)
Write-Host ("pairs A-faster: {0}/{1}" -f $aFaster, $Pairs)

if ($JsonOut) {
    $obj = @{
        date = Stamp; depth = $Depth; pairs = $Pairs; pin_core = $pinCore; method = $topo.Method
        A = $A; B = $B; same_binary = $sameBinary
        median_ms_A = $medA; median_ms_B = $medB; pooled_median_ms = $medAll
        spread_min_ms = $spreadMin; spread_max_ms = $spreadMax
        median_nps_A = $medNpsA; median_nps_B = $medNpsB; median_wall_ms_A = $medWallA
        a_faster = $aFaster; nodes_identical = $nodesIdentical
        nodes_A = $nodesA; nodes_B = $nodesB; sig_A = $sigA; sig_B = $sigB
        runs = $runs
    }
    $obj | ConvertTo-Json -Depth 5 | Set-Content -Path $JsonOut -Encoding UTF8
    Write-Host "json=$JsonOut"
}

if ($Baseline) {
    if (-not $BaselineFile) {
        $commonRoot = $RepoRoot
        try {
            $raw = (& git -C $RepoRoot rev-parse --git-common-dir 2>$null | Out-String).Trim()
            if ($LASTEXITCODE -eq 0 -and $raw) {
                $cd = $raw
                if (-not [System.IO.Path]::IsPathRooted($cd)) { $cd = Join-Path $RepoRoot $cd }
                $commonRoot = Split-Path ([System.IO.Path]::GetFullPath($cd)) -Parent
            }
        } catch { }
        $BaselineFile = Join-Path $commonRoot "reports\opt1\baselines.md"
    }
    $cpuName = "unknown"
    try { $cpuName = ((Get-CimInstance Win32_Processor | Select-Object -First 1).Name).Trim() } catch { }
    New-Item -ItemType Directory -Force -Path (Split-Path $BaselineFile -Parent) | Out-Null
    $lines = @(
        "",
        "## $(Stamp) - proxy bench baseline (depth $Depth, $Pairs pairs, pinned core $pinCore)",
        "",
        "- cpu: $cpuName; topology method: $($topo.Method); P-logical=[$($topo.PLogical -join ',')]",
        "- engine_a: ``$A``; engine_b: ``$B``; same_binary: $sameBinary",
        "- signature: $($sigA -join ',') / $($sigB -join ','); nodes: A=[$($nodesA -join ',')] B=[$($nodesB -join ',')] identical: $nodesIdentical",
        "- median_ms: A=$([Math]::Round($medA, 1)) B=$([Math]::Round($medB, 1)) pooled=$([Math]::Round($medAll, 1)) (B-vs-A $([Math]::Round($diffPct, 2))%)",
        "- spread_ms: min=$spreadMin max=$spreadMax; median_nps: A=$([Math]::Round($medNpsA, 0)) B=$([Math]::Round($medNpsB, 0)); median_wall_ms_A=$([Math]::Round($medWallA, 1))",
        "- pairs A-faster: $aFaster/$Pairs",
        "- harness: scripts/proxy_bench.ps1 (interleaved pairs, engine total-ms, pinned single P-core logical processor)"
    )
    $lines | Add-Content -Path $BaselineFile -Encoding UTF8
    Write-Host "baseline appended: $BaselineFile"
}

if ($sameBinary -and -not $nodesIdentical) {
    Write-Host "ERROR: nodes/signature NOT identical across self-vs-self runs (deterministic bench violated)"
    exit 3
}
if (-not $nodesIdentical) { Write-Warning "proxy_bench: nodes/signature differ between A and B (expected when A and B are different binaries)" }
