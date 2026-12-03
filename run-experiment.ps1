<#
.SYNOPSIS
  One-shot experiment runner: ensure the proxy is up in docker-desktop WSL,
  verify the container can reach it, then run the official game image.

.NOTES
  ASCII-only on purpose: Windows PowerShell 5.1 mis-parses BOM-less UTF-8
  scripts that contain CJK comments, which breaks quoting further down.

  Why a proxy: the container's own egress to api.deepseek.com fails with
  TLS EOF, so model calls are tunnelled through proxy.py running inside the
  docker-desktop WSL distro, reachable from the container at <ProxyIp>:<ProxyPort>.
#>
param(
  [string]$Package = "agent-craft.zip",
  [string]$Scenes  = "agent/exp-craft/scenes-stone.json",
  [string]$Output  = "agent/exp-craft/practice-output",
  [string]$Only    = "",
  [string]$ProxyIp = "172.28.95.253",
  [int]$ProxyPort  = 8899,
  [string]$Image   = "docker.io/streetartist/uestc-minecraft-controller"
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$root = 'E:\Competition\AI edgeless cup\B'
$envFile = Join-Path $root '.env'
if (-not (Test-Path $envFile)) { Write-Output "ERROR: missing .env"; exit 1 }
# 2026-12-04: 模型通道从个人 DeepSeek 切到官方赛事额度（api.uestcai.top / deepseek-flash）。
# 官方 key 存在 .env 的 UESTC_KEY；想切回个人 key 就把下面这个行首改成 DS_API_KEY=*。
$key = ((Get-Content $envFile | Where-Object { $_ -like 'UESTC_KEY=*' }) -split '=', 2)[1]
if (-not $key) { Write-Output "ERROR: UESTC_KEY not found in .env"; exit 1 }
$key = $key.Trim()

# ---------- 1. proxy ----------
# The proxy only has to outlive THIS command, because the docker run happens
# inside it. So start it as a child process (the parent stays alive for the
# whole run) and kill it at the end. A detached background job proved
# unreliable: the WSL distro gets torn down when nothing holds it open.
Write-Output "=== 1. proxy check ==="
$proxyProc = $null
$listening = wsl -d docker-desktop -- netstat -tln 2>&1 | Select-String ":$ProxyPort"
if ($listening) {
  Write-Output "already listening on :$ProxyPort"
} else {
  Write-Output "not listening, starting as child process"
  $mapped = (wsl -d docker-desktop -- wslpath -u 'E:/Competition/AI edgeless cup/B/proxy.py' 2>&1).Trim()
  wsl -d docker-desktop -- cp "$mapped" /tmp/proxy.py 2>&1
  $proxyProc = Start-Process -FilePath 'wsl.exe' `
    -ArgumentList '-d','docker-desktop','python3','-u','/tmp/proxy.py' `
    -WindowStyle Hidden -PassThru
  Start-Sleep -Seconds 3
  $listening = wsl -d docker-desktop -- netstat -tln 2>&1 | Select-String ":$ProxyPort"
  if (-not $listening) {
    Write-Output "ERROR: proxy did not start"
    if ($proxyProc) { Stop-Process -Id $proxyProc.Id -Force -ErrorAction SilentlyContinue }
    exit 1
  }
  Write-Output "listening on :$ProxyPort (helper pid $($proxyProc.Id))"
}

# ---------- 2. container -> proxy ----------
Write-Output "=== 2. container reachability ==="
$pyProbe = "import socket;s=socket.socket();s.settimeout(4);s.connect(('" + $ProxyIp + "'," + $ProxyPort + "));print('OPEN');s.close()"
$probe = docker run --rm --platform linux/amd64 --entrypoint python3 $Image -c $pyProbe 2>&1
Write-Output $probe
if ($probe -notmatch 'OPEN') { Write-Output "ERROR: container cannot reach proxy, abort"; exit 1 }

# ---------- 3. run ----------
Write-Output "=== 3. run ($Package) ==="
$dockerArgs = @(
  'run', '--rm', '--init', '--platform', 'linux/amd64',
  '--cpus', '4', '--memory', '4g', '--memory-swap', '4g',
  '--pids-limit', '512', '--shm-size', '512m',
  '--mount', "type=bind,source=$root,target=/workspace",
  '--workdir', '/tmp',
  '-e', 'PYTHONPATH=/workspace', '-e', 'PYTHONDONTWRITEBYTECODE=1',
  '-e', "HTTPS_PROXY=http://${ProxyIp}:${ProxyPort}",
  '-e', "HTTP_PROXY=http://${ProxyIp}:${ProxyPort}",
  '-e', 'NO_PROXY=127.0.0.1,localhost,0.0.0.0',
  '-e', "UESTC_MODEL_API_KEY=$key",
  '-e', 'UESTC_MODEL_NAME=deepseek-flash',
  '-e', 'UESTC_MODEL_API_URL=https://api.uestcai.top/v1/chat/completions',
  '--entrypoint', 'xvfb-run', $Image, '-a', 'python3', '-u',
  '/workspace/wujie-world-starter/practice.py',
  '--package', "/workspace/$Package",
  '--scenes', "/workspace/$Scenes",
  '--output', "/workspace/$Output"
)
if ($Only) { $dockerArgs += @('--only', $Only) }

& docker @dockerArgs 2>&1 | Select-String 'completed|error|Results|Error'

# ---------- 4. summarize ----------
Write-Output "=== 4. latest result ==="
$latest = Get-ChildItem (Join-Path $root $Output) -Directory -ErrorAction SilentlyContinue |
          Sort-Object LastWriteTime | Select-Object -Last 1
if ($latest) {
  Write-Output "world: $($latest.Name)"
  $ev = Join-Path $latest.FullName 'evidence'
  if (Test-Path $ev) {
    Get-ChildItem $ev -Directory | ForEach-Object {
      $p = Join-Path $_.FullName 'outcome.json'
      if (Test-Path $p) {
        $raw = Get-Content $p -Raw
        $term  = [regex]::Match($raw, '"termination":\s*"([^"]+)"').Groups[1].Value
        $steps = [regex]::Match($raw, '"action_count":\s*(\d+)').Groups[1].Value
        $goals = [regex]::Matches($raw, '\{"id":\s*"([^"]+)",\s*"completed":\s*(true|false)\}') |
                 ForEach-Object { "$($_.Groups[1].Value)=$($_.Groups[2].Value)" }
        Write-Output ("  evidence{0}: {1} steps={2}  {3}" -f $_.Name, $term, $steps, ($goals -join ' '))
      } else {
        Write-Output ("  evidence{0}: no outcome.json (process failure)" -f $_.Name)
      }
    }
  }
}

# ---------- 5. cleanup ----------
if ($proxyProc) {
  Write-Output "=== 5. stop proxy ==="
  wsl -d docker-desktop -- pkill -f /tmp/proxy.py 2>&1 | Out-Null
}
