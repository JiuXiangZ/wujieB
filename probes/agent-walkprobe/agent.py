"""行走模块联调探针：0 次模型调用，动作由状态机写死。

目的：在真机环境里跑一遍「行走模块」的完整状态机，验证它能否自行脱困。
开局第一步先原地转 180°（yaw 位发 0），避开出生点正前方的水域。

状态机（参数全部提为常量，已按 docs/行走模块设计.md §2 赋值）

  START_TURN  转 180°（1 步，实测一步到位）
  WALK        持续前进；连续 STUCK_N 步水平位移 < MOVE_EPS → 判定受阻
  受阻后读 crosshair_hit.block_distance
      d <= ATTACHED_D          -> B 类：贴住高障碍
      d >  ATTACHED_D 或 none  -> A 类：矮障碍（射线从其头顶掠过）
  A -> JUMP      首步起跳，JUMP_STEPS 步后看 y 净增
        净增 >= Y_GAIN -> 脱困，回 WALK
        否则            -> LOOK_UP
  LOOK_UP -> 抬头 90° 看正上方（1 步）
        头顶是树叶 -> DESTROY：俯仰保持朝上，operation=7 破坏 CHOP_STEPS 步 -> 转回 -> 再跳一次
        其他       -> TURN_AWAY 原地转 90°
  B -> 准心是 log/log2 -> DESTROY（砍树，本探针只做原地挥砍）
        否则            -> TURN_AWAY 原地转 90° -> WALK
  BACKOFF 已取消：脱困一律「原地转 90° 后直接前进」，不后退
        · 转身不需要额外空间（碰撞箱原地旋转，占位不变）
        · 后退 3 步再前进会让前 3 步位移掉到 0.016/0.009/0.005（残余动量抵消），
          既白费步数，又会凑满「连续 3 步不动」造成误判
        · 前方仍堵就再转 90°，代价只有真堵住时才付

已知实测常数见 docs/game-reference.md §8 与 docs/行走模块设计.md §4：
  · index0: 0=不动 / 1=前进 / 2=后退（相对当前朝向）
  · yaw 位 0 = 一步 -180°，18 = +90°，6 = -90°
  · pitch 位 18 = +90°（低头），6 = -90°（抬头）

本文件结构（从上到下）
  ① 动作常量区     NOOP / FORWARD / JUMP_FORWARD
  ② 参数区         所有可调数值，禁止把字面量散落进逻辑
  ③ 动作构造区     look() 及其派生动作（掉头 / 抬头 / 低头 / 转 90°）
  ④ Agent 类
       configure / reset   框架接口
       act                 主入口：先算位移，再让状态机连续过几个瞬时状态
       tick                状态机本体：按 phase 分派
       classify            受阻后的 A / B 分类
       to_turn_away        脱困：原地转 90°
"""
NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FORWARD = [1, 0, 0, 12, 12, 0, 0, 0]
JUMP_FORWARD = [1, 0, 1, 12, 12, 0, 0, 0]

# ---- 参数（不写死在逻辑里）----
STUCK_N = 3        # 连续几步不动算受阻
MOVE_EPS = 0.03    # 水平位移阈值（必须 < 起步首步 0.098）
ATTACHED_D = 0.8   # 准心距离判据：< 它 = 贴住高障碍（实测锚点 0.300 / 1.300，取中间）
JUMP_STEPS = 8     # 跳跃观察窗口（起跳后 2~3 步到顶、第 9 步落地）
Y_GAIN = 1.0       # 落地后 y 净增 >= 它 = 成功（不兼容半砖）
CHOP_STEPS = 6     # 挥砍 / 破坏步数
TURN_AWAY_BINS = 6 # 脱困转向：+90°


# ---- ③ 动作构造区 ----
# look()：拼一个只含朝向变化的动作；pitch/yaw 位是相对偏移，12 = 不变
def look(pitch_bins, yaw_bins=0, op=0):
    action = list(NOOP)
    action[3] = 12 + pitch_bins
    action[4] = 12 + yaw_bins
    action[5] = op
    return action


# ---- ③ 动作构造区（派生动作）----
TURN_180 = look(0, -12)     # 掉头：一步 -180°
LOOK_UP = look(-6)          # pitch -90° = 抬头
LOOK_DOWN = look(6)         # pitch +90° = 低头
TURN_AWAY = look(0, TURN_AWAY_BINS)   # 脱困转向：一步 +90°


# ---- ④ Agent 类 ----
class Agent:
    # 框架接口：只保存配置，本探针不需要模型
    def configure(self, config):
        self.config = config

    def reset(self, goal):
        self.phase = "START_TURN"
        self.left = 0
        self.last_pos = None
        self.stuck = 0
        self.jump_y0 = None
        self.jump_tries = 0
        self.events = []

    # ---------- 主入口 ----------
    def act(self, observation):
        pos = observation["position"]
        moved = 999.0
        if self.last_pos is not None:
            moved = ((pos[0] - self.last_pos[0]) ** 2
                     + (pos[2] - self.last_pos[2]) ** 2) ** 0.5
        self.last_pos = list(pos)
        self.obs = observation
        self.moved = moved

        for _ in range(8):                      # 允许一次调用内连续过几个瞬时状态
            action, done = self.tick(observation)
            if done:
                return action
        return list(NOOP)

    def note(self, text):
        self.events.append(text)
        print("[WALK] step=%s %s" % (self.obs.get("step"), text), flush=True)

    # ---------- 状态机 ----------
    def tick(self, obs):
        phase = self.phase

        if phase == "START_TURN":
            self.note("开局转 180° 避开水")
            self.phase = "WALK"
            self.stuck = 0
            return list(TURN_180), True

        # — 正常行走：只做「前进 + 计不动步数」，连续 STUCK_N 步不动才分类 —
        if phase == "WALK":
            if self.moved < MOVE_EPS:
                self.stuck += 1
            else:
                self.stuck = 0
            if self.stuck >= STUCK_N:
                return self.classify(obs)
            return list(FORWARD), True

        # — A 类：起跳后走满 JUMP_STEPS 步，再看 y 是否净增 Y_GAIN —
        if phase == "JUMP":
            if self.left > 0:
                self.left -= 1
                return list(FORWARD), True
            gain = obs["position"][1] - self.jump_y0
            if gain >= Y_GAIN:
                self.note("A 类脱困成功 y=%+.2f" % gain)
                self.phase = "WALK"
                self.stuck = 0
                self.jump_tries = 0
                return self.tick(obs)
            self.note("A 类跳失败 y=%+.2f -> 抬头查头顶" % gain)
            self.phase = "LOOK_UP"
            self.left = 1
            return self.tick(obs)

        if phase == "LOOK_UP":
            if self.left > 0:
                self.left -= 1
                return list(LOOK_UP), True
            hit = obs.get("crosshair_hit") or {}
            name = hit.get("block_name")
            self.note("头顶命中=%s d=%s" % (name, hit.get("block_distance")))
            if name in ("oak_leaves", "leaves", "leaves2", "birch_leaves", "spruce_leaves"):
                self.note("头顶是树叶 -> 破坏")
                self.phase = "DESTROY"
                self.left = CHOP_STEPS
                return self.tick(obs)
            self.note("头顶非树叶 -> 后退 + 转向")
            return self.to_turn_away(obs)

        if phase == "DESTROY":
            if self.left > 0:
                self.left -= 1
                action = list(LOOK_UP)
                action[5] = 7          # destroy
                return action, True
            self.note("破坏结束 -> 转回视角")
            self.phase = "RETRY_JUMP"
            return list(LOOK_DOWN), True

        if phase == "RETRY_JUMP":
            self.jump_tries += 1
            if self.jump_tries > 2:
                self.note("跳已试 %d 次仍失败 -> 放弃" % self.jump_tries)
                self.jump_tries = 0
                return self.to_turn_away(obs)
            self.note("再跳一次（第 %d 次）" % self.jump_tries)
            self.phase = "JUMP"
            self.left = JUMP_STEPS - 1
            self.jump_y0 = obs["position"][1]
            return list(JUMP_FORWARD), True

        if phase == "TURN_AWAY":
            self.phase = "WALK"
            self.stuck = 0
            self.last_pos = None
            return list(FORWARD), True

        return list(NOOP), True

    # 受阻分类：只用准心距离，分 A（射线掠过矮障碍）/ B（贴住高障碍）
    def classify(self, obs):
        hit = obs.get("crosshair_hit") or {}
        distance = hit.get("block_distance")
        name = hit.get("block_name")
        self.note("受阻 %d 步 | 准心=%s d=%s" % (self.stuck, name, distance))
        self.stuck = 0
        if distance is not None and distance < ATTACHED_D:
            self.note("-> B 类（贴住高障碍）")
            if name in ("log", "log2"):
                self.note("-> 目标方块是木头，进入砍树")
                self.phase = "DESTROY"
                self.left = CHOP_STEPS
                return self.tick(obs)
            return self.to_turn_away(obs)
        self.note("-> A 类（矮障碍），试跳")
        self.phase = "JUMP"
        self.left = JUMP_STEPS - 1
        self.jump_y0 = obs["position"][1]
        return list(JUMP_FORWARD), True

    # 脱困统一出口：原地转 90°，不后退（后退会制造「起步 3 步位移≈0」的误判）
    def to_turn_away(self, obs):
        self.note("原地转 90°（不后退）")
        self.phase = "TURN_AWAY"
        return list(TURN_AWAY), True
