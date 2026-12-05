"""取景探针 P2：固定动作序列 + 把第一人称截图存盘，给 B3「认洞口」造样本。

目的
  · 验证「模型能不能认出洞口 / 裸露岩壁 / 裸露矿石」
  · 我们手上没有一张带洞口的截图，所以先让探针把真实种子的地形拍下来
  · **0 次模型调用**，动作全部写死，跑挂了也不影响主线代码

动作序列（共 3 × 24 + 100 = 172 步）
  ① 俯仰三档：仰 45° / 水平 / 俯 45°，每档原地转 360°（24 步 × 15°）
     转的过程中每 2 步存一张图 → 每档 12 张
  ② 再直走 100 步，每 5 步存一张 → 20 张

落盘位置
  容器内 /workspace 是宿主机 `E:\\Competition\\AI edgeless cup\\B` 的 bind mount，
  所以写到 /workspace/probes/capture/ 就等于写到宿主机的 `B\\probes\\capture\\`

命名
  每次 reset（每局）新建一个目录，名称为启动时刻的时间戳，终端会打印出来。

注意
  · 俯仰语义：观测里的 pitch **正数 = 低头**，每格 15°
  · 转向语义：动作下标 4 每 1 格 = 15°，24 格 = 360°
  · 本文件不 import model_api，纯动作回放，无任何网络调用
"""
import base64
import os
import time

OUT_ROOT = "/workspace/probes/capture"

BANDS_DEG = (-45, 0, 45)     # 仰 45° / 水平 / 俯 45°（观测 pitch：正数=低头）
SPIN_TURNS = 24              # 24 × 15° = 360°
SPIN_SAVE_EVERY = 2
WALK_STEPS = 100
WALK_SAVE_EVERY = 5

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FORWARD = [1, 0, 0, 12, 12, 0, 0, 0]


class Agent:
    def configure(self, config):
        self.dir = None
        self.saved = 0
        self.step = 0

    def reset(self, goal):
        self.step = 0
        self.saved = 0
        self.band = 0
        self.turn = 0
        self.pitch_ready = False
        self.walk = 0
        self.phase = "SPIN"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.dir = os.path.join(OUT_ROOT, stamp)
        try:
            os.makedirs(self.dir, exist_ok=True)
        except OSError as exc:
            print(f"[P2] 建目录失败 {self.dir}: {exc}", flush=True)
        print(f"[P2] 输出目录 {self.dir}", flush=True)

    # ---------- 存图 ----------
    def save(self, observation, tag):
        raw = observation.get("image_jpeg_base64") or ""
        if not raw or not self.dir:
            return
        try:
            blob = base64.b64decode(raw)
        except (ValueError, TypeError):
            return
        name = f"s{self.step:04d}_{tag}.jpg"
        path = os.path.join(self.dir, name)
        try:
            with open(path, "wb") as handle:
                handle.write(blob)
            self.saved += 1
        except OSError as exc:
            print(f"[P2] 写图失败 {path}: {exc}", flush=True)

    def cur_pitch(self, observation):
        return float((observation.get("orientation") or {}).get("pitch", 0.0))

    def pitch_bins_to(self, observation, target_deg):
        """把俯仰调到 target_deg（观测语义：正数=低头）。"""
        cur = self.cur_pitch(observation)
        bins = 12 + int(round((target_deg - cur) / 15.0))
        return max(0, min(24, bins))

    # ---------- 主循环 ----------
    def act(self, observation):
        self.step += 1

        if self.phase == "SPIN":
            # 先把这个波段的俯仰调好，再开始转
            if not self.pitch_ready:
                bins = self.pitch_bins_to(observation, BANDS_DEG[self.band])
                if bins != 12:
                    return [0, 0, 0, bins, 12, 0, 0, 0]
                self.pitch_ready = True
                self.turn = 0
                self.save(observation, f"b{self.band}a")
                return [0, 0, 0, 12, 12 + 1, 0, 0, 0]      # 转 15°

            self.turn += 1
            if self.turn % SPIN_SAVE_EVERY == 0:
                self.save(observation, f"b{self.band}t{self.turn:02d}")
            if self.turn >= SPIN_TURNS:
                self.band += 1
                self.pitch_ready = False
                if self.band >= len(BANDS_DEG):
                    self.phase = "WALK"
                    self.band = 0
                    # 走路前回到平视
                    return [0, 0, 0, self.pitch_bins_to(observation, 0), 12, 0, 0, 0]
                return list(NOOP)
            return [0, 0, 0, 12, 12 + 1, 0, 0, 0]          # 继续转 15°

        # WALK：直着走，每 5 步存一张
        if self.walk >= WALK_STEPS:
            print(f"[P2] 完成：{self.step} 步，存图 {self.saved} 张 → {self.dir}", flush=True)
            return list(NOOP)
        self.walk += 1
        if self.walk % WALK_SAVE_EVERY == 0:
            self.save(observation, f"w{self.walk:03d}")
        return list(FORWARD)
