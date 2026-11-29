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
REACH = 3.5                 # 挖的距离上限
CHOP_DIST = 2.5             # 【只改这一条】真正开砍的距离要求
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

    def note_water(self, x, z, kind=None):
        c = self.cell(x, z)
        c["water"] = min(3, c["water"] + 1)
        c["water_kind"] = kind or c["water_kind"]

    def note_danger(self, x, z, what):
        c = self.cell(x, z)
        c["danger"] = min(2, c["danger"] + 1)
        c["mark"].add(what)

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
        for f in self.faces:
            if f["kind"] == kind and f["name"] == name and abs(_wrap(f["yaw"] - yaw_abs)) <= 15.0:
                f["weight"] = min(10, f["weight"] + 2)
                f["span"] = max(f["span"] * 0.7, span)
                f["band"] = (f["band"][0] * 0.85, f["band"][1] * 0.85)
                f["step"] = now
                f["seen"] += 1
                return
        self.faces.append({"kind": kind, "name": name, "yaw": yaw_abs % 360.0,
                           "span": span, "band": band, "weight": 6,
                           "step": now, "seen": 1})

    def digest(self, now=0):
        """给模型看的地图摘要（只给新鲜的、8 格内的事实）。"""
        rows = []
        for f in self.faces[-8:]:
            if now and f["step"] and (now - f["step"]) > FRESH_STEPS:
                continue
            rows.append(f"{f['kind']}{f['name']}@{f['yaw']:.0f}°±{f['span']:.0f}°"
                        f"({f['band'][0]:.0f}~{f['band'][1]:.0f}米)")
        bad = [f"({k[0]},{k[1]})" for k, v in self.cells.items()
               if v["water"] or v["danger"] >= 1][:12]
        out = ""
        if rows:
            out += "地图面：" + "；".join(rows) + "\n"
        if bad:
            out += "已标记不可通行（水/坠落/峭壁）：" + "、".join(bad) + "\n"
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
        self.walk_left = 0
        self.lock_target = None                 # 锁定那棵树的坐标（可空：B 靠截图靠近，不需要坐标）
        self.has_tree = False                   # 是否已锁定最近的那一棵树
        self.lock_band = None                   # 模型报的远近（近/中/远）

        self.init_i = 0
        self.init_base = None
        self.init_readings = []

        # 快照调度
        self.odo = 0.0
        self.snap_gap = SNAP_NEAR_GRID
        self.empty_streak = 0

        # B
        self.group = None
        self.group_steps = 0
        self.walk_n = 0
        self.last_terrain = "未知"
        self.turn_left = 0.0
        self.pitch_target = None
        self.hist = []
        self.asks_this_tree = 0

        # C
        self.chop_cell = None
        self.chop_P = None
        self.chop_stage = "下方"
        self.face_try = 0
        self.chop_stall = 0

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
            self.odo += math.hypot(pos[0] - self.prev[0], pos[2] - self.prev[1])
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

        # ⑤ 快照调度：走够间隔就跑一次感知
        #    B3：**靠近树期间每 3 格就感知一拍**（第 1 条），这样"远近档"会被反复刷新，
        #        才能真正做到"反复靠近直到模型判近"
        gap = 3.0 if self.has_tree else self.snap_gap
        if self.odo >= gap:
            self.odo = 0.0
            self._perceive(observation)
            return list(NOOP)

        # ⑥ 命中判定：水 → 记水；木头且近 → 启动 C
        cell, name, dist = self._hit_cell(observation)
        if name and "water" in str(name):
            self.map.note_water(pos[0] - math.sin(math.radians(float(orient.get("yaw", 0.0)))),
                                pos[2] + math.cos(math.radians(float(orient.get("yaw", 0.0)))),
                                str(name))

        if cell is not None and name in WOODS:
            dist_v = float(dist if dist is not None else 99)
            if self._is_near() or dist_v <= REACH:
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
                self.sectors = [{"done": 0.0, "fail": 0} for _ in range(12)]
                best = 0
            self.sector = best
            self.accum = 0.0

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
        pos = self._pos(observation)
        orient = self._orient(observation)
        yaw = float(orient.get("yaw", 0.0))
        head = ("你在 Minecraft 里观察环境。**只回字段，不要给动作**。\n"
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
                                 pos[2] + math.cos(math.radians(yaw_abs)) * band[0], terrain)
        if terrain in TERRAINS:
            self.last_terrain = terrain
            self.map.add_face("地形", terrain, yaw_abs, span, band, self.step_no)

        water = str(data.get("水") or "未知")
        if water in WATERS:
            self.map.note_water(pos[0] - math.sin(math.radians(yaw_abs)) * band[0],
                                pos[2] + math.cos(math.radians(yaw_abs)) * band[0], water)
            self.map.add_face("水", water, yaw_abs, span, band, self.step_no)

        danger = str(data.get("危险") or "未知")
        if danger in DANGERS:
            self.map.note_danger(pos[0] - math.sin(math.radians(yaw_abs)) * band[0],
                                 pos[2] + math.cos(math.radians(yaw_abs)) * band[0], danger)
            self.map.add_face("危险", danger, yaw_abs, span, band, self.step_no)

        biome = str(data.get("群系") or "未知")
        if biome in BIOMES:
            self.map.cell(pos[0], pos[2])["biome"] = biome
            self.map.add_face("群系", biome, yaw_abs, span, band, self.step_no)

        if str(data.get("交界")) not in ("无", "未知", "None", ""):
            self.map.add_face("交界", str(data.get("交界"))[:12], yaw_abs, span, band, self.step_no)

        # 树：模型报有 → 锁这棵树（远近档用模型自己报的）
        if str(data.get("树")) == "有":
            self.map.add_face("树", "树", yaw_abs, span, band, self.step_no)
            if not self.has_tree:
                self.has_tree = True
                self.asks_this_tree = 0
                self.say(f"模型报树：方位 {yaw_abs:.0f}° → 锁定这一棵，进 W2")
            self.lock_band = str(data.get("远近") or "中")
        elif str(data.get("树")) in ("无",):
            self.has_tree = False
            self.lock_target = None
            self.lock_band = None
            self.pitch_target = 0.0        # 树没了 → 回平视（第 8 条 6）

        # 全空 streak（供自适应间隔）
        empty = all(str(data.get(k)) in ("未知", "无", "None", "") for k in ("地形", "水", "危险", "树"))
        self.empty_streak = self.empty_streak + 1 if empty else 0
        self.snap_gap = SNAP_EMPTY_2 if self.empty_streak >= 2 else (
            SNAP_EMPTY_1 if self.empty_streak == 1 else SNAP_NEAR_GRID)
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

        # 询问次数上限 → 放弃这棵树
        if self.asks_this_tree >= ASK_PER_TREE or not self._ok_call():
            self.say("询问次数/预算超限 → 放弃这棵树，回 A")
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
        lines = [
            "你在 Minecraft 里靠近一棵树。**只输出一个 JSON**：{\"id\": 数字}",
            f"位置 x={pos[0]:.1f} y={pos[1]:.1f} z={pos[2]:.1f}，"
            f"朝向 {float(orient.get('yaw', 0)):.0f}°，俯仰 {float(orient.get('pitch', 0)):.0f}°；",
            f"准心命中 {name}" + (f" @ {float(dist):.2f} 米" if dist is not None else "") + "；",
            f"距离档：{'近（可以站定瞄准树干）' if near else '远/中（先靠近）'}",
            "**规则**：",
            "  · 远/中 → 用调整视角 + 移动动作靠近树；",
            "  · 近   → 站定，只用转向/抬头低头把准心瞄准树干 log；",
            "  · 抬头/低头（10/11）只有画面地形是上坡/下坡时才用；",
            "  · 瞄准被树叶挡住时，才允许用 13 号破坏该树叶。",
        ]
        if self.hist:
            lines.append("**你上两次的决策与结果**：")
            lines += [f"  · {h}" for h in self.hist]
        dg = self.map.digest(self.step_no)
        if dg:
            lines.append("**附近地图**：\n" + dg)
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
        if idx not in GROUPS:
            idx = 0
        if idx == 13 and not (self._is_near() and self._hit(observation).get("block_name") in LEAVES):
            idx = 0
        self.group = idx
        self.group_steps = 0
        orient = self._orient(observation)
        yaw = float(orient.get("yaw", 0.0))
        if idx in (0, 1, 2, 3):
            self.walk_n = 9
            # 否决：下一格是水/危险 → 换成"原地转向"
            pos = self._pos(observation)
            rad = math.radians(yaw)
            nx, nz = pos[0] - math.sin(rad), pos[2] + math.cos(rad)
            if self.map.blocked(nx, nz, self.step_no, pos):
                self.say("落点在地图上是水/危险 → 否掉这次移动")
                self.group = 5
        elif idx in (4, 5, 6, 7, 8, 9):
            self.turn_left = {4: -30.0, 5: 30.0, 6: -90.0, 7: 90.0, 8: -15.0, 9: 15.0}[idx]
        elif idx in (10, 11, 12):
            cur = float(orient.get("pitch", 0.0))
            if idx in (10, 11) and self.last_terrain not in ("上坡", "下坡"):
                # 第 8 条 4：只有画面地形是上坡/下坡才允许抬头/低头，否则改回平视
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

        if g in (0, 1, 2, 3):
            if self.walk_n <= 0:
                self._finish("走完")
                return None
            self.walk_n -= 1
            self.group_steps += 1
            if g == 0:
                act[0] = 1
            elif g == 1:
                act[1] = 1
            elif g == 2:
                act[1] = 2
            else:
                act[0] = 1
                act[2] = 1
            return act

        if g in (4, 5, 6, 7, 8, 9):
            if abs(self.turn_left) < 1.0:
                self._finish("转完")
                return None
            step = max(-2, min(2, int(round(self.turn_left / TURN_BIN)) or
                               (1 if self.turn_left > 0 else -1)))
            act[4] = 12 + step
            self.turn_left -= step * TURN_BIN
            return act

        if g in (10, 11, 12):
            pb = self._pitch_act(observation, self.pitch_target if self.pitch_target is not None else 0.0)
            if pb == 12:
                self._finish("视角到位")
                return None
            act[3] = pb
            return act

        if g == 13:
            cell, name, _ = self._hit_cell(observation)
            if name in LEAVES and cell is not None:
                act[5] = 3
                self.group_steps += 1
                if self.group_steps > 20:
                    self._finish("破完树叶")
                return act
            self._finish("树叶不在了")
            return None
        self._finish("未知组")
        return None

    def _finish(self, result):
        if self.group is not None:
            self.hist.append(f"{GROUPS.get(self.group, '?')} → {result}")
            self.hist = self.hist[-2:]
        self.group = None
        self.group_steps = 0

    # ── C：砍树 ─────────────────────────────────────────────────────
    def _start_chop(self, cell):
        self.chop_cell = tuple(cell)
        self.chop_P = tuple(cell)
        self.chop_stage = "下方"
        self.face_try = 0
        self.chop_stall = 0

    def _chop_step(self, observation):
        pos = self._pos(observation)
        orient = self._orient(observation)
        cell, name, dist = self._hit_cell(observation)
        dist_v = float(dist if dist is not None else 99)

        # ⓪ 目标块已经砍掉（同一格读数已不是木/叶）→ 切下一块：下方 → 上方 → 结束
        if cell is not None and tuple(cell) == tuple(self.chop_cell) \
                and name not in WOODS and name not in LEAVES:
            self.say(f"目标块 {self.chop_cell} 已砍掉 → 切换下一块（当前阶段 {self.chop_stage}）")
            self._next_cell()
            self.face_try = 0
            self.chop_stall = 0
            return list(NOOP)

        # ① 命中木/叶且在砍的距离内 → 砍（**不改目标**，目标只由启动/换块决定）
        if name in WOODS or name in LEAVES:
            if dist_v <= CHOP_DIST:
                self.chop_stall = 0
                return list(ATTACK)
            self.chop_stall += 1
            if self.chop_stall > 80:
                self._end_chop("走不近")
                return list(NOOP)
            act = list(NOOP)
            act[0] = 1
            return act

        # ② 没命中 → 侧面中心当参考点对准
        fx, fy, fz = face_centers(pos, self.chop_cell)[0]
        yb, pb = _bins_to_point(pos, orient, (fx, fy, fz))
        self.chop_stall += 1
        if self.chop_stall > 60:
            self._end_chop("瞄不到目标方块")
            return list(NOOP)
        act = list(NOOP)
        if yb != 0 or pb != 12:
            act[3] = pb
            act[4] = 12 + yb
            return act
        return list(NOOP)

    def _next_cell(self):
        px, py, pz = self.chop_P
        if self.chop_stage == "下方":
            self.chop_stage = "上方"
            self.chop_cell = (px, py - 1, pz)
        else:
            self._end_chop("上下链断")

    def _end_chop(self, reason):
        self.say(f"砍树模块结束：{reason}｜原木 {getattr(self, '_last_logs', '?')}")
        self.chop_cell = None
        self.chop_P = None
        self.chop_stage = "下方"
        self.face_try = 0
        self.chop_stall = 0
        # C4：复位平视（俯仰回 0）
        self._checking_pitch = 0.0
