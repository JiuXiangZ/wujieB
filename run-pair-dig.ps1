<#
  PAIR dig experiment (offline, 0 model calls).
  Runs the official game image with --network none against scenes-dig.json:
  wooden_pickaxe pre-given, goal = cobblestone, 500 steps.
  ASCII-only on purpose (PowerShell 5.1 + BOM-less UTF-8 breaks on CJK).

  Usage: powershell -NoProfile -ExecutionPolicy Bypass -File run-pair-dig.ps1
#>
param(
  [string]$Package = "agent-craft.zip",
  [string]$Scenes  = "agent/exp-craft/scenes-dig.json",
  [string]$Output  = "agent/exp-craft/practice-output-pair",
  [string]$Image   = "docker.io/streetartist/uestc-minecraft-controller"
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$root = 'E:\Competition\AI edgeless cup\B'

Write-Output "=== 0. image check ==="
$img = docker image inspect $Image --format '{{.Id}}' 2>&1
if ($LASTEXITCODE -ne 0) { Write-Output "ERROR: image missing: $img"; exit 1 }
Write-Output "image ok: $img"

Write-Output "=== 1. run ($Package / $Scenes) ==="
$dockerArgs = @(
  'run', '--rm', '--init', '--platform', 'linux/amd64',
  '--cpus', '4', '--memory', '4g', '--memory-swap', '4g',
  '--pids-limit', '512', '--shm-size', '512m',
  '--network', 'none',
  '--mount', "type=bind,source=$root,target=/workspace",
  '--workdir', '/tmp',
  '-e', 'PYTHONPATH=/workspace', '-e', 'PYTHONDONTWRITEBYTECODE=1',
  '--entrypoint', 'xvfb-run', $Image, '-a', 'python3', '-u',
  '/workspace/wujie-world-starter/practice.py',
  '--package', "/workspace/$Package",
  '--scenes', "/workspace/$Scenes",
  '--output', "/workspace/$Output"
)
& docker @dockerArgs 2>&1 | Select-String -Pattern 'completed|error|Result|Error|Traceback|invalid'

Write-Output "=== 2. latest result ==="
$latest = Get-ChildItem (Join-Path $root $Output) -Directory -ErrorAction SilentlyContinue |
          Sort-Object LastWriteTime | Select-Object -Last 1
if (-not $latest) { Write-Output "ERROR: no output dir"; exit 1 }
Write-Output "world: $($latest.Name)"

$res = Join-Path $latest.FullName 'result.json'
if (Test-Path $res) { Get-Content $res -Raw }

$ev = Join-Path $latest.FullName 'evidence'
if (Test-Path $ev) {
  Get-ChildItem $ev -Directory | ForEach-Object {
    $p = Join-Path $_.FullName 'outcome.json'
    if (Test-Path $p) { Get-Content $p -Raw } else { Write-Output "  evidence$($_.Name): no outcome.json" }
  }
}
