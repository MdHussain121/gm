# Download the prioritised Syzygy subset (tools\tb_manifest.tsv, <=20GB budget)
# into tools\tb-data\ (flat, as Fathom expects). Resumable + idempotent using
# curl.exe -C -; complete files (size match) are skipped, SHA256 verified when
# the OS provides it (Get-FileHash).
# Usage: powershell -File tools\get_tablebases.ps1 [-BudgetGB 20] [-Dest tools\tb-data] [-Mirror https://tablebase.lichess.ovh/tables/standard] [-Flat]
param(
  [double]$BudgetGB = 20,
  [string]$Dest = "tools\tb-data",
  [string]$Mirror = "https://tablebase.lichess.ovh/tables/standard",
  [switch]$Flat
)
$ErrorActionPreference = "Continue"
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not [System.IO.Path]::IsPathRooted($Dest)) { $Dest = Join-Path $repoRoot $Dest }
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
$budgetBytes = [int64]($BudgetGB * 1000000000)
$total = [int64]0; $downloaded = 0; $skipped = 0; $failed = 0
foreach ($line in Get-Content (Join-Path $PSScriptRoot "tb_manifest.tsv")) {
  if ($line -match '^\s*(#|$)') { continue }
  $p = $line -split "`t"
  if ($p.Count -lt 4) { continue }
  $name, $size, $sha, $subdir = $p[0], [int64]$p[1], $p[2], $p[3]
  if ($total + $size -gt $budgetBytes) { Write-Host "BUDGET-STOP at $name (would exceed ${BudgetGB}GB)"; break }
  $total += $size
  $localFile = Join-Path $Dest $name
  if (Test-Path $localFile) {
    $have = (Get-Item $localFile).Length
    if ($have -eq $size) {
      if ($sha) {
        $got = (Get-FileHash -Algorithm SHA256 -Path $localFile).Hash.ToLower()
        if ($got -ne $sha.ToLower()) { Write-Host "SHA-MISMATCH redownload: $name"; Remove-Item $localFile }
        else { $skipped++; continue }
      } else { $skipped++; continue }
    } elseif ($have -gt $size) { Write-Host "OVERSIZE redownload: $name"; Remove-Item $localFile }
  }
  $url = if ($Flat) { "$Mirror/$name" } else { "$Mirror/$subdir/$name" }
  Write-Host "GET $name ($size bytes) <- $url"
  & curl.exe -fL -C - -o $localFile $url
  if ($LASTEXITCODE -ne 0) { $failed++; Write-Host "FAIL $name (left partial for resume)"; continue }
  $have = (Get-Item $localFile).Length
  if ($have -ne $size) { $failed++; Write-Host "SIZE-MISMATCH $name got=$have want=$size"; continue }
  if ($sha) {
    $got = (Get-FileHash -Algorithm SHA256 -Path $localFile).Hash.ToLower()
    if ($got -ne $sha.ToLower()) { $failed++; Write-Host "SHA-MISMATCH $name"; continue }
  }
  $downloaded++
}
Write-Host "DONE downloaded=$downloaded skipped=$skipped failed=$failed accounted_bytes=$total budget_gb=$BudgetGB dest=$Dest mirror=$Mirror"
if ($failed -gt 0) { exit 1 }
