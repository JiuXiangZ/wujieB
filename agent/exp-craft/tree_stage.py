"""树阶段 · 独立实现（A/B/C 三模块；按 docs/设计-树阶段模块结构v2.md 全量实现）

数据循环（第 2 条）：
    ① 感知 _perceive()：截图 → 模型**只回字段** → 写地图（格层 + 面层，200 步过期）
    ② 决策 _decide() ：地图摘要 + 上两次决策/结果 + 坐标/朝向/准心 → 模型选动作组
    ③ 执行 _exec()   ：把这一组执行到底 → 回到 ①

三段模块：
    A(W1) 建图 + 找树：_init_step / _w1_step / _perceive
    B(W2) 靠近 + 瞄准：_w2_step / _exec / 否决
    C(砍)  同列上下逐块：_chop_step

本文件不依赖旧阶段机的任何状态（phase/attack/reaim/focus/lock 都不碰）。
"""

import json
import math

# ── 常量 ────────────────────────────────────────────────────────────────
WOODS = {"wood", "log", "log2"}
LEAVES = {"leaves", "leaves2"}
REACH = 3.5                 # 挖的距离上限（[我] 2026-11-29 后已由 CHOP_DIST=2.5 的交接阈值取代）
CHOP_DIST = 2.5             # 【已停用】[我] 2026-11-29：C 不再限制 2.5 米，改由 W2 交接时保证
EYE = 1.62
NEED_LOGS = 6
TURN_BIN = 15.0

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FORWARD = [1, 0, 0, 12, 12, 0, 0, 0]
ATTACK = [0, 0, 0, 12, 12, 3, 0, 0]

GROUPS = {
    0: "前进一格", 1: "左移一格", 2: "右移一格", 3: "前进+跳",
    4: "左转30°", 5: "右转30°", 6: "左转90°", 7: "右转90°",
    8: "左转15°", 9: "右转15°", 10: "抬头15°", 11: "低头15°", 12: "回平视",
    13: "破坏挡准心的树叶",
    14: "后退一格",          # [我] 2026-11-29 新增：被两格墙/树干贴脸挡住时用
}

# 感知字段的合法取值（写进 prompt，也用于容错）
TERRAINS = ("平地", "上坡", "下坡", "山脊", "悬崖", "峭壁", "裂谷", "洞穴口")
BIOMES = ("森林", "平原", "沙漠", "沼泽", "山地", "雪原", "丛林")
WATERS = ("河流", "湖泊")
DANGERS = ("坠落", "岩浆", "挡路草丛")

SNAP_NEAR_GRID = 25.0       # 有变化
SNAP_EMPTY_1 = 40.0         # 一次全空
SNAP_EMPTY_2 = 60.0         # 连续两次全空
FRESH_STEPS = 200           # 信息保质期
FACT_RANGE = 8.0            # 精度红线：8 格内才算事实
CALL_BUDGET = 250           # 调用预算
ASK_PER_TREE = 12           # 每棵树询问上限
# 卡住判据（[我] 2026-11-29：不要那么频繁，要给动作组执行的时间）
CORNER_TICKS = 9            # 连续 9 拍都在发移动动作（≈ 一整组）
CORNER_DIST = 0.5           # 这 9 拍总共挪不到 0.5 格 → 判卡住
CORNER_COOL = 25            # 触发一次后冷却 25 拍，期间不再判卡住
# 自动跳跃（[我] 2026-11-29 定：跳跃改成自动过程，不再指望模型选 3 号）
#   连续 AUTOJUMP_TICKS 拍"发了移动动作却几乎没挪动" → 打开；一旦真的挪动就关掉
AUTOJUMP_TICKS = 3
# 贴脸树叶（[我] 2026-11-29 定）：准心是树叶且贴得很近 → 直接破掉
LEAF_FACE_DIST = 0.6        # 准心读数 = 0.3 + 实际间距；贴脸约 0.30
LEAF_MAX_HITS = 40          # 同一格最多打 40 拍，打不破就先不管它
VETO_MAX = 5                # 同一棵树被否决几次就放弃（[我] 2026-11-29 定为 5，原稿写 3）
STUCK_MIN_SHIFT = 0.30      # 一组"移动类"动作挪不到这么多格，就算走不动（实测正常约 1.9 格）
STUCK_MAX = 3               # 连续几组走不动就放弃这棵树（[我] 2026-11-29 定）


def _wrap(deg):
    return (float(deg) + 540.0) % 360.0 - 180.0


def _yaw_bins(now_yaw, want_yaw):
    return max(-12, min(12, int(round(_wrap(want_yaw - now_yaw) / TURN_BIN))))


def _bins_to_point(pos, orient, target):
    """把视角调到指向某个点 → (水平档, 俯仰档)。0/12 表示已到位。"""
    px, py, pz = pos
    yaw = float(orient.get("yaw", 0.0))
    pit = float(orient.get("pitch", 0.0))
    tx, ty, tz = target
    dx, dz = float(tx) - float(px), float(tz) - float(pz)
    if abs(dx) < 1e-6 and abs(dz) < 1e-6:
        return 0, 12
    want_yaw = math.degrees(math.atan2(-dx, dz)) % 360.0
    horiz = math.hypot(dx, dz)
    want_pit = math.degrees(math.atan2((float(py) + EYE) - float(ty), max(0.3, horiz)))
    pb = 12 + int(round((want_pit - pit) / TURN_BIN))
    return _yaw_bins(yaw, want_yaw), max(0, min(24, pb))


def face_centers(pos, cell):
    """方块四个水平侧面中心（往内缩 0.02，避免射线打边界判空），按距离排序取最近 2 个。"""
    px, _, pz = pos
    bx, by, bz = cell
    k = 0.02
    cx, cz = bx + 0.5, bz + 0.5
    fy = by + 0.5
    faces = [(bx + 1.0 - k, fy, cz), (bx + k, fy, cz),
             (cx, fy, bz + 1.0 - k), (cx, fy, bz + k)]
    faces.sort(key=lambda f: (f[0] - px) ** 2 + (f[2] - pz) ** 2)
    return faces[:2]


# ── 地图（两层：格层 + 面层；带 200 步保质期与 0.6/0.4 融合）─────────────
class WorldMap:
    def __init__(self):
        self.cells = {}     # (x,z) -> dict
        self.faces = []     # list[dict]：类别/候选/绝对方位/张角/半径带/置信/步号

    def cell(self, x, z):
        return self.cells.setdefault((int(math.floor(x)), int(math.floor(z))),
                                     {"y": None, "water": 0, "water_kind": None, "visit": 0,
                                      "slope": None, "biome": None, "danger": 0,
                                      "mark": set(), "step": 0})

    def note_water(self, x, z, kind=None, now=0):
        c = self.cell(x, z)
        c["water"] = min(3, c["water"] + 1)
        c["water_kind"] = kind or c["water_kind"]
        if now:
            c["step"] = now           # 记步号 → 过了 200 步降为“待复核”，不再封路

    def note_danger(self, x, z, what, now=0):
        c = self.cell(x, z)
        c["danger"] = min(2, c["danger"] + 1)
        c["mark"].add(what)
        if now:
            c["step"] = now

    def visit(self, x, z):
        self.cell(x, z)["visit"] += 1

    def blocked(self, x, z, now=0, pos=None):
        """能不能迈这一步。

        精度红线（第 1 条）：**8 格内**才算事实、才能封路；
        8 格外的只算大概 → 返回 False（低权重参考，不拦人）。
        信息过期（200 步）同样降级为待复核，不封路。
        """
        c = self.cells.get((int(math.floor(x)), int(math.floor(z))))
        if not c:
            return False
        if pos is not None:
            if math.hypot(float(x) - float(pos[0]), float(z) - float(pos[2])) > FACT_RANGE:
                return False    # 8 格外：只是大概，不封路
        if now and c["step"] and (now - c["step"]) > FRESH_STEPS:
            return False        # 过期信息不作数（降级为待复核）
        return bool(c["water"] or c["danger"] >= 1)

    def add_face(self, kind, name, yaw_abs, span, band, now):
        """面层写入。第 3 条：二次确认收窄；#11「实/大概」；#12 融合（新 0.6+旧 0.4）。

        #11（[我] 2026-11-29 定稿）：**不再存 0~10 的置信分**（那只是“看过几次”的换算，
        和 seen 重复），改成二值「实 / 大概」，来源就是 8 格精度红线：
            半径带下界 ≤ 8 格  → 实（准心够得着，算事实）
            否则 / 或看过 ≥3 次 → 也标实
        """
        for f in self.faces:
            if f["kind"] == kind and f["name"] == name and abs(_wrap(f["yaw"] - yaw_abs)) <= 15.0:
                # ── 第 3 条：同一对象二次确认 → 半径带 ×0.7、张角收窄（先把这次读数本身收窄）
                span_new = max(span * 0.7, 6.0)
                band_new = (band[0] * 0.7, band[1] * 0.7)
                f["seen"] = f.get("seen", 1) + 1
                # ── #12 融合：同源连续两次答案一样（方位/张角/半径带都对得上）→ 直接覆盖
                same_twice = (f.get("last_raw") is not None
                              and abs(_wrap(yaw_abs - f["last_raw"][0])) <= 2.0
                              and abs(span - f["last_raw"][1]) <= 2.0
                              and abs(band[0] - f["last_raw"][2]) <= 2.0)
                # ── #12「差 ≥7 → 覆盖」：**只给水用**（[我] 2026-11-29）；
                #    差 = 半径带下界之差（米）：两处水估的距离差 7 米以上 → 旧的作废
                water_jump = (kind == "水" and abs(band[0] - f["band"][0]) >= 7.0)
                if same_twice or water_jump:
                    f["yaw"] = yaw_abs % 360.0
                    f["span"] = span_new
                    f["band"] = band_new
                else:
                    f["yaw"] = (f["yaw"] * 0.4 + yaw_abs * 0.6) % 360.0
                    f["span"] = f["span"] * 0.4 + span_new * 0.6
                    f["band"] = (f["band"][0] * 0.4 + band_new[0] * 0.6,
                                 f["band"][1] * 0.4 + band_new[1] * 0.6)
                f["solid"] = (f["band"][0] <= FACT_RANGE) or (f["seen"] >= 3)
                f["last_raw"] = (yaw_abs, span, band[0])
                f["step"] = now
                return
        self.faces.append({"kind": kind, "name": name, "yaw": yaw_abs % 360.0,
                           "span": span, "band": band,
                           "step": now, "seen": 1,
                           "solid": band[0] <= FACT_RANGE,
                           "last_raw": (yaw_abs, span, band[0])})

    def avoid_list(self, px, pz, now=0, reach=FACT_RANGE, limit=6):
        """第 5 条 B1：本次必须避开的坐标。

        只列 **8 格内（精度红线内）** 且 **没过 200 步保质期** 的危险格；
        按离人由近到远排序，最多 limit 条。
        """
        rows = []
        for (x, z), v in self.cells.items():
            if not (v["water"] or v["danger"] >= 1):
                continue
            d = math.hypot(x + 0.5 - float(px), z + 0.5 - float(pz))
            if d > reach:
                continue
            if now and v["step"] and (now - v["step"]) > FRESH_STEPS:
                continue
            what = set(v["mark"])
            if v["water"]:
                k = str(v["water_kind"] or "")
                if "lava" in k:
                    what.add("岩浆")
                elif "water" in k or not k:
                    what.add("水")
                else:
                    what.add(k)
            if not what:
                what.add("危险")
            rows.append((d, x, z, "/".join(sorted(what))))
        rows.sort()
        return rows[:limit]

    def digest(self, now=0):
        """给模型看的地图摘要（只给新鲜的、8 格内的事实）。

        注：危险/避开的坐标**不在这里**，由 `avoid_list()` 单列一段（第 5 条 B1）。
        """
        rows = []
        for f in self.faces[-8:]:
            if now and f["step"] and (now - f["step"]) > FRESH_STEPS:
                continue
            rows.append(f"{f['kind']}{f['name']}@{f['yaw']:.0f}°±{f['span']:.0f}°"
                        f"({f['band'][0]:.0f}~{f['band'][1]:.0f}米)"
                        f"{'「实」' if f.get('solid') else '「大概」'}")
        out = ""
        if rows:
            out += "地图面：" + "；".join(rows) + "\n"
        return out

    def grid11(self, px, pz):
        """11×11 字符图：. 未探 / o 走过 / w 水 / # 危险。"""
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        lines = []
        for dz in range(-5, 6):
            row = ""
            for dx in range(-5, 6):
                c = self.cells.get((cx + dx, cz + dz))
                if not c:
                    row += "."
                elif c["water"]:
                    row += "w"
                elif c["danger"] >= 1:
                    row += "#"
                elif c["visit"]:
                    row += "o"
                else:
                    row += "."
            lines.append(row)
        return "\n".join(lines)


class TreeStage:
    """树阶段总装。step(observation) → 8 整数动作；None 表示树阶段结束。"""

    RADII = (40.0, 80.0, 120.0, 160.0, 200.0, 240.0)
    SEG = 12.0
    SCAN_PITCHES = (0.0, 45.0)

    def __init__(self, ask, log_count, say=None):
        self.ask = ask
        self.log_count = log_count
        self.say = say or (lambda m: None)

        self.map = WorldMap()
        self.step_no = 0
        self.prev = None
        self.calls = 0

        # A
        self.sectors = [{"done": 0.0, "fail": 0} for _ in range(12)]
        self.radius_i = 0
        self.sector = None
        self.accum = 0.0
        self.last_snap_sector = None            # 上一次为"扇区边界"拍过照的扇区（同扇区不重复拍）
        self.walk_left = 0
        self.lock_target = None                 # 锁定那棵树的坐标（可空：B 靠截图靠近，不需要坐标）
        self.has_tree = False                   # 是否已锁定最近的那一棵树
        self.lock_band = None                   # 模型报的远近（近/中/远）
        self.tree_yaw = None                    # 模型报的"树方位"（绝对方位；W2 里本地对准用）
        self.near_locked = False                # 第一次判“近”之后就一直停在瞄准模式（[我] 2026-11-29 定）

        self.init_i = 0
        self.init_base = None
        self.init_readings = []

        # 快照调度
        self.odo = 0.0
        self.snap_gap = SNAP_NEAR_GRID
        self.empty_streak = 0

        # #9 A 阶段快照触发器（[我] 2026-11-29：只在没锁树时用）
        self.tr_last_pos = None
        self.tr_last_cls = None
        self.tr_move_n = 0                      # 连续发移动动作的拍数
        self.tr_move_d = 0.0                    # 这几拍累计挪了多少格
        self.tr_cool = 0                        # 卡住触发后的冷却拍数
        self.tr_force = None
        self.tr_why = None
        self.last_biome = None
        self.corner_esc = 0                     # 卡住后本地脱困的计数（[我] 2026-11-29 定：脱困交给本地）
        self.corner_note = None                 # 卡住要带给模型的提示（"这里前进会卡住、且危险"）
        self.last_snap_step = 0                 # 上一次拍照的步号（卡住拍照限频用）

        # B
        self.group = None
        self.group_steps = 0
        self.walk_n = 0
        self.last_terrain = "未知"
        self.turn_left = 0.0
        self.pitch_target = None
        self.hist = []
        self.asks_this_tree = 0
        self.grp_from = None                    # 动作组起点坐标（算“上一步位移”用）
        self.grp_seen = None                    # 动作组开始那一刻看到的情况（第 5 条 B1）
        self.last_shift = None                  # 上一组动作的实际位移（第 5 条 B1）
        self.veto_count = 0                     # 这一棵树被否决了几次（第 5 条 B7）
        self.veto_tree = None                   # 上面这个计数属于哪一棵树
        self.veto_note = None                   # 否决后要给模型看的“干净方向”（第 5 条 B7）
        self.stuck_n = 0                        # 连续几组“该挪动却没挪动”（第 5 条 B7）

        # #14 危险检查（第 7 条 ⑤）
        self.insp_on = False                    # 模型报了水/坠落/峭壁 → 待查
        self.insp_cell = None                   # 要查的那一格（前方一格的地板）
        self.insp_pitch = None                  # 检查前的俯仰（查完要复位到这里）
        self.insp_try = 0

        # C
        self.chop_cell = None
        self.chop_P = None
        self.chop_stage = "下方"
        self.face_try = 0
        self.chop_stall = 0
        self.chop_cut = 0                       # 这棵树砍掉了几块（#18：判断是不是真砍过）
        self.chop_started = False               # 这一次是否已经开始砍（砍过才算“这一块没了”）
        self.chop_was_wood = False              # 上一拍砍的是不是树干（砍树叶不算砍掉一块）
        self.chop_aimed = False                 # 上一拍是不是**正对着目标格**在砍（防误判"砍掉了"）
        self.chop_done = []                     # #18：已砍完的树干列坐标 [(x, z), ...]

        # 贴脸树叶（[我] 2026-11-29 定）
        self.leaf_cell = None
        self.leaf_hits = 0
        self.leaf_stuck = set()

        # 自动跳跃（[我] 2026-11-29 定）
        self.aj_n = 0                           # 连续几拍移动了却没挪动
        self.auto_jump = False                  # 打开后，前进类动作自动带跳

        self.finished = False

    # ── 工具 ────────────────────────────────────────────────────────
    @staticmethod
    def _pos(o):
        return tuple(o["position"])

    @staticmethod
    def _orient(o):
        return o.get("orientation") or {}

    @staticmethod
    def _hit(o):
        return o.get("crosshair_hit") or {}

    def _hit_cell(self, o):
        h = self._hit(o)
        if h.get("traced_block_x") is None:
            return None, h.get("block_name"), None
        return ((int(h["traced_block_x"]), int(h["traced_block_y"]),
                 int(h["traced_block_z"])), h.get("block_name"), h.get("block_distance"))

    def _ok_call(self):
        return self.calls < CALL_BUDGET

    def _call(self, prompt, image=None):
        if not self._ok_call():
            return ""
        self.calls += 1
        try:
            return self.ask(prompt, image or "") or ""
        except Exception as exc:
            self.say(f"调用失败：{type(exc).__name__}")
            return ""

    # ── 主流程 ──────────────────────────────────────────────────────
    def step(self, observation):
        if self.finished:
            return None
        # [我] 2026-11-29：**调用预算 250 用完 → 树阶段立即结束**，
        #   不许再用"空感知"把步数烧光（上一局 5000 多步就是这么没的）
        if not self._ok_call():
            self.finished = True
            self.say(f"调用预算 {CALL_BUDGET} 已用完 → 树阶段立即结束")
            return None
        self.step_no = observation.get("step") or self.step_no
        logs = self.log_count(observation)
        self._last_logs = logs

        # ① 原木够 → 结束
        if logs >= NEED_LOGS:
            self.finished = True
            self.say(f"原木 {logs}/{NEED_LOGS} 已够 → 树阶段结束")
            return None

        pos = self._pos(observation)
        orient = self._orient(observation)

        # 里程（供快照间隔）
        if self.prev is not None:
            _d = math.hypot(pos[0] - self.prev[0], pos[2] - self.prev[1])
            self.odo += _d
            # 自动跳跃：连续 AUTOJUMP_TICKS 拍"发了移动动作却没挪动" → 打开；真挪动了就关
            _la = observation.get("last_action")
            if isinstance(_la, dict):
                _la = _la.get("action")
            _was_move = (isinstance(_la, (list, tuple)) and len(_la) > 1
                         and (_la[0] in (1, 2) or _la[1] in (1, 2)))
            if _was_move:
                if _d > 0.05:
                    if self.auto_jump:
                        self.say("自动跳跃：已经走动 → 关掉")
                    self.aj_n, self.auto_jump = 0, False
                    self.corner_esc = 0          # 真挪动了 → 脱困计数清零
                else:
                    self.aj_n += 1
                    if self.aj_n >= AUTOJUMP_TICKS and not self.auto_jump:
                        self.auto_jump = True
                        self.say(f"自动跳跃：连续 {self.aj_n} 拍移动没挪动 → 打开（前进自动带跳）")
        self.prev = (pos[0], pos[2])

        # ② C 砍树活跃
        if self.chop_cell is not None:
            return self._chop_step(observation)

        # ③ 建初图：8 向 × 2 俯仰（只记坐标+方向）
        if self.init_base is None:
            self.init_base = float(orient.get("yaw", 0.0))
        if self.init_i < 16:
            return self._init_step(observation)

        # ③' 建初图完成后：**按方向要字段**（首次感知）
        if not getattr(self, "_seeded", False):
            self._seeded = True
            self._perceive(observation, first=True)
            return list(NOOP)

        # ④ 平视判定（唯一一处，含门控）
        act = self._pitch_rule(observation)
        if act is not None:
            return act

        # ④' 危险检查（第 7 条 ⑤ / #14）：模型报了水/坠落/峭壁 → 对「前方一格」本地读一次
        act = self._inspect_step(observation)
        if act is not None:
            return act

        # ⑤ 快照调度：走够间隔就跑一次感知
        #    #9（[我] 2026-11-29）：A 阶段环境一变就**立刻拍**，不等攒够里程。
        #    只在没锁树时查 —— 一旦报出树就进 W2，届时由 B3「每 3 格一拍」负责。
        if not self.has_tree:
            _fired = self._trigger_snap(observation)
            if _fired:
                if _fired.startswith("卡住"):
                    # [我] 2026-11-29 定：**脱困交给本地**，不再每次卡住都拍照（run102 里 146/250 次调用
                    # 都是这么烧掉的）。只有"已经本地脱困 3 次 + 距上次拍照 ≥100 步"才拍一次。
                    if self.corner_esc >= 2 and (self.step_no - self.last_snap_step) >= 100:
                        self.corner_esc = 0
                        self.odo = 0.0
                        self.snap_gap = SNAP_NEAR_GRID
                        self.say(f"卡住已连续脱困 3 次 → 拍一次照看看（{_fired}）")
                        self._perceive(observation)
                        return list(NOOP)
                    act = self._corner_escape()
                    if act is not None:
                        return act
                else:
                    self.odo = 0.0
                    self.snap_gap = SNAP_NEAR_GRID          # 间隔复位 25 格
                    self.say(f"快照触发器：{_fired} → 立刻拍一拍（间隔复位 25 格）")
                    self._perceive(observation)
                    return list(NOOP)

        #    B3：**靠近树期间每 3 格就感知一拍**（第 1 条），这样"远近档"会被反复刷新，
        #        才能真正做到"反复靠近直到模型判近"
        gap = 3.0 if self.has_tree else self.snap_gap
        if self.odo >= gap:
            self.odo = 0.0
            self._perceive(observation)
            return list(NOOP)

        # ⑥ 命中判定：水 → 记水；木头且近 → 启动 C
        cell, name, dist = self._hit_cell(observation)

        # ⑥' 贴脸树叶 → 直接破掉（[我] 2026-11-29：leaves 贴脸就破坏）
        #     依据：真机 `world-bxbkdd1m` 步 190~250，准心 leaves@0.30、人一动不动，
        #     39 棵树就是这样被"走不动"放弃的。破叶不花模型调用。
        if (name in LEAVES and cell is not None and dist is not None
                and float(dist) <= LEAF_FACE_DIST and tuple(cell) not in self.leaf_stuck):
            if tuple(cell) == self.leaf_cell:
                self.leaf_hits += 1
            else:
                self.leaf_cell, self.leaf_hits = tuple(cell), 1
            if self.leaf_hits > LEAF_MAX_HITS:
                self.leaf_stuck.add(tuple(cell))
                self.say(f"贴脸树叶 {cell} 打了 {LEAF_MAX_HITS} 拍没破 → 先不管这一格")
            else:
                return list(ATTACK)
        if name and "water" in str(name):
            self.map.note_water(pos[0] - math.sin(math.radians(float(orient.get("yaw", 0.0)))),
                                pos[2] + math.cos(math.radians(float(orient.get("yaw", 0.0)))),
                                str(name), self.step_no)

        if cell is not None and name in WOODS:
            dist_v = float(dist if dist is not None else 99)
            # 第 5 条 B6（[我] 2026-11-29 改）：准心命中树干 **且 ≤2.5 米** 才交给 C。
            # 2.5 米这道线从 C 挪到这里 —— C 内部不再检查距离。
            if dist_v <= CHOP_DIST:
                self.lock_target = (cell[0], cell[2])
                self.has_tree = True
                self.asks_this_tree = 0
                self._start_chop(cell)
                self.say(f"准心命中树干 {cell}（{dist_v:.1f}）→ 启动砍树模块")
                return list(NOOP)

        # ⑦ 记访问
        self.map.visit(pos[0], pos[2])

        # ⑧ 分派：有树 → B；没树 → A
        if self.has_tree:
            return self._w2_step(observation)
        return self._w1_step(observation)

    # ── 平视（唯一一处）──────────────────────────────────────────────
    def _pitch_rule(self, observation):
        """第 8 条：检查中不干预；近档不约束；远/中且非上坡下坡 → 平视；快照前回平视。"""
        if self.insp_on:
            return None                       # 第 8 条 1：正在做危险检查 → 不干预视角
        if getattr(self, "_checking_pitch", None) is not None:
            want = self._checking_pitch
            pb = self._pitch_act(observation, want)
            if pb == 12:
                self._checking_pitch = None
                return None
            act = list(NOOP)
            act[3] = pb
            return act
        pitch = float(self._orient(observation).get("pitch", 0.0))
        if self._is_near():
            return None                       # 近档（瞄准）不约束
        if self.lock_target is None and abs(pitch) > 7.0:
            act = list(NOOP)
            act[3] = self._pitch_act(observation, 0.0)
            return act
        if self.odo >= self.snap_gap and abs(pitch) > 7.0:
            act = list(NOOP)                  # 快照前先回平视
            act[3] = self._pitch_act(observation, 0.0)
            return act
        return None

    def _pitch_act(self, observation, want_pitch):
        cur = float(self._orient(observation).get("pitch", 0.0))
        return max(0, min(24, 12 + int(round((float(want_pitch) - cur) / TURN_BIN))))

    def _is_near(self):
        return self.lock_band == "近"

    def _fail_sector(self):
        """第 5 条 B7：放弃一棵树时，把这次失败记到当前正在探索的扇区（回 A 后该方向降权）。"""
        if self.sector is not None and 0 <= self.sector < len(self.sectors):
            self.sectors[self.sector]["fail"] += 1

    # ── A：建初图 / 探索 ────────────────────────────────────────────
    def _init_step(self, observation):
        pos = self._pos(observation)
        yaw = float(self._orient(observation).get("yaw", 0.0))
        d = self.init_i % 8
        pitch = self.SCAN_PITCHES[self.init_i // 8]
        want = (self.init_base + d * 45.0) % 360.0
        act = list(NOOP)
        yb = _yaw_bins(yaw, want)
        pb = self._pitch_act(observation, pitch)
        if yb != 0 or pb != 12:
            act[4] = 12 + yb
            act[3] = pb
            return act
        cell, name, dist = self._hit_cell(observation)
        self.init_readings.append({"方向": want, "俯仰": pitch, "格": cell})
        self.init_i += 1
        if self.init_i >= 16:
            self.say(f"建初图完成：{len(self.init_readings)} 条（坐标+方向）")
        return list(NOOP)

    def _init_digest(self):
        rows = []
        for r in self.init_readings:
            g = r.get("格")
            rows.append(f"{r['方向']:.0f}°/俯{r['俯仰']:.0f}°: " +
                        (f"格({g[0]},{g[1]},{g[2]})" if g else "无命中"))
        return "；".join(rows)

    # ── 危险检查（第 7 条 ⑤ / #14）──────────────────────────────────
    @staticmethod
    def _is_solid_block(name):
        """前方一格到底是不是实心（能不能落脚）。水/岩浆/空 → 不是。"""
        n = str(name or "")
        if "water" in n or "lava" in n:
            return False
        return n not in ("", "air", "none_in_range", "None")

    def _mark_unwalkable(self, cell, name):
        """把这一格标成不可通行。**这种是低头核对过坐标的，永久有效**（[我] 2026-11-29）。

        写法：步号置 0 = 不走保质期（blocked() 只在步号非 0 时才判过期）。
        """
        x, z = int(math.floor(cell[0])), int(math.floor(cell[2]))
        n = str(name or "")
        if "water" in n:
            self.map.note_water(x, z, n)
        elif "lava" in n:
            self.map.note_water(x, z, n)
            self.map.note_danger(x, z, "岩浆")
        else:
            self.map.note_danger(x, z, "坠落" if not n or n == "none_in_range" else n)
        c = self.map.cell(x, z)
        c["step"] = 0                     # 0 = 永久有效（核对过坐标）
        c["mark"].add("验")

    def _end_inspect(self):
        self.insp_on = False
        self.insp_cell = None
        self.insp_try = 0
        if self.insp_pitch is not None:
            # 第 7 条 ⑤：查完复位到**检查前**的视角（不是回平视）
            self._checking_pitch = self.insp_pitch
        self.insp_pitch = None

    def _inspect_step(self, observation):
        """模型报了 水/坠落/峭壁 → 低头对准「前方一格」读一次。

        · 用坐标反算该低头多少度（不用固定角度）
        · 读数坐标 == 前方那一格：实心 → 这格可走；不是实心 → 标不可通行
        · 8 拍还照不到 → 结论不明，保留原来的判断
        """
        if not self.insp_on:
            return None
        pos = self._pos(observation)
        orient = self._orient(observation)
        if self.insp_cell is None:
            self.insp_pitch = float(orient.get("pitch", 0.0))
            rad = math.radians(float(orient.get("yaw", 0.0)))
            self.insp_cell = (int(math.floor(pos[0] - math.sin(rad))),
                              int(math.floor(pos[1])) - 1,
                              int(math.floor(pos[2] + math.cos(rad))))
            self.insp_try = 0
            self.say(f"危险检查：低头看前方一格 {self.insp_cell}")
        tgt = self.insp_cell
        cell, name, _d = self._hit_cell(observation)
        if cell is not None and tuple(cell) == tgt:
            if self._is_solid_block(name):
                self.map.visit(tgt[0], tgt[2])
                self.map.cell(tgt[0], tgt[2])["mark"].add("实")
                self.say(f"危险检查：{tgt} 读到实心 {name} → 这格可走")
            else:
                self._mark_unwalkable(tgt, name)
                self.say(f"危险检查：{tgt} 读到 {name} → 标不可通行")
            self._end_inspect()
            return list(NOOP)
        self.insp_try += 1
        if self.insp_try > 8:
            self.say("危险检查：8 拍没照到前方一格 → 结论不明，保留原判断")
            self._end_inspect()
            return list(NOOP)
        _yb, pb = _bins_to_point(pos, orient,
                                 (tgt[0] + 0.5, tgt[1] + 1.0, tgt[2] + 0.5))
        act = list(NOOP)
        act[3] = pb
        return act

    # ── A：#9 快照触发器（只在 A 阶段用）──────────────────────────────
    @staticmethod
    def _hit_class(name):
        """把准心读数压成"类别"，用于判断方块突变。"""
        n = str(name or "")
        if n in ("", "air", "none_in_range", "None"):
            return "空"
        if n in WOODS:
            return "木"
        if n in LEAVES:
            return "树叶"
        if "lava" in n:
            return "岩浆"
        if "water" in n:
            return "水"
        return "其它"

    _MEANINGFUL = ("木", "树叶", "水", "岩浆")

    def _trigger_snap(self, observation):
        """第 4 条 A1（[我] 2026-11-29 定稿）：环境一变就立刻拍，不等攒够 25 格。

        ① 卡住 2 步（连续两拍水平位移 < 0.05 格）
        ② 方块突变（空 ↔ 木/树叶/水/岩浆，或这几个之间互换；单纯换同名方块/距离变化不算）
        ④ 到扇区边界（_w1_step 换扇区时置标志）
        ⑤ 进新群系（_perceive 发现群系变了时置标志 + 间隔复位）
        （③ 先验被证伪 → [我] 决定去掉：树只有方向没有坐标，近处打不到也可能只是太远）
        """
        pos = self._pos(observation)
        fired = None

        # ① 卡住：**连续 CORNER_TICKS 拍都在发移动动作、却总共挪不到 CORNER_DIST 格**
        #    （[我] 2026-11-29：不能两拍就判 —— 要给一整组动作执行的时间；触发后还要冷却）
        la = observation.get("last_action")
        if isinstance(la, dict):
            la = la.get("action")
        if not isinstance(la, (list, tuple)):
            la = []
        was_move = len(la) > 1 and (la[0] in (1, 2) or la[1] in (1, 2))
        if self.tr_cool > 0:
            self.tr_cool -= 1
        if was_move and self.tr_last_pos is not None:
            d = math.hypot(pos[0] - self.tr_last_pos[0], pos[2] - self.tr_last_pos[1])
            self.tr_move_n += 1
            self.tr_move_d += d
            if self.tr_move_n >= CORNER_TICKS:
                if self.tr_move_d < CORNER_DIST and self.tr_cool == 0:
                    fired = f"卡住（连走 {self.tr_move_n} 拍只挪 {self.tr_move_d:.2f} 格）"
                    self.tr_cool = CORNER_COOL
                self.tr_move_n = 0
                self.tr_move_d = 0.0
        else:
            self.tr_move_n = 0
            self.tr_move_d = 0.0
        self.tr_last_pos = (pos[0], pos[2])

        # ② 方块类别突变
        _cell, name, _dist = self._hit_cell(observation)
        cls = self._hit_class(name)
        if fired is None and self.tr_last_cls is not None and cls != self.tr_last_cls:
            if cls in self._MEANINGFUL or self.tr_last_cls in self._MEANINGFUL:
                fired = f"方块突变 {self.tr_last_cls}→{cls}"
        self.tr_last_cls = cls

        # ④ / ⑤ 由别处置的标志
        if fired is None and self.tr_force:
            fired = self.tr_force
        self.tr_force = None

        self.tr_why = fired
        return fired                     # 返回原因字符串（None = 不触发）

    def _path_ok(self, pos, yaw, limit):
        """沿方位走 limit 格、逐格查地图：这一段有新鲜的水/坠落/两格墙 → 本地到不了。

        limit 由调用方限制在 8 格内（精度红线：8 格外的地图只算大概，不能判能不能走）。
        """
        rad = math.radians(yaw)
        dx, dz = -math.sin(rad), math.cos(rad)
        for i in range(1, max(1, int(limit)) + 1):
            if self.map.blocked(pos[0] + dx * i, pos[2] + dz * i, self.step_no, pos):
                return False
        return True

    def _pick_tree(self, pos):
        """第 4 条 A4：选「最近且本地能到」的一棵（[我] 2026-11-29 定）。

        · 只在**还没锁树**时调用；锁了就不重选（避免目标方位被每 3 格一拍反复改写）
        · 「能不能到」**只在 8 格内判断**（精度红线）；8 格外的只按远近排，
          走过去由每 3 格一拍继续修正，真过不去再靠否决/走不动换树
        · 返回选中的树面 dict，或 None（没有没过保质期的候选）
        """
        cands = [f for f in self.map.faces
                 if f["kind"] == "树"
                 and not (self.step_no and f["step"]
                          and (self.step_no - f["step"]) > FRESH_STEPS)]
        if not cands:
            return None
        for f in cands:
            f["reachable"] = self._path_ok(pos, f["yaw"], min(f["band"][0], FACT_RANGE))
        ok = [f for f in cands if f["reachable"]]
        pool = ok if ok else cands
        return min(pool, key=lambda f: f["band"][0])

    def _corner_escape(self):
        """卡住时的**本地脱困**（[我] 2026-11-29 定：只后退，不转向；并把"这里前进会卡住"告诉模型）。

        退一格 + 记一条提示，下一次决策时把「那个方向前进会卡住、而且危险」说给模型听。
        """
        self.corner_esc += 1
        self.corner_note = ("**⚠ 刚才往那边走卡住了**：连续 9 拍一点没动，而且那个方向有危险。"
                            "**别再直接往那个方向前进**：要么用 4~9 转向换个方向，要么继续后退绕开。")
        self.say(f"卡住 → 本地后退一格（第 {self.corner_esc} 次）")
        return [2, 0, 0, 12, 12, 0, 0, 0]      # 0 号位=2 后退

    def _w1_step(self, observation):
        pos = self._pos(observation)
        yaw = float(self._orient(observation).get("yaw", 0.0))

        if self.sector is None:
            best, best_score = None, 1e9
            for i, s in enumerate(self.sectors):
                if s["fail"] >= 4:
                    continue
                rad = math.radians(i * 30.0)
                tx = pos[0] - math.sin(rad) * 6.0
                tz = pos[2] + math.cos(rad) * 6.0
                if self.map.blocked(tx, tz, self.step_no, pos):
                    continue
                score = s["done"] + s["fail"] * 5.0
                if score < best_score:
                    best, best_score = i, score
            if best is None:
                # [我] 2026-11-29 定（乙）：**不要清空重扫**。清空只会无限重扫同一圈
                # （run104：12 个方向全被否决 → 清零 → 再全否决 …「开始扇区」出现 170 次、
                #   170 次拍照把预算烧光）。改成：失败次数减半，挑最轻的那个方向先试，
                #   保证永不返回空，也不会把整圈清零。
                for s in self.sectors:
                    s["fail"] = max(0, s["fail"] // 2)
                best = min(range(len(self.sectors)),
                           key=lambda i: (self.sectors[i]["fail"], self.sectors[i]["done"]))
                self.say(f"12 个方向都被否决过 → 失败次数减半，先试方向 {best}（{best * 30}°）")
            self.sector = best
            self.accum = 0.0
            if best != self.last_snap_sector:     # [我] 2026-11-29：只有真的换了新扇区才拍
                self.tr_force = "到扇区边界"      # #9 ④：换扇区就当边界，立刻拍一拍
                self.last_snap_sector = best
            self.say(f"开始扇区 {best}（{best * 30}°）")

        ang = self.sector * 30.0
        radius = self.RADII[self.radius_i]
        left = radius - self.accum
        if left <= 2.0:
            self.sectors[self.sector]["done"] = self.accum
            self.sector = None
            if all(s["done"] > 0 or s["fail"] >= 4 for s in self.sectors):
                self.radius_i = min(len(self.RADII) - 1, self.radius_i + 1)
                self.sectors = [{"done": 0.0, "fail": 0} for _ in range(12)]
                self.say(f"12 扇区探完 → 半径扩到 {self.RADII[self.radius_i]:.0f} 格")
            return list(NOOP)

        yb = _yaw_bins(yaw, ang)
        if abs(yb) >= 2:
            act = list(NOOP)
            act[4] = 12 + yb
            return act

        # 走路安全（能不能迈这一步只看准心 + 新鲜地图）
        cell, name, dist = self._hit_cell(observation)
        rad = math.radians(ang)
        nx, nz = pos[0] - math.sin(rad), pos[2] + math.cos(rad)
        if self.map.blocked(nx, nz, self.step_no, pos):
            self.sectors[self.sector]["fail"] += 1
            self.sector = None
            self.say("下一格在地图上是水/危险 → 换方向")
            act = list(NOOP)
            act[4] = 12 + 2
            return act

        if self.walk_left <= 0:
            self.walk_left = int(min(self.SEG, left) * 8.5)
        self.walk_left -= 1
        self.accum += 1.0 / 8.5
        act = list(FORWARD)
        act[4] = 12 + yb
        return act

    # ── 感知（第 2 条 ①）────────────────────────────────────────────
    def _perceive(self, observation, first=False):
        self.last_snap_step = self.step_no      # 记下最近一次拍照的步号（卡住拍照限频用）
        pos = self._pos(observation)
        orient = self._orient(observation)
        yaw = float(orient.get("yaw", 0.0))
        head = ("**你是《我的世界》的玩家，正在游玩 1.11.2 版本的 Minecraft，你现在扮演的就是游戏里的这个人物。**\n"
                "你在 Minecraft 里观察环境。**只回字段，不要给动作**。\n"
                f"你位置 x={pos[0]:.1f} y={pos[1]:.1f} z={pos[2]:.1f}，"
                f"朝向 {yaw:.0f}° 俯仰 {float(orient.get('pitch', 0.0)):.0f}°。\n")
        if first:
            head += "这是开局扫视的 16 条读数（方向+坐标，绝对方位）：\n" + self._init_digest() + "\n"
        prompt = head + (
            "字段清单（看不见就填 未知）：\n"
            f"  地形：<{'/'.join(TERRAINS)}>\n"
            f"  群系：<{'/'.join(BIOMES)}>\n"
            f"  水：<{'/'.join(WATERS)}>\n"
            f"  危险：<{'/'.join(DANGERS)}>\n"
            "  树：有/无\n"
            "  交界：有/无（有则给两个群系名与方位）\n"
            "每项可带：水平(-1~+1)、上下(上/中/下)、远近(近/中/远)、规模(窄/中/宽)\n"
            "  远近的定义（[我] 2026-11-29 定）：\n"
            "    近 = 树干/树叶占画面 **≥40%**；中 = 明显看得到但没占满；远 = 只是画面里一个小影子\n"
            '输出 JSON，例如 {"地形":"平地","水平":0,"远近":"中","群系":"森林","树":"有",'
            '"水":"未知","危险":"未知","交界":"无"}\n')
        raw = self._call(prompt, observation.get("image_jpeg_base64"))
        data = self._parse_json(raw)
        if not data:
            self.say("感知无有效返回")
            return
        # 换算入图（绝对方位）
        hpos = data.get("水平")
        try:
            hpos = float(hpos)
        except (TypeError, ValueError):
            hpos = 0.0
        yaw_abs = (yaw + hpos * 35.0) % 360.0
        band = {"近": (5.0, 12.0), "中": (12.0, 28.0), "远": (28.0, 60.0)}.get(
            str(data.get("远近") or "中"), (12.0, 28.0))
        span = {"窄": 10.0, "中": 20.0, "宽": 35.0}.get(str(data.get("规模") or "中"), 20.0)

        terrain = str(data.get("地形") or "未知")
        if terrain in ("悬崖", "峭壁", "裂谷"):
            self.map.note_danger(pos[0] - math.sin(math.radians(yaw_abs)) * band[0],
                                 pos[2] + math.cos(math.radians(yaw_abs)) * band[0],
                                 terrain, self.step_no)
        if terrain in TERRAINS:
            self.last_terrain = terrain
            self.map.add_face("地形", terrain, yaw_abs, span, band, self.step_no)

        water = str(data.get("水") or "未知")
        if water in WATERS:
            self.map.note_water(pos[0] - math.sin(math.radians(yaw_abs)) * band[0],
                                pos[2] + math.cos(math.radians(yaw_abs)) * band[0],
                                water, self.step_no)
            self.map.add_face("水", water, yaw_abs, span, band, self.step_no)

        danger = str(data.get("危险") or "未知")
        if danger in DANGERS:
            self.map.note_danger(pos[0] - math.sin(math.radians(yaw_abs)) * band[0],
                                 pos[2] + math.cos(math.radians(yaw_abs)) * band[0],
                                 danger, self.step_no)
            self.map.add_face("危险", danger, yaw_abs, span, band, self.step_no)

        biome = str(data.get("群系") or "未知")
        biome_jump = False
        if biome in BIOMES:
            self.map.cell(pos[0], pos[2])["biome"] = biome
            self.map.add_face("群系", biome, yaw_abs, span, band, self.step_no)
            # #9 ⑤：群系变了 → 说明走远了，间隔复位 25 格
            #    [我] 2026-11-29：只复位间隔，**不再额外补拍一张**（刚拍的这张就是最新的）
            if self.last_biome is not None and biome != self.last_biome and not self.has_tree:
                biome_jump = True
                self.say(f"群系变了 {self.last_biome}→{biome} → 间隔复位 25 格")
            self.last_biome = biome

        if str(data.get("交界")) not in ("无", "未知", "None", ""):
            self.map.add_face("交界", str(data.get("交界"))[:12], yaw_abs, span, band, self.step_no)

        # #14（第 7 条 ⑤）：报了 水 / 坠落·岩浆 / 悬崖·峭壁·裂谷 → 下一拍对「前方一格」本地读一次
        if (water in WATERS) or (danger in DANGERS) or (terrain in ("悬崖", "峭壁", "裂谷")):
            if not self.insp_on:
                self.say(f"感知报危险（{terrain}/{water}/{danger}）→ 准备检查前方一格")
            self.insp_on = True
            self.insp_cell = None

        # 树：模型报有 → 锁这棵树（远近档用模型自己报的）
        if str(data.get("树")) == "有":
            self.map.add_face("树", "树", yaw_abs, span, band, self.step_no)
            # 第 4 条 A4：还没锁树 → 从候选里选「最近且本地能到」的一棵
            #   （锁了就不再重选，否则目标方位会被每 3 格一拍反复改写）
            if not self.has_tree:
                pick = self._pick_tree(pos)
                if pick is not None:
                    self.has_tree = True
                    self.near_locked = False    # 新锁一棵树 → 近档标记重新算
                    self.asks_this_tree = 0
                    how = ("本地能到" if pick.get("reachable")
                           else "8 格内这段挡着/判不了 → 只按远近挑，走过去再验")
                    self.say(f"选树：方位 {pick['yaw']:.0f}°、"
                             f"{pick['band'][0]:.0f}~{pick['band'][1]:.0f} 米（{how}）→ 进 W2")
            rep_band = str(data.get("远近") or "中")
            self.tree_yaw = yaw_abs            # [我] 2026-11-29：W2 里本地对准树方位用
            if rep_band == "近":
                self.near_locked = True
            if self.near_locked and rep_band != "近":
                self.say(f"近档已锁定（这次报 {rep_band}）→ 继续站定瞄准，不再回靠近流程")
            self.lock_band = "近" if self.near_locked else rep_band
        elif str(data.get("树")) in ("无",):
            self.has_tree = False
            self.near_locked = False
            self.tree_yaw = None
            self.lock_target = None
            self.lock_band = None
            self.pitch_target = 0.0        # 树没了 → 回平视（第 8 条 6）

        # 全空 streak（供自适应间隔）
        empty = all(str(data.get(k)) in ("未知", "无", "None", "") for k in ("地形", "水", "危险", "树"))
        self.empty_streak = self.empty_streak + 1 if empty else 0
        self.snap_gap = SNAP_EMPTY_2 if self.empty_streak >= 2 else (
            SNAP_EMPTY_1 if self.empty_streak == 1 else SNAP_NEAR_GRID)
        if biome_jump:                      # #9 ⑤：群系变了 → 间隔强制回 25 格
            self.snap_gap = SNAP_NEAR_GRID
            self.empty_streak = 0
        self.say(f"感知入图（间隔下次 {self.snap_gap:.0f} 格）")

    @staticmethod
    def _parse_json(text):
        if not text:
            return None
        i, j = text.find("{"), text.rfind("}")
        if i < 0 or j <= i:
            return None
        try:
            return json.loads(text[i:j + 1])
        except (ValueError, TypeError):
            return None

    # ── B：靠近 + 瞄准 ──────────────────────────────────────────────
    def _w2_step(self, observation):
        pos = self._pos(observation)
        orient = self._orient(observation)
        cell, name, dist = self._hit_cell(observation)

        # 已经执行中的动作组
        if self.group is not None:
            act = self._exec(observation)
            if act is not None:
                return act

        # ── 本地对准（[我] 2026-11-29 定：只在 W2 里做）──────────────────
        #   "朝向转到位"是确定性的事；模型实测从不选转向（537 次决策只有 1 次转向），
        #   所以它以前一路直走、从树旁边擦过去，准心一次都没打到树干。
        #   这里每拍把朝向往"感知报的树方位"转 15° 档，转到位了才去问模型。
        if self.has_tree and self.tree_yaw is not None:
            _yaw = float(orient.get("yaw", 0.0))
            _yb = _yaw_bins(_yaw, self.tree_yaw)
            if abs(_yb) >= 1:
                act = list(NOOP)
                act[4] = 12 + max(-2, min(2, _yb))
                if not getattr(self, "_align_said", False):
                    self._align_said = True
                    self.say(f"本地对准：朝向 {_yaw:.0f}° → 树方位 {self.tree_yaw:.0f}°"
                             f"（要转 {_yb * 15:+.0f}°）")
                return act
            self._align_said = False

        # 换了一棵树 → 否决计数清零（第 5 条 B7）
        if self.veto_tree != self.lock_target:
            self.veto_tree = self.lock_target
            self.veto_count = 0
            self.stuck_n = 0

        # 连续 STUCK_MAX 组"该挪动却没挪动" → 走不动超时，放弃这棵树（第 5 条 B7）
        if self.stuck_n >= STUCK_MAX:
            self.say(f"连续 {self.stuck_n} 组没挪动 → 走不动超时，放弃这棵树，回 A")
            self._fail_sector()
            self.stuck_n = 0
            self.veto_count = 0
            self.veto_tree = None
            self.near_locked = False
            self.has_tree = False
            self.lock_target = None
            self.lock_band = None
            return list(NOOP)

        # 同一棵树否决 ≥VETO_MAX 次 → 放弃这棵树，回 A（失败记到该扇区）
        if self.veto_count >= VETO_MAX:
            self.say(f"同一棵树否决 {self.veto_count} 次 → 放弃这棵树，回 A")
            self._fail_sector()
            self.veto_count = 0
            self.veto_tree = None
            self.near_locked = False
            self.has_tree = False
            self.lock_target = None
            self.lock_band = None
            return list(NOOP)

        # 询问次数上限 → 放弃这棵树
        if self.asks_this_tree >= ASK_PER_TREE or not self._ok_call():
            self.say("询问次数/预算超限 → 放弃这棵树，回 A")
            self.near_locked = False
            self.has_tree = False
            self.lock_target = None
            self.lock_band = None
            return list(NOOP)

        idx = self._decide(observation)
        self.asks_this_tree += 1
        self._start_group(idx, observation)
        self.say(f"W2 模型选 {idx}({GROUPS.get(idx, '?')})")
        act = self._exec(observation)
        return act if act is not None else list(NOOP)

    def _decide(self, observation):
        pos = self._pos(observation)
        orient = self._orient(observation)
        cell, name, dist = self._hit_cell(observation)
        near = self._is_near()
        # 被挡住警告（[我] 2026-11-29；本地探针实测：不加=100% 选 0，加了=100% 选 3）
        #   条件改成"**本地已经确认至少一组移动没走成**"（stuck_n≥1），比只看上一组更稳：
        #   上一组可能是转向/回平视，那时 last_shift 不是移动组，警告就发不出来（run93 就是没发出来）
        stuck_warn = ""
        if self.stuck_n >= 1:
            sh = self.last_shift or {"name": "移动", "d": 0.0}
            stuck_warn = (
                f"**⚠ 你被挡住了**：你最近连续 {self.stuck_n} 组「前进」几乎没挪动"
                f"（上一组「{sh['name']}」水平 {sh['d']:.2f} 格）。这一拍**不要再选 0**："
                "前面是一格高的台阶就选 3（前进+跳）翻过去；确定是两格高的墙就选 4~9 转向绕开。\n")
        lines = [
            "**你是《我的世界》的玩家，正在游玩 1.11.2 版本的 Minecraft，你现在扮演的就是游戏里的这个人物。**",
        ]
        if stuck_warn:
            lines.append(stuck_warn.rstrip())
            self.say(f"提示词加了『你被挡住了』警告（连续 {self.stuck_n} 组没走动）")
        if self.corner_note:
            lines.append(self.corner_note)    # [我] 2026-11-29：卡住后退时带给模型的提示（用一次就清）
            self.corner_note = None
        lines += [
            "你在游戏里靠近一棵树。**只输出一个 JSON**：{\"id\": 数字}",
            f"位置 x={pos[0]:.1f} y={pos[1]:.1f} z={pos[2]:.1f}，"
            f"朝向 {float(orient.get('yaw', 0)):.0f}°，俯仰 {float(orient.get('pitch', 0)):.0f}°；",
            f"准心命中 {name}" + (f" @ {float(dist):.2f} 米" if dist is not None else "") + "；",
            (f"上一步 = {self.last_shift['name']} → 水平 {self.last_shift['d']:.2f} 格，"
             f"y 变化 {self.last_shift['dy']:+.2f} 格；") if self.last_shift else "上一步 = 还没执行过动作组；",
            f"距离档：{'近（可以站定瞄准树干）' if near else '远/中（先靠近）'}",
        ]
        if self.veto_note:
            lines.append(self.veto_note)      # 第 5 条 B7：把干净方向告诉模型（用一次就清）
            self.veto_note = None
        if self.chop_done:
            # #18（[我] 2026-11-29）：已砍完的树一直累积着告诉模型，用完了也不清
            lines.append("**已经砍掉的树**（这些列的树干已经没了；画面里只剩零散树叶，那不是新树）："
                         + "、".join(f"({x},{z})" for x, z in self.chop_done))
        lines += [
            "**游戏常识（Minecraft 1.11.2）**：",
            "  · **一格高的障碍（台阶/土块/石头）人物不会自己跨上去**，会一直顶住走不动；"
            "必须用 3 号「前进+跳」才上得去；",
            "  · 两格高的墙跳不上去，只能换方向绕；",
            "  · 跳跃要站在地上才有用，空中的水平速度很弱。",
        ]
        if near:
            lines += [
                "**规则（近档：树干/树叶已占画面 ≥40%，你已经在树边）**：",
                "  · **站定**：只移动视角、不移动位置（不要选 0 前进 / 1 左移 / 2 右移；"
                "3 号「前进+跳」只在翻一格台阶时用，见下）；",
                "  · 用准心去瞄准树干（4~9 转向、10 抬头 / 11 低头、12 回平视）；",
                "  · 一旦准心脱离树干，就站定、只调视角把准心瞄回树干；",
                "  · **唯一的例外**：准心已经命中树干、但距离读数 **> 2.5 米** → 可以用 0 号靠近树干；",
                "  · 树干在画面边缘、且被树叶挡住 → 先用 13 号把挡住的那片树叶破掉，再瞄树干；",
                "  · 走不动且前方是**一格高**的台阶 → 允许用 3 号「前进+跳」翻过去（两格高的墙不行）；",
                "  · 贴着实心方块挡住（两格墙/树干）且走不动 → 允许用 14「后退一格」退开再瞄；",
                "  · 准心命中树干且距离 ≤ 2.5 米时，本地会自动交给砍树，你不用再选动作。",
            ]
        else:
            lines += [
                "**规则（远/中档：先靠近）**：",
                "  · 用调整视角 + 移动动作靠近树；",
                "  · **走不动了**（看上一步：水平 0.00 格）且前方是**一格高**的台阶/土块/石头"
                " → 用 3 号「前进+跳」翻过去（跳跃能上 1 格，上不了 2 格）；",
                "  · 前方是**两格高**的墙、或准心贴的是树干/树叶 → 别跳；先选 14「后退一格」，"
                "再用 4~9 转向换个方向靠近；",
                "  · 抬头/低头（10/11）只有画面地形是上坡/下坡时才用；",
                "  · 瞄准被树叶挡住时，才允许用 13 号破坏该树叶。",
            ]
        if self.hist:
            lines.append("**你上两步的行为与结果**：")
            lines += [f"  · {h}" for h in self.hist]
        dg = self.map.digest(self.step_no)
        if dg:
            lines.append("**附近地图**：\n" + dg)
        av = self.map.avoid_list(pos[0], pos[2], self.step_no)
        if av:
            lines.append("**本次必须避开的坐标**（离你由近到远）：")
            lines += [f"  · ({x},{z}) {what}　{d:.1f} 格" for d, x, z, what in av]
        else:
            lines.append("**本次必须避开的坐标**：暂无（8 格内没有标过的水/坠落/两格墙）")
        lines.append("**附近 11×11 地图**（. 未探 / o 走过 / w 水 / # 危险）：\n" + self.map.grid11(pos[0], pos[2]))
        lines.append("可选动作组：" + "；".join(f"{k} {v}" for k, v in GROUPS.items()))
        return self._parse_id(self._call("\n".join(lines), observation.get("image_jpeg_base64")))

    @staticmethod
    def _parse_id(text):
        if not text:
            return 0
        i = text.find('"id"')
        if i < 0:
            return 0
        j = text.find(":", i)
        k = j + 1
        num = ""
        while k < len(text) and (text[k].isdigit() or text[k] == "-"):
            num += text[k]
            k += 1
        try:
            return int(num)
        except ValueError:
            return 0

    def _start_group(self, idx, observation):
        self.grp_from = self._pos(observation)  # 存起点：这一组的位移从这里算
        # 第 5 条 B1：连“当时看到什么”一起记下来（这一组结束时要用）
        _c0, _n0, _d0 = self._hit_cell(observation)
        _o0 = self._orient(observation)
        _p0 = self.grp_from
        self.grp_seen = {
            "x": _p0[0], "z": _p0[2],
            "yaw": float(_o0.get("yaw", 0.0)), "pitch": float(_o0.get("pitch", 0.0)),
            "name": _n0, "dist": _d0,
            "band": "近" if self._is_near() else "远/中",
            "terrain": self.last_terrain,
        }
        if idx not in GROUPS:
            idx = 0
        # 自动跳跃（[我] 2026-11-29 定）：
        #   auto_jump 打开（连续 3 拍移动没挪动）时，**除非准心正指着"身前一列上面那一格"**
        #   （= 贴脸的两格墙/树干，跳也上不去），其余一律把前进/左/右 发成 3 号「前进+跳」。
        #   为什么不用"准心打空"当判据：真机实测 3174 个卡死拍里只有 6 拍是打空，
        #   绝大多数是"一格台阶被射线越过、打到 3.3 米外的坡面"（grass_block 2095 拍）。
        if idx in (0, 1, 2) and self.auto_jump:
            _pos = self._pos(observation)
            _yaw = float(self._orient(observation).get("yaw", 0.0))
            _rad = math.radians(_yaw)
            _fx = int(math.floor(_pos[0] - math.sin(_rad)))
            _fy = int(math.floor(_pos[1])) + 1          # 身前那一列的"上面那一格"（头部层）
            _fz = int(math.floor(_pos[2] + math.cos(_rad)))
            _c, _n, _d = self._hit_cell(observation)
            if not (_c is not None and tuple(_c) == (_fx, _fy, _fz)):
                self.say(f"自动跳跃生效：{GROUPS[idx]} → 前进+跳（准心不在身前头部那格）")
                idx = 3
        if idx == 13 and not (self._is_near() and self._hit(observation).get("block_name") in LEAVES):
            idx = 0
        self.group = idx
        self.group_steps = 0
        orient = self._orient(observation)
        yaw = float(orient.get("yaw", 0.0))
        if idx in (0, 1, 2, 3, 14):
            self.walk_n = 9
            # 否决：要迈的那一格（14 号后退则看身后那格）是水/危险 → 换成"原地转向"
            pos = self._pos(observation)
            rad = math.radians(yaw)
            if idx == 14:
                nx, nz = pos[0] + math.sin(rad), pos[2] - math.cos(rad)
            else:
                nx, nz = pos[0] - math.sin(rad), pos[2] + math.cos(rad)
            if self.map.blocked(nx, nz, self.step_no, pos):
                self.veto_count += 1
                # 第 5 条 B7：算一遍 左/前/右 哪个方向的落点格是干净的，留给下一次决策
                clean = []
                for label, dyaw in (("前", 0.0), ("左", -90.0), ("右", 90.0)):
                    rad2 = math.radians(yaw + dyaw)
                    tx, tz = pos[0] - math.sin(rad2), pos[2] + math.cos(rad2)
                    if not self.map.blocked(tx, tz, self.step_no, pos):
                        clean.append(label)
                self.veto_note = (
                    f"**刚才那条路被否掉**：前方一格 ({int(math.floor(nx))},{int(math.floor(nz))}) "
                    f"在地图上是水/危险，这次前进被拦下了。"
                    f"干净方向 = {('、'.join(clean)) if clean else '三个方向都标过危险（先转向换个视角再看）'}"
                )
                self.say(f"落点在地图上是水/危险 → 否掉这次移动"
                         f"（这棵树第 {self.veto_count} 次否决；干净方向 {'、'.join(clean) or '无'}）")
                self.group = 5
                self.turn_left = 30.0          # 真要转起来（以前只改了组号、没设转多少度）
        elif idx in (4, 5, 6, 7, 8, 9):
            self.turn_left = {4: -30.0, 5: 30.0, 6: -90.0, 7: 90.0, 8: -15.0, 9: 15.0}[idx]
        elif idx in (10, 11, 12):
            cur = float(orient.get("pitch", 0.0))
            if idx in (10, 11) and not self._is_near() and self.last_terrain not in ("上坡", "下坡"):
                # 第 8 条 4：只有画面地形是上坡/下坡才允许抬头/低头，否则改回平视
                # 第 8 条 3：**近档（瞄准阶段）不约束**，抬头低头自由用（[我] 2026-11-29 指正）
                self.say(f"最近地形是 {self.last_terrain} → 不允许抬头/低头，改回平视")
                idx = 12
                self.group = 12
            self.pitch_target = 0.0 if idx == 12 else cur + (15.0 if idx == 10 else -15.0)

    def _exec(self, observation):
        g = self.group
        if g is None:
            return None
        act = list(NOOP)
        pos = self._pos(observation)
        orient = self._orient(observation)

        if g in (0, 1, 2, 3, 14):
            if self.walk_n <= 0:
                self._finish("走完", observation)
                return None
            self.walk_n -= 1
            self.group_steps += 1
            if g == 0:
                act[0] = 1
            elif g == 1:
                act[1] = 1
            elif g == 2:
                act[1] = 2
            elif g == 14:
                act[0] = 2                       # 后退一格
            else:
                act[0] = 1
                act[2] = 1
            return act

        if g in (4, 5, 6, 7, 8, 9):
            if abs(self.turn_left) < 1.0:
                self._finish("转完", observation)
                return None
            step = max(-2, min(2, int(round(self.turn_left / TURN_BIN)) or
                               (1 if self.turn_left > 0 else -1)))
            act[4] = 12 + step
            self.turn_left -= step * TURN_BIN
            return act

        if g in (10, 11, 12):
            pb = self._pitch_act(observation, self.pitch_target if self.pitch_target is not None else 0.0)
            if pb == 12:
                self._finish("视角到位", observation)
                return None
            act[3] = pb
            return act

        if g == 13:
            cell, name, _ = self._hit_cell(observation)
            if name in LEAVES and cell is not None:
                act[5] = 3
                self.group_steps += 1
                if self.group_steps > 20:
                    self._finish("破完树叶", observation)
                return act
            self._finish("树叶不在了", observation)
            return None
        self._finish("未知组", observation)
        return None

    def _finish(self, result, observation=None):
        if self.group is not None:
            name = GROUPS.get(self.group, "?")
            shift = ""
            if observation is not None and self.grp_from is not None:
                p = self._pos(observation)
                d = math.hypot(p[0] - self.grp_from[0], p[2] - self.grp_from[2])
                dy = p[1] - self.grp_from[1]
                self.last_shift = {"name": name, "d": d, "dy": dy}
                shift = f"，水平 {d:.2f} 格、y {dy:+.2f} 格"
                # 第 5 条 B7：只有"移动类"动作组才谈得上走不动；真挪动了就清零
                if self.group in (0, 1, 2, 3, 14):
                    if d < STUCK_MIN_SHIFT:
                        self.stuck_n += 1
                    else:
                        self.stuck_n = 0
            # 第 5 条 B1：一条记录里同时写「当时看到什么 + 做了什么 + 结果」
            looks = ""
            seen = self.grp_seen
            if seen:
                hit = str(seen["name"]) if seen["name"] else "无命中"
                if seen["dist"] is not None:
                    hit += f"@{float(seen['dist']):.2f} 米"
                looks = (f"当时 朝向 {seen['yaw']:.0f}°/俯仰 {seen['pitch']:.0f}°、"
                         f"准心 {hit}、距离档 {seen['band']}、地形 {seen['terrain']}、"
                         f"位置 x={seen['x']:.1f} z={seen['z']:.1f}｜")
            self.hist.append(f"{looks}行为 {name} → 结果：{result}{shift}")
            self.hist = self.hist[-2:]
        self.grp_from = None
        self.grp_seen = None
        self.group = None
        self.group_steps = 0

    # ── C：砍树 ─────────────────────────────────────────────────────
    def _start_chop(self, cell):
        self.chop_cell = tuple(cell)
        self.chop_P = tuple(cell)
        self.chop_off = 0                     # 0=当前目标就是 P 本身；之后 -1 → +1 → +2 …
        self.chop_stage = "第一块"
        self.face_try = 0
        self.chop_stall = 0
        self.chop_cut = 0
        self.chop_started = False
        self.chop_was_wood = False
        self.chop_aimed = False

    def _chop_step(self, observation):
        if self.chop_cell is None:
            return list(NOOP)                 # 保护：目标已清空就别再瞄了
        pos = self._pos(observation)
        orient = self._orient(observation)
        cell, name, dist = self._hit_cell(observation)
        dist_v = float(dist if dist is not None else 99)

        # ⓪ 上一拍是**对着目标格**在砍树干、这一拍那格没了 → 这一块砍掉了，换下一块
        #    （必须带 chop_aimed：否则"准心被挪到别处"会被误判成"砍掉了"——
        #      run100 就是这样，目标格一路飙到 y=2535、丢了 2466 步）
        if (self.chop_started and self.chop_was_wood and self.chop_aimed
                and (cell is None or tuple(cell) != tuple(self.chop_cell))):
            where = "打空" if cell is None else f"落到 {cell}"
            self.say(f"目标块 {self.chop_cell} 已砍掉（准心{where}）→ 切换下一块（当前阶段 {self.chop_stage}）")
            self.chop_cut += 1                    # #18：这棵树真砍掉了一块
            self._next_cell()
            self.face_try = 0
            self.chop_stall = 0
            return list(NOOP)

        # ① 准心正落在目标格上、是木头、且距离 ≤ REACH(3.5 米) → 砍
        #    （[我] 2026-11-29：只砍目标格；以前"看到木头就砍"会一直砍旁边那截树干）
        if (cell is not None and tuple(cell) == tuple(self.chop_cell)
                and name in WOODS and dist_v <= REACH):
            self.chop_stall = 0
            self.chop_started = True
            self.chop_was_wood = True
            self.chop_aimed = True                # 已经对准目标格了
            return list(ATTACK)

        # ①' 准心正落在目标格上、可它不是木头 → 这一格没木头
        if cell is not None and tuple(cell) == tuple(self.chop_cell):
            self.chop_aimed = False
            self._skip_or_end(f"目标格 {self.chop_cell} 不是木头（读到 {name}）")
            return list(NOOP)

        # ② 没命中 → 侧面中心当参考点对准
        fx, fy, fz = face_centers(pos, self.chop_cell)[0]
        yb, pb = _bins_to_point(pos, orient, (fx, fy, fz))
        self.chop_stall += 1
        if self.chop_stall > 60:
            self._skip_or_end("瞄不到目标方块")
            return list(NOOP)
        act = list(NOOP)
        if yb != 0 or pb != 12:
            act[3] = pb
            act[4] = 12 + yb
            return act
        return list(NOOP)

    def _next_cell(self):
        """换下一块（[我] 2026-11-29 定，P 不变）：

        顺序 = **原来 P 的下面一格 → 原来 P 的上面一格 → P 上面第二格 → 第三格 …**（一直往上）。
        下方那一格只试一次；往上的是连续递增，遇到不是木头就结束这一列。
        """
        if self.chop_off == 0:               # 刚砍掉 P 本身 → 先看 P 下面一格
            self.chop_off = -1
        elif self.chop_off == -1:            # 下方那格处理过了 → 转 P 上面一格
            self.chop_off = 1
        else:                                # 已经在往上 → 继续往上
            self.chop_off += 1
        self._set_chop_target()

    def _set_chop_target(self):
        px, py, pz = self.chop_P
        self.chop_cell = (px, py + self.chop_off, pz)
        self.chop_started = False             # 换了新目标 → 要重新瞄到才能算“开砍”
        self.chop_was_wood = False
        self.chop_aimed = False
        self.chop_stage = ("下方" if self.chop_off < 0
                           else ("上方" if self.chop_off == 1
                                 else f"上方+{self.chop_off - 1}"))

    def _skip_or_end(self, reason):
        """这一格不是木头 / 瞄不到：下方那格就跳到上方；已经在往上就直接结束这一列。"""
        if self.chop_off == -1:
            self.chop_off = 1
            self._set_chop_target()
            self.say(f"{reason} → P 下方那格没有木头，转去砍 P 上面一格 {self.chop_cell}")
        else:
            self._end_chop(reason)

    def _end_chop(self, reason):
        self.say(f"砍树模块结束：{reason}｜原木 {getattr(self, '_last_logs', '?')}")
        # #18：真砍掉过（chop_cut>0）就把这一列的树干坐标记进"已砍完的树"，**不清空、一直累积**
        if self.chop_cut > 0 and self.chop_P is not None:
            col = (int(self.chop_P[0]), int(self.chop_P[2]))
            if col not in self.chop_done:
                self.chop_done.append(col)
                self.say(f"已砍完的树 +1：树干列 {col}（累计 {len(self.chop_done)} 棵）")
        self.chop_cell = None
        self.chop_P = None
        self.chop_stage = "下方"
        self.face_try = 0
        self.chop_stall = 0
        self.near_locked = False          # 这棵树砍完 → 近档标记清掉，下一棵重新判
        # C4：复位平视（俯仰回 0）
        self._checking_pitch = 0.0
