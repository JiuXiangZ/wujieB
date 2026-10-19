# run-practice.ps1
# Run the local Minecraft practice run and open the result.
# Double-click run-practice.bat, or run:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\run-practice.ps1

$ErrorActionPreference = "Stop"

$DockerBin = "C:\Users\JiuXiangZ\AppData\Local\Programs\DockerDesktop\resources\bin"
$env:PATH = "$DockerBin;$env:PATH"

$Work  = $PSScriptRoot
$Image = "docker.io/streetartist/uestc-minecraft-controller"

Write-Host ""
Write-Host "[1/3] Starting practice run. Live log is printed below." -ForegroundColor Cyan
Write-Host "      (Only the 'woodcraft' tutorial scene. Remove '--only woodcraft' to run all scenes.)"
Write-Host ""

docker run --name wujie-minecraft-practice --rm --init --platform linux/amd64 `
  --cpus 4 --memory 4g --memory-swap 4g --pids-limit 512 --shm-size 512m --network none `
  --mount "type=bind,source=$Work,target=/workspace" --workdir /tmp `
  -e PYTHONPATH=/workspace -e PYTHONDONTWRITEBYTECODE=1 `
  --entrypoint xvfb-run $Image -a python3 -u /workspace/practice.py `
  --package /workspace/agent.zip --scenes /workspace/practice-scenes.json `
  --output /workspace/practice-output --only woodcraft

Write-Host ""
Write-Host "[2/3] Finished. Looking for the newest result folder ..." -ForegroundColor Cyan
$latest = Get-ChildItem (Join-Path $Work "practice-output") -Directory |
          Sort-Object LastWriteTime -Descending | Select-Object -First 1
Write-Host "      Result folder: $($latest.FullName)" -ForegroundColor Green

Write-Host "[3/3] Opening review.html in your browser ..." -ForegroundColor Cyan
Start-Process (Join-Path $latest.FullName "review.html")

Write-Host ""
Write-Host "Other files you can open yourself:" -ForegroundColor Yellow
Write-Host "  review.html            -> summary page + replay"
Write-Host "  evidence\1\replay.mp4  -> video replay of the run"
Write-Host "  evidence\1\steps.jsonl -> one line per step (Notepad can open it)"
Write-Host ""
Read-Host "Press Enter to close this window"
