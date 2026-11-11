#!/bin/sh
# 按「步号 = 帧号」精确抽帧（1 环境步 = 1 帧 @20fps）
# 用途：把合成阶段（日志里 step 528~600）单独抽出来，方便核对
set -e
W=/workspace/agent/exp-craft/practice-output
OUT=/workspace/.tmp-frames

# seed42：839 步；合成在 528~600
rm -rf "$OUT/s42n"; mkdir -p "$OUT/s42n"
for n in 100 400 528 540 560 580 600 700 839; do
  ffmpeg -y -loglevel error -i "$W/world-6ta4mhxo/evidence/1/replay.mp4" \
    -vf "select='eq(n\,$n)'" -vframes 1 "$OUT/s42n/step$(printf '%04d' $n).png"
done

# seed44：603 步；取关键点
rm -rf "$OUT/s44n"; mkdir -p "$OUT/s44n"
for n in 100 300 450 500 550 603; do
  ffmpeg -y -loglevel error -i "$W/world-711yoexy/evidence/1/replay.mp4" \
    -vf "select='eq(n\,$n)'" -vframes 1 "$OUT/s44n/step$(printf '%04d' $n).png"
done

ls -1 "$OUT/s42n" "$OUT/s44n"
