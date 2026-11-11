"""导航 v2：视觉给方向，坐标负责走近；高处用「挖台阶」，不是爬山技能。

阶段
  S0 发现：问模型 {树在吗, 水平偏移 x, 树干在上/平/下, 远中近}
           → 按 x 换算成 15° 档位转身；画面里没树就右转 30° 边找边看
  SWEEP   ：模型预算用尽（或连续看不到树）→ 本地三档扫描：仰 30° / 水平 / 俯 20°
  S1 靠近：每 30 步重问一次方向（最多 2 次），随时修正航向；准心命中木头立刻锁定
           走路时按「上/平/下」保持俯仰，前进和抬头可以同一步完成
  STAIR   ：贴住 2 格高的墙 + 画面里有树 + 树在高处 → 连按攻击削掉上格，
           墙变 1 格后起跳上去（一组台阶最多 4 次，避免把步数耗在垂直井里）
  JUMP    ：一格台阶 → 前进+起跳；y 净增 ≥1 算上去，否则右转 30°
  NAV     ：撞到树叶 → 用树叶坐标当信标走到树冠前
  LOOK    ：15° 步长环视，俯 15° + 仰 15° 共两档（每档 12 步 = 180°）
            树叶挡脸时先 CLEAR 打掉再看；失败后信标冷却 60 步，让 S0 有机会问模型
  S2 对准：用绝对坐标算方位角/俯仰角
  S3 挖   ：连按 下标5=3 直到方块消失；被树叶挡住 → CLEAR
  PICK    ：走到掉落点等拾取
  RET     ：离出生点超过 30 米 → 回撤

关键约束
  · 只有 S0 / S1 的重问会调用模型，上限 8 次；其余阶段 0 调用
  · 所有转向、对准、受阻判定都基于绝对 position / yaw / pitch
  · 树干 = wood（1.11.2）/ log / log2；草花蘑菇可直接穿过，不算障碍
"""
import json
import math

from model_api import ModelClient

WOODS = {"wood", "log", "log2"}
LEAVES = {"leaves", "leaves2"}
REACH = 3.5          # 挖的距离：样本局 4.05m 能挖断；站远一点免得钻进树冠
LEASH = 30.0         # 离出生点超过这个距离就先回撤

# ---- 视觉方向 ----
FOV_HALF = 35.0      # 水平半视角（度）：画面最左/最右约等于 ±35°
REASK_STEPS = 30     # S1 走路时每 30 步重问一次方向（约 6.5 米）
REASK_MAX = 4        # 最多复核 4 次：方向错了要及时纠，预算 8 次够用
S1_WALK_MAX = 120    # S1 单次连续走路上限（约 26 米）
S1_TOTAL_MAX = 200   # S1 累计上限，超过才回 S0
# 搜索波段：仰 30° / 水平 / 俯 20°；正数=低头，负数=抬头
SEARCH_BANDS = (-30, 0, 20)
VERT_PITCH = {"up": -30, "level": 0, "down": 20}
# LOOK 环视：仰 30° + 平视，每档转满 24 步 = 360°（之前 12 步只扫了半圈）
LOOK_BANDS = (-30, 0)
# 近距离抬头补扫：树就在 2~3 米外、树冠离地 3 格时，仰 30° 会从树冠底下穿过去
CLOSEUP_BANDS = (-60, -45)
CLOSEUP_TURNS = 12
LOOK_TURNS = 24
BEACON_COOLDOWN = 60 # LOOK/扫描无果后，这么久内不再被树叶信标带走
NAV_STOP = 2.5       # 走到离树叶信标这么近，先打树叶再看树干
LEAF_NEAR = 3.0      # 准心打到这么近的树叶 → 优先清掉
LOCK_DIST = 6.0      # 准心命中 6 米内的树干才锁定，避免远处乱锁
# ---- 由模型回答估算目标点，之后按坐标走近（不再盯着同一个方向死走）----
SIZE_DIST = {"near": 5.0, "mid": 12.0, "far": 20.0}   # 由「大小」粗估距离（米）
EST_STOP = 2.5       # 走到估算点这个距离就算到，停下来环视
WP_REPLACE_DEG = 25  # 新回答和旧目标点偏差超过这个角度才换点，避免点跟着人跑
WP_BUDGET = 1.5      # 朝估算点最多走「估计距离 × 1.5」，走完就停下环视
WALK_PITCH_MAX = 15  # 走路最多低头 15°，不许抬头（抬头准心打天空，什么都探测不到）
NOSEE_STEPS = 90     # 连续这么多步准心什么都没打到 → 就地扫一圈再走
NO_HIT = {"none_in_range", "none", "air"}   # 环境在「射线没打到任何方块」时给的占位名
# ---- 三角定位：两次以上不同位置的视线求交，估算树的地面坐标 ----
TRI_MIN_BASE = 6.0   # 两次观察的基线至少 6 米，否则求交不稳定
TRI_MIN_DEG = 15.0   # 两条射线夹角至少 15°，直线接近时几乎平行 → 无解
TRI_MAX_DIST = 45.0  # 交点超过这个距离认为是噪声放大，丢弃
TRI_MAX_RESID = 0.25 # 交点离每条射线的偏差 ≤ 距离的 25%，否则说明射线互相矛盾
# ---- 专注：破坏/清障/挖台阶期间屏蔽一切其他触发，直到动作完成 ----
FOCUS_PHASES = ("S3", "CLEAR", "STAIR")
FOCUS_LOCK = 60      # 进入专注时给的上限步数，防止死循环
# ---- 丢失重捕：贴太近看不到时，退几步再看 ----
BACK_STEPS = 6       # 后退 6 步 ≈ 1.3 米
BACK_MAX = 2         # 一局最多重捕 2 轮
# ---- 距离估短：全程没命中过任何方块时，沿原方位再推 10 米（模型把远处的树说成「近」）----
EXTEND_M = 10.0
EXTEND_MAX = 2

# ---- 一格障碍跳跃（常数取自 probes/agent-walkprobe 的实测值）----
ATTACHED_D = 0.8     # 准心距离 < 它 = 贴住两格以上的高障碍
JUMP_STEPS = 8       # 起跳后观察 8 步：第 2~3 步到顶，第 8 步落地
Y_GAIN = 1.0         # y 净增 ≥1 格才算真的上了一格
JUMP_FORWARD = [1, 0, 1, 12, 12, 0, 0, 0]    # 前进 + 起跳（下标2=1）
WALK_PHASES = ("S1", "NAV", "RET", "S2")       # 这些阶段做受阻判定（S2 也要，树可能在高台上）
PUSH_STEPS = 8       # 准心没有实体障碍时，先沿原路线再走几步才判定

# ---- 挖台阶（STAIR）：把 2 格墙削成 1 格，不是爬山技能 ----
STAIR_MAX = 4        # 一局最多挖几组
STAIR_BREAK = 40     # 单个方块最多打 40 步（泥土徒手约 15 步，留足余量）

# 可直接穿过的方块：射线打到它们时不算「贴脸障碍」。
# 注意名字差别：grass=草丛（可穿过），grass_block=草方块（实体地面，不能剔除）。
PASSABLE = {"tallgrass", "grass", "double_plant", "yellow_flower", "red_flower",
            "brown_mushroom", "red_mushroom", "sapling", "deadbush", "vine",
            "snow_layer"}

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FORWARD = [1, 0, 0, 12, 12, 0, 0, 0]

DISCOVER_PROMPT = """你在 Minecraft 里找树（树干=棕色或白色的木头方块，树冠=绿色叶子）。
看这张第一人称截图，只输出一个 JSON，不要解释：
{"tree": true, "x": -1.0, "vertical": "up", "size": "near"}
规则：
- tree：画面里有没有树（只看树冠轮廓也算有）。
- x：树干中心相对画面中心的水平位置，最左 -1，正中 0，最右 +1。
- vertical：树干在画面中线以上填 up，中线附近 level，中线以下 down。
- size：near（树干占画面高度 1/3 以上）/ mid（树干完整）/ far（只有小轮廓）。
只输出 JSON，例如 {"tree": true, "x": -0.4, "vertical": "up", "size": "mid"}"""


class Agent:
    # ---------- 框架接口 ----------
    def configure(self, config):
        settings = config["agent"]
        self.client = ModelClient(config=config,
                                  max_output_tokens=settings.get("max_output_tokens", 64))
        self.max_asks = settings.get("max_asks", 3)    # S0 最多问几次
        self.max_calls = settings.get("max_calls", 8)  # 全局硬上限

    def reset(self, goal):
        self.goal = goal
        self.phase = "S0"
        self.step = 0
        self.calls = 0
        self.asks = 0
        self.reasks = 0             # S1 途中重问次数
        self.target = None          # (x, y, z) 锁定的树干方块
        self.waypoint = None        # (x, z) 树叶信标
        self.walk = 0               # 当前阶段已前进步数（软上限）
        self.s1_total = 0           # S1 累计步数（硬上限，防止原地绕圈）
        self.reask = 0              # 距上次问方向走了几步
        self.stuck = 0              # 连续「6 步几乎没动」的次数
        self.attack = 0             # S3 已攻击步数
        self.look_band = 0          # LOOK 当前波段
        self.look_turn = -1         # LOOK 当前波段剩余步数（-1 = 需要调俯仰）
        self.jump_step = 0          # JUMP 已起跳步数
        self.jump_y0 = 0.0          # 起跳时的 y
        self.prev_phase = "S1"      # 跳跃/挖台阶结束后回到的阶段
        self.escapes = 0            # 连续脱困次数
        self.push = 0               # 判定不出实体障碍时，硬走的步数
        self.clear_step = 0         # CLEAR 连击步数
        self.clears = 0             # CLEAR 已清掉几片树叶
        self.pick_wait = 0          # PICK 等待步数
        self.sweep = 0              # SWEEP 当前波段已转步数
        self.sweep_band = 0         # SWEEP 当前波段
        self.band_idx = 1           # 走路时的俯仰波段序号（默认水平）
        self.pitch_target = 0       # 走路时保持的俯仰角（度，正=低头）
        self.tree_seen = False      # 最近一次问模型：画面里有树
        self.vert_hint = "level"    # 最近一次问模型：树在上/平/下
        self.digs = 0               # STAIR 已挖了几组台阶
        self.stair_attack = 0       # STAIR 当前这组挖了几步
        self.beacon_cool = 0        # 树叶信标冷却（>0 时不触发 NAV）
        self.miss = 0               # 复核连续「没树」的次数
        self.tree_wp = None         # 由模型回答换算出的目标点 (x, z)，走到就环视
        self.wp_left = 0.0          # 朝这个点还允许走多少米（估计距离 × 1.5）
        self.nohit = 0              # 连续多少步准心什么都没打到
        self.samples = []           # [(px, pz, 视线方位角)] 供三角定位
        self.reask_gap = REASK_STEPS  # 自适应复核周期：30 → 20 → 15
        self.last_beam = None       # 上次回答的绝对视线方位（比 x 更稳，转身不影响）
        self.reached_wp = False     # 刚走到临时点（用于「贴太近丢失」判断）
        self.back = 0               # BACK 剩余后退步数
        self.backoffs = 0           # 已重捕几次
        self.closeup = False        # LOOK 是否已进入「贴脸仰视 60°/45°」补扫
        self.extends = 0            # 已沿原方位延长几次
        self.ever_hit = False       # 本局是否命中过木头/树叶（用来区分「贴太近」和「距离估短」）
        self.focus = 0              # >0 = 专注模式剩余步数，期间不响应任何其他触发
        self.reaim = 0              # S3 准心滑开后重新对准的步数
        self.pos_hist = []          # [(x,z), ...] 最近若干步
        self.spawn = None
        self.done = False

    # ---------- 主循环：环境每步调用一次 ----------
    def act(self, observation):
        self.step += 1
        pos = observation["position"]
        self.pos_hist.append((pos[0], pos[2]))
        if len(self.pos_hist) > 8:
            self.pos_hist.pop(0)
        if self.spawn is None:
            self.spawn = (pos[0], pos[2])

        if self.done:
            return list(NOOP)
        if self.has_log(observation):
            self.done = True
            print(f"[NAV] step={self.step} DONE 背包已有原木", flush=True)
            return list(NOOP)

        hit = observation.get("crosshair_hit") or {}
        if hit.get("block_name") in WOODS or hit.get("block_name") in LEAVES:
            self.ever_hit = True
        active = self.phase in ("S0", "S1", "NAV", "LOOK", "SWEEP")
        if self.beacon_cool > 0:
            self.beacon_cool -= 1

        # ---- 专注模式：破坏 / 清障 / 挖台阶期间屏蔽所有其他触发，先把手上的事做完 ----
        # 以后加合成（CRAFT）只要把阶段名加进 FOCUS_PHASES 即可
        if self.phase in FOCUS_PHASES and self.focus > 0:
            self.focus -= 1
            return {"S3": self.s3, "CLEAR": self.clear, "STAIR": self.stair}[self.phase](observation)
        if self.phase not in FOCUS_PHASES:
            self.focus = 0
        if self.phase != "LOOK":
            self.closeup = False          # 每次重新进入 LOOK 都从常规两档开始

        # 「瞎走」计时：准心连续长时间什么都没打到，说明方向或地形不对
        name_now = hit.get("block_name")
        if name_now is None or name_now in PASSABLE or name_now in NO_HIT:
            self.nohit += 1
        else:
            self.nohit = 0

        # 命中树干：锁坐标（挖的过程中不重锁，避免目标乱跳）
        if active and self.is_wood(observation):
            self.lock(observation)
        # 命中树叶：当信标，走到树冠跟前再环视找树干（冷却期内不触发）
        elif self.phase in ("S0", "S1") and self.beacon_cool == 0 \
                and hit.get("block_name") in LEAVES \
                and hit.get("block_distance", 99) <= 10:
            self.waypoint = (hit["traced_block_x"], hit["traced_block_z"])
            self.reached_wp = False
            self.phase, self.look_band, self.look_turn = "NAV", 0, -1
            print(f"[NAV] step={self.step} 树叶信标 {self.waypoint}", flush=True)

        # 树叶挡脸：不管在 NAV 还是 LOOK，先打掉再看（v1.1 的 CLEAR 前置）
        if self.phase in ("NAV", "LOOK") and hit.get("block_name") in LEAVES \
                and hit.get("block_distance", 99) <= LEAF_NEAR:
            self.phase, self.clear_step = "CLEAR", 0
            self.focus = FOCUS_LOCK
            print(f"[NAV] step={self.step} 树叶挡脸→先清树叶", flush=True)
            return self.clear(observation)

        # 别跑丢：离出生点太远先回家
        if self.phase in ("S0", "S1", "NAV", "LOOK", "SWEEP", "S2") and \
                math.hypot(pos[0] - self.spawn[0], pos[2] - self.spawn[1]) > LEASH:
            self.phase = "RET"
            print(f"[NAV] step={self.step} 超距离 → 回撤", flush=True)

        # 受阻处理：一格台阶就跳，两格墙看情况挖台阶或转身
        if self.phase in WALK_PHASES and not self.is_wood(observation) and self.blocked():
            self.stuck = 0
            return self.start_escape(observation)

        # 走路阶段瞎走太久：别硬走 26 米，就地扫一圈（3 档 × 12 步）
        if self.phase == "S1" and self.nohit >= NOSEE_STEPS:
            self.nohit, self.tree_wp = 0, None
            self.phase, self.sweep, self.sweep_band = "SWEEP", 0, 0
            print(f"[NAV] step={self.step} 连续 {NOSEE_STEPS} 步准心无命中 → 就地扫描", flush=True)
            return self.sweep_scan(observation)

        handler = {"S0": self.s0, "S1": self.s1, "NAV": self.nav, "LOOK": self.look,
                   "S2": self.s2, "S3": self.s3, "PICK": self.pick, "RET": self.ret,
                   "CLEAR": self.clear, "JUMP": self.jump, "SWEEP": self.sweep_scan,
                   "STAIR": self.stair, "BACK": self.back_off}[self.phase]
        return handler(observation)

    # ---------- S0 发现 ----------
    def s0(self, observation):
        if self.calls >= self.max_calls or self.asks >= self.max_asks:
            # 预算用尽：本地三档扫描（仰/平/俯），而不是盲目往前走
            self.phase, self.sweep, self.sweep_band = "SWEEP", 0, 0
            return self.sweep_scan(observation)

        self.asks += 1
        yaw_at = observation["orientation"]["yaw"]     # 拍图时的朝向，之后转身也不用改
        info = self.ask_side(observation)
        self.tree_seen, self.vert_hint = info["tree"], info["vertical"]
        print(f"[NAV] step={self.step} S0 call#{self.calls} tree={info['tree']} "
              f"x={info['x']:+.2f} v={info['vertical']} size={info['size']}", flush=True)

        self.phase, self.walk, self.s1_total = "S1", 0, 0
        self.reask, self.reasks = 0, 0

        if not info["tree"]:
            # 画面里没树：右转 30° 换方向，同时把俯仰换到下一个波段
            self.band_idx = (self.band_idx + 1) % len(SEARCH_BANDS)
            self.pitch_target = SEARCH_BANDS[self.band_idx]
            self.tree_wp = None
            return self.turn(2)

        # 看到树：先试三角定位，不行再用「偏移 + 远近」粗估；之后照着坐标走
        self.last_beam = self.bearing_of(observation, info, yaw_at)
        self.locate_tree(observation, info, yaw_at)
        self.pitch_target = 0                     # 走路平视，不再持续仰头
        print(f"[NAV] step={self.step} 估算目标点 ({self.tree_wp[0]:.1f}, {self.tree_wp[1]:.1f})", flush=True)
        bins = self.yaw_bins_to(observation, self.tree_wp)
        return self.turn(bins) if bins else self.walk_action(observation)

    def bearing_delta(self, observation, point):
        """当前朝向与「指向该点」的夹角（度，-180~180）。正=要右转。"""
        px, _, pz = observation["position"]
        dx, dz = point[0] - px, point[1] - pz
        if abs(dx) < 1e-6 and abs(dz) < 1e-6:
            return 0.0
        want = math.degrees(math.atan2(-dx, dz)) % 360
        return (want - observation["orientation"]["yaw"] + 540) % 360 - 180

    def estimate_tree(self, observation, info, yaw_at=None):
        """把「画面偏移 x + 远近」换算成一个绝对点。

        关键：x 是相对**拍这张图时的朝向**说的，所以方位必须用 yaw_at（应答时的朝向），
        不能拿「现在的朝向」重算——否则每转一次身，目标点就跟着转一次。
        转 180° 等价于 x 取反：yaw+180 + x×35 = yaw - x×35，两种写法结果相同，
        这里统一用「绝对方位」，转身不需要额外修正。
        """
        px, _, pz = observation["position"]
        yaw = observation["orientation"]["yaw"] if yaw_at is None else yaw_at
        bearing = math.radians(yaw + info["x"] * FOV_HALF)
        dist = SIZE_DIST.get(info["size"], 12.0)
        point = (px - dist * math.sin(bearing), pz + dist * math.cos(bearing))
        if self.tree_wp is None or abs(self.bearing_delta(observation, self.tree_wp)) > WP_REPLACE_DEG:
            self.tree_wp, self.wp_left = point, max(6.0, dist * WP_BUDGET)
        return self.tree_wp

    def bearing_of(self, observation, info, yaw_at=None):
        """这次回答对应的绝对视线方位（度）。存进样本表的就是它，转身不影响。"""
        yaw = observation["orientation"]["yaw"] if yaw_at is None else yaw_at
        return (yaw + info["x"] * FOV_HALF) % 360

    def triangulate(self, observation, info, yaw_at=None):
        """三角定位：把每次「看到树」时的位置 + 绝对视线方位存下来，多条射线求交。
        直线接近时两条射线几乎平行 → 方差爆炸，所以必须有横向基线：
        基线 <6 米或夹角 <15° 直接放弃，返回 None（交给 estimate_tree 的粗估）。"""
        px, _, pz = observation["position"]
        self.samples.append((px, pz, self.bearing_of(observation, info, yaw_at)))
        if len(self.samples) > 6:
            self.samples.pop(0)

        rays = []
        for qx, qz, bdeg in self.samples:
            r = math.radians(bdeg)
            rays.append((qx, qz, -math.sin(r), math.cos(r)))
        if len(rays) < 2:
            return None
        # 必须存在「基线够长、夹角够大」的一对射线，否则交点被推到无穷远
        best = 0.0
        for i in range(len(rays)):
            for j in range(i + 1, len(rays)):
                base = math.hypot(rays[i][0] - rays[j][0], rays[i][1] - rays[j][1])
                cos = rays[i][2] * rays[j][2] + rays[i][3] * rays[j][3]
                ang = math.degrees(math.acos(max(-1.0, min(1.0, cos))))
                if base < 15.0 and ang > 90.0:
                    # 树不会瞬移：没走多远，方位不可能突变 90° 以上（模型把左右说反）
                    return None
                if base >= TRI_MIN_BASE:
                    best = max(best, ang)
        if best < TRI_MIN_DEG:
            return None

        # 最小二乘：每条射线贡献 (I - d·dᵀ)x = (I - d·dᵀ)p
        a11 = a12 = a22 = b1 = b2 = 0.0
        for qx, qz, dx, dz in rays:
            m11, m12, m22 = 1 - dx * dx, -dx * dz, 1 - dz * dz
            a11 += m11
            a12 += m12
            a22 += m22
            b1 += m11 * qx + m12 * qz
            b2 += m12 * qx + m22 * qz
        det = a11 * a22 - a12 * a12
        if abs(det) < 1e-4:
            return None
        tx = (a22 * b1 - a12 * b2) / det
        tz = (a11 * b2 - a12 * b1) / det
        if math.hypot(tx - px, tz - pz) > TRI_MAX_DIST:
            return None
        # 交点必须在每条射线的正前方：模型把「左/右」说反时，解出来的点会跳到背后
        for qx, qz, dx, dz in rays:
            if (tx - qx) * dx + (tz - qz) * dz <= 0:
                return None
            if math.hypot(tx - qx, tz - qz) < 2.0:
                return None
        # 残差：每条射线到交点的垂距必须足够小，否则说明模型给的方位自相矛盾
        # （seed 43 的 5 次回答方向散布 100 多米，就是被这条挡掉的）
        px0, pz0 = px, pz
        d_now = math.hypot(tx - px0, tz - pz0)
        for qx, qz, dx, dz in rays:
            perp = abs((tx - qx) * dz - (tz - qz) * dx)
            if perp > max(2.0, TRI_MAX_RESID * d_now):
                return None
        return (tx, tz)

    def locate_tree(self, observation, info, yaw_at=None):
        """优先用三角定位；不可用时退回「方向 + 猜测距离」的粗估。"""
        tri = self.triangulate(observation, info, yaw_at)
        if tri is not None:
            px, _, pz = observation["position"]
            self.tree_wp, self.wp_left = tri, max(6.0, math.hypot(tri[0] - px, tri[1] - pz) * 1.2)
            print(f"[NAV] step={self.step} 三角定位 ({tri[0]:.1f}, {tri[1]:.1f}) "
                  f"距 {math.hypot(tri[0]-px, tri[1]-pz):.1f}m（{len(self.samples)} 次观测）", flush=True)
            return self.tree_wp
        return self.estimate_tree(observation, info, yaw_at)

    def back_off(self, observation):
        """贴太近导致看不见：后退几步，回到能看到树的位置再问一次方向。"""
        self.back -= 1
        if self.back <= 0:
            self.beacon_cool = BEACON_COOLDOWN
            self.tree_wp = None
            self.phase, self.walk = "S0", 0
            print(f"[NAV] step={self.step} 后退完成 → 重新确认方向（重捕 {self.backoffs}/{BACK_MAX}）",
                  flush=True)
            return list(NOOP)
        return [2, 0, 0, 12, 12, 0, 0, 0]        # 后退一步（下标0=2）

    def extend_wp(self, observation, meters):
        """距离被低估时：沿**上次回答的绝对方位**把目标点往前推一段，继续走。
        与后退重捕的区别：这里全程没命中过任何方块，说明树根本不在眼前，不是贴太近。"""
        px, _, pz = observation["position"]
        beam = math.radians(self.last_beam if self.last_beam is not None
                            else observation["orientation"]["yaw"])
        self.tree_wp = (px - meters * math.sin(beam), pz + meters * math.cos(beam))
        self.wp_left = meters * WP_BUDGET
        self.reached_wp = False
        print(f"[NAV] step={self.step} 全程零命中 → 沿方位 {self.last_beam if self.last_beam is not None else '?'}° "
              f"再推 {meters:.0f} 米（{self.extends}/{EXTEND_MAX}）", flush=True)

    def sweep_scan(self, observation):
        """本地三档扫描：仰 30° → 水平 → 俯 20°，每档转 360°。
        12 米内的树干会在转动过程中被准心扫到并自动锁定。"""
        if self.phase != "SWEEP":
            self.phase, self.sweep = "SWEEP", 0
        if self.sweep >= LOOK_TURNS:              # 本波段转完 → 下一档
            self.sweep = 0
            self.sweep_band += 1
        if self.sweep_band >= len(SEARCH_BANDS):
            self.sweep_band = 0
            self.phase, self.walk, self.s1_total = "S1", 0, 0
            self.pitch_target = 0
            self.beacon_cool = BEACON_COOLDOWN
            print(f"[NAV] step={self.step} 三档扫描无果 → 继续走近（信标冷却）", flush=True)
            return self.walk_action(observation)

        self.pitch_target = SEARCH_BANDS[self.sweep_band]
        bins = self.pitch_action(observation, self.pitch_target)
        if bins != 12:                            # 先把俯仰调到这一档
            return [0, 0, 0, bins, 12, 0, 0, 0]
        self.sweep += 1
        return self.turn(1)

    def ask_side(self, observation):
        """问模型方向。返回 {tree, x, vertical, size}。
        兼容旧的 side 字段；模型输出坏了就退回「没树」。"""
        image = observation.get("image_jpeg_base64") or ""
        state = {
            "crosshair": (observation.get("crosshair_hit") or {}).get("block_name"),
            "yaw": observation["orientation"]["yaw"],
            "pitch": observation["orientation"]["pitch"],
        }
        for _ in range(2):                        # 空响应重试 1 次
            self.calls += 1
            text = self.client.chat(
                DISCOVER_PROMPT + "\n当前状态：" + json.dumps(state, ensure_ascii=False),
                images=[image] if image else ())
            try:
                raw = text.strip()
                if raw.startswith("```"):         # 模型爱套 markdown 代码块
                    raw = raw.split("```")[1]
                    raw = raw[4:] if raw.lower().startswith("json") else raw
                data = json.loads(raw)

                if "tree" not in data:            # 旧格式回退
                    side = str(data.get("side", "none")).lower()
                    info = {"tree": side != "none",
                            "x": {"left": -0.85, "center": 0.0, "right": 0.85}.get(side, 0.0)}
                else:
                    info = {"tree": bool(data.get("tree")),
                            "x": float(data.get("x", 0.0) or 0.0)}
                vertical = str(data.get("vertical", "level")).lower()
                size = str(data.get("size", "far")).lower()
                info["vertical"] = vertical if vertical in VERT_PITCH else "level"
                info["size"] = size if size in ("near", "mid", "far") else "far"
                info["x"] = max(-1.0, min(1.0, info["x"]))
                return info
            except (ValueError, TypeError, AttributeError):
                print(f"[NAV] step={self.step} S0 坏输出 {text[:40]!r}", flush=True)
        return {"tree": False, "x": 0.0, "vertical": "level", "size": "far"}

    # ---------- S1 靠近（每 12 步重问一次方向）----------
    def s1(self, observation):
        if self.is_wood(observation):
            self.lock(observation)
            return self.s2(observation)

        self.s1_total += 1
        if self.s1_total >= S1_TOTAL_MAX:         # 硬上限：走太久说明方向一直不对
            self.s1_total, self.walk, self.phase = 0, 0, "S0"
            print(f"[NAV] step={self.step} S1 累计 {S1_TOTAL_MAX} 步未命中 → 回 S0", flush=True)
            return list(NOOP)

        # 途中复核：走路不耽误，周期自适应 30 → 20 → 15 步（最多 REASK_MAX 次）
        self.reask += 1
        if self.reask >= self.reask_gap and self.calls < self.max_calls and self.reasks < REASK_MAX:
            self.reask, self.reasks = 0, self.reasks + 1
            yaw_at = observation["orientation"]["yaw"]     # 拍图时的朝向
            info = self.ask_side(observation)
            self.tree_seen, self.vert_hint = info["tree"], info["vertical"]
            print(f"[NAV] step={self.step} S1 复核 call#{self.calls} tree={info['tree']} "
                  f"x={info['x']:+.2f} v={info['vertical']}", flush=True)
            if info["tree"]:
                self.walk = 0                     # 目标还在：重置软上限
                self.miss = 0
                # 用**绝对方位**判断两次回答是否一致：转身不影响比较
                beam = self.bearing_of(observation, info, yaw_at)
                same = self.last_beam is not None and \
                    abs((beam - self.last_beam + 540) % 360 - 180) <= 12
                self.reask_gap = max(15, self.reask_gap - 10) if same else REASK_STEPS
                self.last_beam = beam
                self.locate_tree(observation, info, yaw_at)   # 三角定位优先，其次粗估
                self.pitch_target = 0
                print(f"[NAV] step={self.step} 更新目标点 ({self.tree_wp[0]:.1f}, {self.tree_wp[1]:.1f}) "
                      f"方位 {beam:.0f}° 下次复核 {self.reask_gap} 步", flush=True)
            else:
                # 复核连续说没树：不能只换俯仰波段一直走，右转 30° 换方向
                self.miss += 1
                if self.miss >= 2:
                    self.miss = 0
                    self.tree_wp = None
                    print(f"[NAV] step={self.step} 连续 2 次复核没树 → 右转 30° 换方向", flush=True)
                    return self.turn(2)
                self.band_idx = (self.band_idx + 1) % len(SEARCH_BANDS)
                self.pitch_target = SEARCH_BANDS[self.band_idx]

        self.walk += 1
        if self.walk >= S1_WALK_MAX:
            self.walk, self.phase = 0, "S0"
            self.tree_wp = None
            print(f"[NAV] step={self.step} S1 {S1_WALK_MAX} 步未命中 → 回 S0", flush=True)
            return list(NOOP)

        # 有估算点：朝它走（大角度先转，小角度边走边修）
        if self.tree_wp is not None:
            px, _, pz = observation["position"]
            d = math.hypot(self.tree_wp[0] - px, self.tree_wp[1] - pz)
            if d <= EST_STOP or self.wp_left <= 0.0:
                self.tree_wp = None
                self.reached_wp = True
                self.phase, self.look_band, self.look_turn = "LOOK", 0, -1
                self.closeup = False
                print(f"[NAV] step={self.step} 到达临时目标点(剩余 {d:.1f}m) → 环视确认", flush=True)
                return list(NOOP)
            bins = self.yaw_bins_to_wp(observation, self.tree_wp)
            if abs(bins) >= 2:
                return self.turn(bins)
            self.wp_left -= 0.216                 # 前进一步大约 0.216 米
            act = self.walk_action(observation)
            act[4] = 12 + max(-1, min(1, bins))
            return act

        return self.walk_action(observation)

    # ---------- NAV 走到树叶信标 ----------
    def nav(self, observation):
        tx, tz = self.waypoint
        px, _, pz = observation["position"]
        if math.hypot(tx + 0.5 - px, tz + 0.5 - pz) <= NAV_STOP:
            self.reached_wp = True
            self.phase, self.look_band, self.look_turn = "LOOK", 0, -1
            print(f"[NAV] step={self.step} 到树冠 {NAV_STOP} 米 → 环视找树干", flush=True)
            return list(NOOP)
        bins = self.yaw_bins_to(observation, self.waypoint)
        if bins:
            return self.turn(bins)
        return list(FORWARD)

    # ---------- LOOK 环视：俯 15°/30° + 仰 15°/30° ----------
    def look(self, observation):
        bands = CLOSEUP_BANDS if self.closeup else LOOK_BANDS
        turns = CLOSEUP_TURNS if self.closeup else LOOK_TURNS
        if self.look_turn < 0:                    # 正在把俯仰调到当前波段
            bins = self.pitch_action(observation, bands[self.look_band])
            if bins != 12:
                return [0, 0, 0, bins, 12, 0, 0, 0]
            self.look_turn = turns

        if self.look_turn == 0:                   # 本波段扫完 → 下一档
            self.look_band += 1
            if self.look_band >= len(bands):
                # 零命中 + 还没抬头补扫过 → 先在原地仰 60°/45° 再看一眼（树可能就在头顶的台阶上）
                if not self.closeup and not self.ever_hit:
                    self.closeup, self.look_band, self.look_turn = True, 0, -1
                    print(f"[NAV] step={self.step} 近距离零命中 → 贴脸仰视 60°/45° 补扫", flush=True)
                    return list(NOOP)
                self.look_band, self.look_turn, self.closeup = 0, -1, False
                # 刚走到目标点就看不见，分两种情况：
                #   ① 之前命中过树叶/木头 → 是真的贴太近，后退重捕
                #   ② 全程零命中 → 模型把远处的树说成「近」，沿原方位再推 10 米
                if self.reached_wp and self.ever_hit and self.backoffs < BACK_MAX \
                        and self.calls < self.max_calls:
                    self.reached_wp = False
                    self.backoffs += 1
                    self.back, self.phase = BACK_STEPS, "BACK"
                    print(f"[NAV] step={self.step} 贴太近丢失 → 后退 {BACK_STEPS} 步重捕"
                          f"（{self.backoffs}/{BACK_MAX}）", flush=True)
                    return list(NOOP)
                if self.reached_wp and not self.ever_hit and self.extends < EXTEND_MAX:
                    self.extends += 1
                    self.extend_wp(observation, EXTEND_M)
                    self.phase, self.walk = "S1", 0
                    return list(NOOP)
                self.phase, self.walk = "S0", 0
                self.beacon_cool = BEACON_COOLDOWN   # 别马上又被同一棵树拉回 NAV
                print(f"[NAV] step={self.step} LOOK 两档无果 → 回 S0（信标冷却 {BEACON_COOLDOWN} 步）", flush=True)
                return list(NOOP)
            self.look_turn = -1
            return list(NOOP)

        self.look_turn -= 1
        return self.turn(1)

    # ---------- S2 对准 ----------
    def s2(self, observation):
        hit = observation.get("crosshair_hit") or {}

        # 准心压到树干：以它为准（任意 log 都能完成任务）
        if self.is_wood(observation):
            self.target = (hit["traced_block_x"], hit["traced_block_y"], hit["traced_block_z"])
            if hit["block_distance"] <= REACH:
                self.phase, self.attack, self.clear_step = "S3", 0, 0
                self.focus = FOCUS_LOCK           # 专注：挖断之前不理会其他触发
                print(f"[NAV] step={self.step} S2 → S3 dist={hit['block_distance']:.2f}", flush=True)
                return self.s3(observation)
            bins = self.yaw_bins(observation)
            return self.aim(bins, self.pitch_bins(observation)) if bins else list(FORWARD)

        # 准心不在树干上：按锁定坐标转过去
        dbins = self.yaw_bins(observation)
        pbins = self.pitch_bins(observation)
        if dbins != 0 or pbins != 12:
            return self.aim(dbins, pbins)

        px, _, pz = observation["position"]
        if math.hypot(self.target[0] + 0.5 - px, self.target[2] + 0.5 - pz) <= 2.0:
            self.reached_wp = True
            self.phase, self.look_band, self.look_turn = "LOOK", 0, -1
            print(f"[NAV] step={self.step} S2 到跟前没看到树干 → LOOK", flush=True)
            return list(NOOP)

        self.walk += 1
        if self.walk >= 60:
            self.walk, self.phase = 0, "S0"
            print(f"[NAV] step={self.step} S2 60 步仍未够到 → 回 S0", flush=True)
            return list(NOOP)
        return list(FORWARD)

    # ---------- S3 挖 ----------
    def s3(self, observation):
        if self.has_log(observation):
            self.done = True
            print(f"[NAV] step={self.step} DONE 拿到原木，攻击步数={self.attack}", flush=True)
            return list(NOOP)

        hit = observation.get("crosshair_hit") or {}

        if hit.get("block_name") in LEAVES and hit.get("block_distance", 99) < 3.0:
            self.phase, self.clear_step = "CLEAR", 0
            self.focus = FOCUS_LOCK
            print(f"[NAV] step={self.step} 树干被树叶挡住 → 清树叶", flush=True)
            return self.clear(observation)

        if self.is_wood(observation) and hit["block_distance"] < REACH:
            self.target = (hit["traced_block_x"], hit["traced_block_y"], hit["traced_block_z"])
            self.attack += 1
            self.reaim = 0
            return [0, 0, 0, self.pitch_bins(observation), 12, 3, 0, 0]

        # 准心滑开（树叶/抖动）：别立刻放弃，用锁定坐标重新对准，最多 20 步
        if self.attack > 0 and self.reaim < 20:
            self.reaim += 1
            return self.aim(self.yaw_bins(observation), self.pitch_bins(observation))

        # 看得到木头但够不到（攻击中距离漂出 3.5 米）→ 先走近，不能原地空瞄
        if self.is_wood(observation):
            bins, pbins = self.yaw_bins(observation), self.pitch_bins(observation)
            if bins or pbins != 12:
                return self.aim(bins, pbins)
            return list(FORWARD)

        if (hit.get("block_name") not in WOODS) or self.attack >= 90:
            self.phase, self.pick_wait = "PICK", 0
            print(f"[NAV] step={self.step} S3 结束(攻击{self.attack}步) → PICK", flush=True)
            return list(NOOP)
        return self.aim(self.yaw_bins(observation), self.pitch_bins(observation))

    # ---------- CLEAR 打掉挡路的树叶 ----------
    def clear(self, observation):
        hit = observation.get("crosshair_hit") or {}
        self.clear_step += 1
        if hit.get("block_name") not in LEAVES or self.clear_step > 14:
            self.clear_step = 0
            self.clears += 1
            if self.clears >= 6:
                self.clears, self.phase, self.walk = 0, "S0", 0
                self.beacon_cool = BEACON_COOLDOWN   # 打不动就先去问方向，别再回到同一片叶子
                print(f"[NAV] step={self.step} 清树叶 6 轮无果 → 回 S0（信标冷却）", flush=True)
            else:
                self.phase, self.look_band, self.look_turn = "LOOK", 0, -1
                print(f"[NAV] step={self.step} 树叶清掉一片 → 重新环视", flush=True)
            return list(NOOP)
        return [0, 0, 0, 12, 12, 3, 0, 0]         # 保持准心，连按攻击

    # ---------- 受阻判定 + 脱困 ----------
    def blocked(self):
        """最近 6 步水平位移 < 0.15 米，连续两次 → 判定受阻。
        正常走一步约 0.216 米，6 步窗口约 1.3 米，正常走路不会误判。"""
        moved = self.window_moved()
        if moved is None or moved >= 0.15:
            self.stuck = 0
            self.escapes = 0
            self.push = 0
            return False
        self.stuck += 1
        return self.stuck >= 2

    def start_escape(self, observation):
        """受阻后分类：
        贴住实体墙（<0.8m）= 2 格以上，跳不上去；
          画面里有树 + 树在高处 + 还有挖掘额度 → 挖台阶（STAIR）
          否则右转 30° 绕开
        射线越过障碍（无命中/只打到草花）= 一格台阶 → 起跳
        """
        pitch = observation["orientation"]["pitch"]
        if abs(pitch) > 10:                       # 先归零，避免俯角把地面误判成墙
            self.pitch_target = 0                 # 目标俯仰一起清掉，否则下一步又被抬回去
            return [0, 0, 0, 12 - int(round(pitch / 15)), 12, 0, 0, 0]

        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        dist = hit.get("block_distance")
        attached = dist is not None and dist <= ATTACHED_D and name not in PASSABLE

        # 判定不出实体障碍：先沿原路线硬走几步，还走不动才下结论
        if not attached and self.push < PUSH_STEPS:
            self.push += 1
            self.stuck = 2
            if self.push == 1:
                print(f"[NAV] step={self.step} 无实体障碍 → 沿原路线再走 {PUSH_STEPS} 步", flush=True)
            return list(FORWARD)
        self.push = 0

        # 2 格墙 + 树在高处 → 挖台阶（不叫 climb，爬山技能另做）
        if attached and name not in WOODS and self.tree_seen \
                and self.vert_hint == "up" and self.digs < STAIR_MAX:
            self.prev_phase = self.phase if self.phase in WALK_PHASES else "S1"
            self.phase, self.stair_attack = "STAIR", 0
            self.focus = FOCUS_LOCK
            print(f"[NAV] step={self.step} 两格墙({dist:.2f}m {name}) + 树在高处 → 挖台阶", flush=True)
            return self.stair(observation)

        self.escapes += 1
        if self.escapes > 4:
            self.escapes, self.phase, self.walk = 0, "S0", 0
            print(f"[NAV] step={self.step} 脱困 4 次无果 → 回 S0", flush=True)
            return list(NOOP)

        if attached:
            print(f"[NAV] step={self.step} 贴住高障碍({dist:.2f}m {name}) → 右转 30°", flush=True)
            return self.turn(2)

        self.prev_phase = self.phase
        self.phase, self.jump_step = "JUMP", 0
        self.jump_y0 = observation["position"][1]
        print(f"[NAV] step={self.step} 一格台阶 → 起跳", flush=True)
        return list(JUMP_FORWARD)

    def stair(self, observation):
        """挖台阶：对准贴脸的 2 格墙连按攻击，削掉上格后起跳上 1 格。
        每组台阶结束时统一走 JUMP（复用 y 净增判定）。"""
        hit = observation.get("crosshair_hit") or {}
        name, dist = hit.get("block_name"), hit.get("block_distance")
        solid = name is not None and name not in PASSABLE and name not in WOODS \
            and dist is not None and dist <= 2.5

        if solid and self.stair_attack < STAIR_BREAK:
            self.stair_attack += 1
            return [0, 0, 0, 12, 12, 3, 0, 0]     # 视角不动，连按攻击

        self.digs += 1
        self.prev_phase = self.prev_phase if self.prev_phase in WALK_PHASES else "S1"
        self.phase, self.jump_step = "JUMP", 0
        self.jump_y0 = observation["position"][1]
        print(f"[NAV] step={self.step} 台阶削平(打{self.stair_attack}步) → 起跳", flush=True)
        return list(JUMP_FORWARD)

    def jump(self, observation):
        """前进+起跳，观察 8 步后看 y 净增：
        ≥1 格 = 真的上了一格，回原阶段继续走；否则右转 30° 换方向。"""
        self.jump_step += 1
        if self.jump_step < JUMP_STEPS:
            return list(JUMP_FORWARD)

        gained = observation["position"][1] - self.jump_y0
        self.phase, self.jump_step = self.prev_phase, 0
        if gained >= Y_GAIN:
            self.escapes = 0
            print(f"[NAV] step={self.step} 跳跃脱困 y+{gained:.2f} → 继续 {self.phase}", flush=True)
            return list(FORWARD)
        print(f"[NAV] step={self.step} 跳跃失败 y+{gained:.2f} → 右转 30°", flush=True)
        return self.turn(2)

    # ---------- PICK 走到掉落点等拾取 ----------
    def pick(self, observation):
        tx, _, tz = self.target
        px, _, pz = observation["position"]
        dist = math.hypot(tx + 0.5 - px, tz + 0.5 - pz)
        if dist <= 1.2 or self.pick_wait >= 8:
            self.pick_wait += 1
            if self.pick_wait > 12:
                self.phase, self.walk = "S0", 0
                print(f"[NAV] step={self.step} PICK 失败 → 回 S0", flush=True)
            return list(NOOP)
        bins = self.yaw_bins(observation)
        if bins:
            return self.aim(bins, 12)
        return list(FORWARD)

    # ---------- RET 回撤 ----------
    def ret(self, observation):
        px, _, pz = observation["position"]
        if math.hypot(px - self.spawn[0], pz - self.spawn[1]) < 2.0:
            self.phase, self.asks, self.walk = "S0", 0, 0
            self.s1_total, self.reasks = 0, 0
            print(f"[NAV] step={self.step} 已回出生点", flush=True)
            return list(NOOP)
        bins = self.yaw_bins_to(observation, self.spawn)
        if bins:
            return self.turn(bins)
        return list(FORWARD)

    # ---------- 走路 / 视角 ----------
    def walk_action(self, observation):
        """前进 + 保持俯仰；但走路时不许抬头（抬头准心打天空，什么都探测不到）。"""
        target = max(0, min(WALK_PITCH_MAX, self.pitch_target))
        bins = self.pitch_action(observation, target)
        return [1, 0, 0, bins, 12, 0, 0, 0]

    def pitch_action(self, observation, target):
        """把俯仰调到 target（度，正=低头）。动作是相对量：12=不动，±1=15°。"""
        cur = observation["orientation"]["pitch"]
        return max(0, min(24, 12 + int(round((target - cur) / 15))))

    def x_to_bins(self, x):
        """画面水平偏移 → 15° 动作档位。x=-0.85 约等于左转 30°。"""
        return max(-12, min(12, int(round(x * FOV_HALF / 15))))

    # ---------- 几何 ----------
    def yaw_bins(self, observation):
        return self.yaw_bins_to(observation, (self.target[0], self.target[2]))

    def yaw_bins_to(self, observation, point):
        px, _, pz = observation["position"]
        yaw = observation["orientation"]["yaw"]
        dx, dz = point[0] + 0.5 - px, point[1] + 0.5 - pz
        if abs(dx) < 1e-6 and abs(dz) < 1e-6:
            return 0
        want = math.degrees(math.atan2(-dx, dz)) % 360      # yaw 0=+Z，增大朝 -X
        delta = (want - yaw + 540) % 360 - 180
        return max(-11, min(11, int(round(delta / 15))))

    def yaw_bins_to_wp(self, observation, point):
        """给「临时路标」用：路标是连续坐标，不是方块中心，所以不加 0.5。"""
        px, _, pz = observation["position"]
        yaw = observation["orientation"]["yaw"]
        dx, dz = point[0] - px, point[1] - pz
        if abs(dx) < 1e-6 and abs(dz) < 1e-6:
            return 0
        want = math.degrees(math.atan2(-dx, dz)) % 360
        delta = (want - yaw + 540) % 360 - 180
        return max(-11, min(11, int(round(delta / 15))))

    def pitch_bins(self, observation):
        px, py, pz = observation["position"]
        cur = observation["orientation"]["pitch"]
        tx, ty, tz = self.target
        horiz = math.hypot(tx + 0.5 - px, tz + 0.5 - pz)
        want = math.degrees(math.atan2((py + 1.62) - (ty + 0.5), max(0.3, horiz)))  # 正=低头
        return max(0, min(24, 12 + int(round((want - cur) / 15))))

    # ---------- 小工具 ----------
    def is_wood(self, observation):
        hit = observation.get("crosshair_hit") or {}
        return hit.get("block_name") in WOODS and hit.get("block_distance", 99) <= LOCK_DIST

    def lock(self, observation):
        hit = observation["crosshair_hit"]
        self.target = (hit["traced_block_x"], hit["traced_block_y"], hit["traced_block_z"])
        self.phase = "S2"
        print(f"[NAV] step={self.step} LOCK {self.target} dist={hit['block_distance']:.2f}", flush=True)

    def window_moved(self):
        if len(self.pos_hist) < 6:
            return None
        (x0, z0), (x1, z1) = self.pos_hist[-6], self.pos_hist[-1]
        return math.hypot(x1 - x0, z1 - z0)

    def has_log(self, observation):
        return any(item.get("item_id") in ("log", "log2")
                   for item in observation.get("inventory") or [])

    @staticmethod
    def turn(bins):
        return [0, 0, 0, 12, 12 + max(-12, min(12, bins)), 0, 0, 0]

    @staticmethod
    def aim(yaw_bins, pitch_bins):
        return [0, 0, 0, pitch_bins, 12 + max(-12, min(12, yaw_bins)), 0, 0, 0]
