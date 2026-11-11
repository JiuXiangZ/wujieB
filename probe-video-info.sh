#!/bin/sh
# 只读检查：录像帧数/帧率/时长 与 steps.jsonl 行数的对应关系
W=/workspace/agent/exp-craft/practice-output
for d in world-6ta4mhxo world-711yoexy; do
  echo "=== $d ==="
  ffprobe -v error -select_streams v:0 \
    -show_entries stream=nb_frames,r_frame_rate,duration \
    -of default=nw=1 "$W/$d/evidence/1/replay.mp4"
  echo "--- steps 行数 ---"
  wc -l < "$W/$d/evidence/1/steps.jsonl"
  echo "--- trajectory.json ---"
  head -c 300 "$W/$d/evidence/1/trajectory.json"
  echo
done
