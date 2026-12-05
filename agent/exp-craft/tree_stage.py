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
CHOP_DIST = 2.5             # 交接距离（**实际间距**，米）
CHOP_READ = CHOP_DIST + 0.3 # 准心读数阈值（读数 = 0.3 + 实际间距）—— 主入口和近档统一用这个
                            # [我] 2026-12-01：以前主入口用 2.5（读数）、近档用 2.8，差 0.003 米就死锁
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
DANGERS = ("坠落", "岩浆")

SNAP_NEAR_GRID = 25.0       # 有变化
SNAP_EMPTY_1 = 40.0         # 一次全空
SNAP_EMPTY_2 = 60.0         # 连续两次全空
FRESH_STEPS = 200           # 信息保质期
DS_PITCH = 60.0             # 下坡核查的俯角（[我] 2026-12-05：下坡时摆 60° 俯瞰坡下）
DS_ASK_MAX = 2              # "看不清"时最多换向再拍几次
DS_RECHECK_GRID = 3.0       # "水在远处" → 再走几格复查一次
FACT_RANGE = 8.0            # 精度红线：8 格内才算事实
CALL_BUDGET = 250           # 调用预算
STEP_CAP = 6000             # 步数上限（[我] 2026-12-05 定：4000 → 6000）：从开局算到这么多步还没把
                            # 原木攒齐 → 立即收手、交回老链路。以前只有调用一条闸，
                            # 161 局那种「183 次调用赖到 6000 步、一个目标都没完成」就是这么来的。
                            # 2500 的依据是"赖着不动"那批局；修好卡死/俯角互掐后 tree-46/tr12
                            # 到 2500 步正常砍到 3/6 → 按 38 步/秒、官方 3600 秒可跑 7 万步，2500 太早。
                            # 4000 → 6000 的依据：tr20 那种慢局 5767 步、5/5 能成，4000 会在还差
                            # 一两根原木时收手；真机 3600 秒 ≈ 9 万步，6000 步只占 ~200 秒，
                            # 真正的闸仍是调用预算 CALL_BUDGET。
ASK_PER_TREE = 12           # 每棵树询问上限（现在只作参考值，硬上限见下）
ASK_PER_TREE_HARD = 40      # 每棵树询问的**硬**上限（[我] 2026-12-02：24 太紧 → 40，净前进量为主）
APPROACH_MIN = 2.0          # 一次询问之间"朝树方位"至少要净前进几格（[我] 2026-12-02 定）
BUSY_ASK_MAX = 30           # 绕行/被否/脱困期间的询问另有上限（[我] 2026-12-05 定：30 次）
SIDE_BAD_TTL = 100000       # "这一格往这边不行"基本不过期（[我] 2026-12-05：记忆是对的，不该忘）
# 卡住判据（[我] 2026-11-29：不要那么频繁，要给动作组执行的时间）
CORNER_TICKS = 9            # 连续 9 拍都在发移动动作（≈ 一整组）
CORNER_DIST = 0.5           # 这 9 拍总共挪不到 0.5 格 → 判卡住
CORNER_COOL = 25            # 触发一次后冷却 25 拍，期间不再判卡住
# 自动跳跃（[我] 2026-11-29 定：跳跃改成自动过程，不再指望模型选 3 号）
#   连续 AUTOJUMP_TICKS 拍"发了移动动作却几乎没挪动" → 打开；一旦真的挪动就关掉
AUTOJUMP_TICKS = 3
# T4（[我] 2026-12-01 定）：**连着跳失败**才查 → 分清是"前方墙"还是"头顶被压"
#   ① 平视看**紧邻自己前方那一格**（眼睛那层）：是实心 → 树叶就打掉；其他就标记"走不通"再换方向绕
#      不是那格（打空 / 命中更远处的格）→ 去 ②
#   ② 抬头看**自己头顶正上方那一格**（脚底 +2）：树叶 → 打掉；其他实心 → 标记"此路不通"再绕
#      也是空的 → 说明不是这两种情况，清零、再跳几次
T4_FAIL_TRIES = 2           # **连着跳 T4_FAIL_TRIES 次都没上去** → 进 T4（[我] 2026-12-01 定）
# 贴脸树叶（[我] 2026-11-29 定）：准心是树叶且贴得很近 → 直接破掉
LEAF_FACE_DIST = 0.6        # 准心读数 = 0.3 + 实际间距；贴脸约 0.30
# [我] 2026-12-03 批准：8 → 14。依据（27 局 steps.jsonl 全扫，"真打掉"的 29 段）：
#   树叶需要 1~6 拍的有 13 段、需要 **10 拍** 的 10 段、需要 **12 拍** 的 6 段；
#   而 8 拍上限正好把 10~12 拍那 16 段全部拉黑（world-_oluzogi / world-0y2vfb1l 都是
#   (145,68,182) 打 8 拍没破 → 叶子永远挡视线 → 判摔落 → 原地卡 300~840 拍）。
#   机制：一个环境步 = 1 tick，一次攻击只推进 1 tick 的挖掘进度，
#   所以拍数 ≈ 硬度 × 1.5 ÷ 工具速度 × 20（树叶 0.2 → 6 拍；原木 2.0 → 60 拍，实测 65）。
LEAF_MAX_HITS = 14          # 同一格最多打几拍（历史最长 12，留 2 拍余量）
MINE_LOCK_MAX = 20          # 挖掘锁最多连打几拍就放手（防止锁死在打不动的方块上）
LEAF_GIVE_UP = 40           # 「挡着前进的树叶」最多打几拍（[我] 2026-12-01 定：破到它没了为止，别被拉走）
VETO_MAX = 5                # 同一棵树被否决几次就放弃（[我] 2026-11-29 定为 5，原稿写 3）
SKIP_TREE_STEPS = 400    # [我] 2026-12-05：刚放弃的树，这么多拍内不再锁
VETO_GIVE_UP = True         # 同一棵树被否决 VETO_MAX 次就放弃（[我] 2026-12-01：实验证明关掉无收益，恢复）
STUCK_MIN_SHIFT = 0.30      # 一组"移动类"动作挪不到这么多格，就算走不动（实测正常约 1.9 格）
STUCK_MAX = 3               # 连续几组走不动就放弃这棵树（[我] 2026-11-29 定）
DET_CELLS = 2               # 绕行往外走几格（[我] 2026-12-01 定：走到第 2 格才回头，且每格先核）
DET_EXTRA = 3               # 走满 DET_CELLS 后**再沿同方向走几格**才回头（[我] 2026-12-03 定：
                            #   只绕 2 格就回原方向，等于换个距离又撞同一面墙；run158 顶着土墙 900 拍）
FALL_TMP_TICKS = 3          # 判摔落后先只拦几拍（[我] 2026-12-01 定 甲：第一次不写永久地图）
FALL_BLOCK_TICKS = 200      # 同一格**第 2 次**判摔落 → 封这么久（[我] 2026-12-03 定 A：有限封，不是永久）
# ⑧ 卡住时沿原路往回退（[我] 2026-12-03 定）：只退 1 格 → 立刻又撞回去（run161 退 134 次没挪出 10 格）
RETREAT_CELLS = 5           # 往回退几格（按走过的格子数算）
RETREAT_AFTER = 3           # 同一片地方连续卡几次才回头（[我] 2026-12-03 定：第一次还是老办法）
RETREAT_MAX_TICKS = 30      # 退路最多花几拍，超了就先放弃、交给换方向
TRAIL_MAX = 24              # 记最近走过的多少格
INSP_SHIFT_MAX = 2          # 危险检查在"窄缝"里最多往前挪几拍换站位（[我] 2026-12-02 定）
INSP_TURN_MAX = 4           # 危险检查前最多花几拍转到轴向（[我] 2026-12-02 定）
CENTER_TOL = 0.25           # 起跳前离本格中心多远以内算"站正了"（[我] 2026-12-02 定）
BUSY_WAIT_MAX = 15          # 手上忙着调整时，最多推迟几拍再发起询问（[我] 2026-12-02 定）
# ① 感知不再重问（[我] 2026-12-03 批准）：一次感知只问一遍。
#   依据 run134：83 次感知里夹了 117 次重问，全是"人没挪动、画面没变"的同一张图。
SNAP_MOVE_MIN = 1.0         # ② 人还在原地（挪不到这么多格）→ 换扇区也不拍照（[我] 2026-12-03 批准）
SECTOR_MOVE_MIN = 1.0       # ③ 同一扇区里挪不到这么多格 → 先本地后退一格，不记扇区失败（[我] 2026-12-03 批准）
SECTOR_STUCK_MAX = 3        # ③ 连续这么多次"原地"才放行换扇区
# ④ 卡住后往哪边绕：交模型看画面裁决（[我] 2026-12-03 定）
#   只让它"往亮的方向、往户外走"，不给准心读数、不给左右两格的事实 —— 避免往矿洞里拐。
SIDE_PROMPT = (
    "你现在被挡住了，往前走不过去。\n"
    "看画面判断：**往亮的方向走、往户外走**（别往黑的地方、别往洞里钻）。\n"
    "只回一个字：左 或 右。\n"
    "（左 = 向你的左手边绕开；右 = 向你的右手边绕开）\n")
# ⑤ 复核（[我] 2026-12-03 定）：同一格被否决到第几次就撤掉"永久封"、强制重新低头核一次。
#   现在核对过的格子步号写 0 = 永久有效，一条误判就永远封着；run151 被一片"水/危险"
#   把前方和左右同时封死，原地循环 106 次。
VETO_RECHECK = 3
# ⑧ 在水里（[我] 2026-12-05 定）：水里就把「前进」换成「前进+跳」；
#   到点还上不了岸就不再替换了，随缘（不弃树、不再问模型）。
WATER_SWIM_MAX = 90         # 自己「前进+跳」游几拍（[我] 定 90 拍）
WATER_HOLD = 10             # 低头 90° 判完"人在水里"的结果保持几拍再复查
WATER_SWIM_GIVEUP = 90      # 最多替换这么多拍；到点还没上岸就随缘（[我] 2026-12-05）
WATER_DIR_PROMPT = (
    "你正泡在水里，想游到岸上（陆地）。\n"
    "看画面：岸在哪个方向？只回一个字：左 / 右 / 前 / 后。\n"
    "四面都是水就回：无。\n")
WATER_BLOCK_PROMPT = (
    "你正泡在水里想游上岸，但游不动。\n"
    "看画面：挡住你的是什么？只回一个词：\n"
    "  树叶  —— 前面是树叶/树冠挡住\n"
    "  高岸  —— 前面是比水面高的陆地/土坡，跳不上去\n"
    "  都不是\n")
# ⑦ 砍完一棵树后本地扭头扫一圈找近树（[我] 2026-12-03 定）
SWEEP_READ = 8.3            # 扫一圈时，准心读数 ≤ 这个值（= 间距 8 米）才认这棵
PERCEIVE_ASK_MAX = 2        # 感知最多问几遍（[我] 2026-12-03 定：一次重问保底）
# ⑥ 锁树后感知报"无树"要连续几次才解锁（[我] 2026-12-03 定：一次不算数）
TREE_MISS_MAX = 3
PICK_MAX_TICKS = 150        # 砍完去捡掉落物最多花几拍（[我] 2026-12-05：60 → 150，
                            #   因为"走到列中 + 绕周围 8 格（每格走1格+停3拍）"要 100 拍以上，
                            #   60 拍会把绕圈截断 —— tree58 三棵树 12 块只收回 6 根）
# ②「前方那一列」（[我] 2026-12-01 定）：斜 45° 时 floor(x−sin)/floor(z+cos) 会落到
#   "对角相接"的格，不是**沿轴向那一列**。改成看前向向量哪个分量大、只挪那一个轴的 ±1 格。
#   FRONT_AXIAL = False → 全部退回旧写法（一个开关整体回滚）。
FRONT_AXIAL = True


def front_cell(pos, yaw):
    """「前方那一列」的格坐标 (fx, fz)。

    FRONT_AXIAL：脸基本朝 ±x 就挪 x 一格、z 留自己那格；朝 ±z 就挪 z 一格、x 不动。
    这样斜着看 45° 也不会算成对角那一格（旧写法是直接投 1 格斜向量再取整）。
    """
    rad = math.radians(float(yaw))
    dx, dz = -math.sin(rad), math.cos(rad)      # 前向单位向量（x / z 分量）
    if FRONT_AXIAL:
        if abs(dx) >= abs(dz):                  # 主轴 = x
            dx, dz = (1.0 if dx > 0 else -1.0), 0.0
        else:                                   # 主轴 = z
            dx, dz = 0.0, (1.0 if dz > 0 else -1.0)
    return (int(math.floor(float(pos[0]) + dx)), int(math.floor(float(pos[2]) + dz)))


def _wrap(deg):
    return (float(deg) + 540.0) % 360.0 - 180.0


def _nearest_axis(yaw):
    """离这个朝向最近的轴向（0/90/180/270）。"""
    return float((int(round((float(yaw) % 360.0) / 90.0)) * 90) % 360)


def _axial_detour(base_ang):
    """绕行两侧的**轴向**方向（[我] 2026-12-01 定：体素里纠正走正轴，不走 30°/60° 斜向）。

    取离 base_ang 最近的两条轴（0/90/180/270）：delta<0 那条算「左」、delta>0 那条算「右」；
    base_ang 正好压在轴上时跳过它自己，取左右 90°。返回 [("左", 角), ("右", 角)]。
    """
    left = right = None
    dl = dr = 1e9
    for i in range(4):
        a = float(i * 90)
        dd = _wrap(a - float(base_ang))
        if abs(dd) < 1e-6:
            continue                      # 这个方向就是"正前面"，不算绕行
        if dd < 0 and -dd < dl:
            dl, left = -dd, a
        elif dd > 0 and dd < dr:
            dr, right = dd, a
    return [("左", left), ("右", right)]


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
                                      "mark": set(), "step": 0, "tmp": 0})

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

        [我] 2026-11-29（甲）：**只有危险检查低头核对过的格子（带「验」）才允许否决**；
        感知猜出来的水/坠落只做方向降权（`suspect()`）和"避开"提示，绝不封路。
        精度红线（第 1 条）：8 格内才算事实；过期（200 步）降级为待复核。
        """
        c = self.cells.get((int(math.floor(x)), int(math.floor(z))))
        if not c:
            return False
        # [我] 2026-12-01 定（甲）：「判摔落」的**临时**拦截：只拦 FALL_TMP_TICKS 拍，
        #   到期自动失效、不写永久地图（同一格被连判两次才会走下面的永久封）。
        _tmp = c.get("tmp") or 0
        if _tmp and (not now or now <= _tmp):
            if pos is not None:
                if math.hypot(float(x) - float(pos[0]), float(z) - float(pos[2])) > FACT_RANGE:
                    return False
            return True
        if "验" not in c["mark"]:
            return False        # 猜出来的 → 不封路
        if pos is not None:
            if math.hypot(float(x) - float(pos[0]), float(z) - float(pos[2])) > FACT_RANGE:
                return False    # 8 格外：只是大概，不封路
        if now and c["step"] and (now - c["step"]) > FRESH_STEPS:
            return False        # 过期信息不作数（降级为待复核）
        # [我] 2026-12-01 定：**核对过的水照样封路**（没核对过的猜水只降权，上面已经挡掉了）。
        #   树在**水对岸**另外由选树的 `water_between` 否决。
        return bool(c["water"] or c["danger"] >= 1)

    def suspect(self, x, z, now=0):
        """感知猜出来的（没核对过的）水/危险 → 只用来**方向降权**，不拦人。"""
        c = self.cells.get((int(math.floor(x)), int(math.floor(z))))
        if not c or "验" in c["mark"]:
            return False
        if now and c["step"] and (now - c["step"]) > FRESH_STEPS:
            return False
        return bool(c["water"] or c["danger"] >= 1)

    def water_between(self, x, z, now=0):
        """这一段**有水**（猜的也算）或**核对过的坠落** → 树在水对岸 / 过不去。"""
        c = self.cells.get((int(math.floor(x)), int(math.floor(z))))
        if not c:
            return False
        if now and c["step"] and (now - c["step"]) > FRESH_STEPS:
            return False
        if c["water"]:
            return True
        return c["danger"] >= 1 and "验" in c["mark"]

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
    # [我] 2026-12-05 定：捡掉落物时**把树干列周围 8 格都走一遍**（中心 → 正四向 → 四个斜角）
    PICK_RING = ((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1),
                 (1, 1), (-1, 1), (-1, -1), (1, -1))

    def __init__(self, ask, log_count, say=None):
        self.ask = ask
        self.log_count = log_count
        self.say = say or (lambda m: None)

        self.map = WorldMap()
        self.step_no = 0
        self.prev = None
        self._water_said = None                 # 准心撞水时只报一次（同一格不刷屏）
        self.fall_n = {}                        # 每格被判摔落几次（甲：第 2 次才永久封）
        self.leaf_blk_cell = None               # 正在破的"挡路树叶"
        self.leaf_target = None                 # [我] 2026-12-05：破叶期间锁死的那一片（打不完不换）
        self.leaf_n = 0
        self.leaf_blk_n = 0
        self._cen_said = None                   # 起跳前回中心只报一次
        self.busy_wait = 0                      # 手忙时推迟了几次询问（[我] 2026-12-02 定）
        self.pick_col = None                    # 砍完要去捡掉落物的树干列（[我] 2026-12-02 定）
        self.pick_before = 0                    # 捡之前背包里几根原木
        self.pick_n = 0                         # 捡了几拍
        self.calls = 0

        # A
        self.sectors = [{"done": 0.0, "fail": 0} for _ in range(12)]
        self.radius_i = 0
        self.sector = None
        self.accum = 0.0
        self.last_snap_sector = None            # 上一次为"扇区边界"拍过照的扇区（同扇区不重复拍）
        self.walk_left = 0
        self.a_veto_run = 0                     # A：连续几拍被"核对过的格子"否决（≥3 才记 1 次扇区失败）
        self.lock_target = None                 # 锁定那棵树的坐标（可空：B 靠截图靠近，不需要坐标）
        # [我] 2026-12-05 定：**刚放弃的树不许马上又锁上** —— 弃树时记下树干列和方位，
        #   SKIP_TREE_STEPS 拍内同一列（±1）或同方位（±20°）不再锁。
        self.skip_trees = []

        self.has_tree = False                   # 是否已锁定最近的那一棵树
        self.lock_band = None                   # 模型报的远近（近/中/远）
        self.near_ok = False                    # 真的"到了树跟前"（[我] 2026-12-01：准心在树干上且 ≤2.5 米）
        self.tree_updown = None                 # 模型报的"树干高低"（上/中/下），近档本地校准用
        self.tree_yaw = None                    # 模型报的"树方位"（绝对方位；W2 里本地对准用）
        self.near_locked = False                # 第一次判“近”之后就一直停在瞄准模式（[我] 2026-11-29 定）

        self.init_i = 0
        self.init_base = None
        self.init_readings = []
        self.sweep_mode = False                 # ⑦ 正在"砍完扫一圈"
        self.sweep_pending = False              # ⑦ 砍完一棵，下一拍开始扫

        # 快照调度
        self.odo = 0.0
        self.snap_gap = SNAP_NEAR_GRID
        self.empty_streak = 0

        self.desc_base_y = None                 # 本地"每掉一格查一次"的基准高度（[我] 2026-12-05）
        # 下坡核查（[我] 2026-12-05）：感知报「下坡」→ 摆 60° 俯瞰坡下、问模型有没有水/坑
        self.ds_pending = False
        self.ds_stage = None                    # None / AIM / ASK
        self.ds_ask_n = 0
        self.ds_recheck_left = None             # 还剩几格要复查（水在远处时用）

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
        self.last_snap_pos = None               # 上一次拍照时站的位置（②"原地不拍"用）
        self.sector_pos = None                  # 进入当前扇区时站的位置（③"走不动不数扇区"用）
        self.sector_stuck = 0                   # 当前扇区连续几次"没挪动就想记失败"
        self.side_want = None                   # ④ 模型裁决的绕行边（"左"/"右"/None）
        self.side_pending = False               # ④ 卡住后退完，下一拍去问模型
        self.side_memo = {}                     # ④ 同一格只问一次：(x,z) → "左"/"右"
        # [我] 2026-12-03 批准：**按格记住「这一边试过不行」** —— 绕行挑边时先扣掉。
        #   以前 a_det_bad / b_det_bad 会在好几个分支被清空，于是在同一格
        #   「撞左边 → 忘了 → 又撞左边」循环（world-u2rgvncd 卡 300 拍）。
        #   这份记忆按格存，人挪到别的格就自然不再参与，不需要清。
        self.side_bad_memo = {}                 # (x,z) → {"左","右",…}
        self.tree_miss_n = 0                    # ⑥ 锁着树时，感知连续几次没报出树
        self.veto_n = {}                        # ⑤ 每格被否决了几次（到 VETO_RECHECK 就复核）
        self.trail = []                         # ⑧ 最近走过的格子（卡住时按它往回退）
        self.water_look = 0                     # [我] 2026-12-05：站进水里后「低头 90° 查脚下」做到第几步
        self.retreat_left = 0                   # ⑧ 退路模式还剩几拍
        self.retreat_to = None                  # ⑧ 退到哪一格
        self.stuck_at = None                    # ⑧ 上次卡住的位置（判"同一片地方反复卡"）
        self.stuck_same = 0                     # ⑧ 同一片地方连续卡了几次
        # A 的绕行（[我] 2026-12-01 定，改轴向）：被核对过的格子挡住 → 转到最近的轴，
        #   往外走 DET_CELLS 格（每格先低头核），走满才回原方向
        self.a_det_ang = None                   # 绕行方向（轴向角；None = 没在绕）
        self.a_det_side = None                  # 往哪一侧偏（左/右）
        self.a_det_bad = set()                  # 这一轮已经核过不行的侧
        self.a_det_asked = False                # 是否已经触发过"核那一格"
        self.a_det_need = 0                     # 还要往外走几格
        self.a_det_ext = False                  # 走满 DET_CELLS 后有没有延长过一次（[我] 2026-12-03）
        # B 的绕行（[我] 2026-12-01 定，改轴向）：同样"转到最近的轴 → 每格先核 → 走满 DET_CELLS 格"
        self.b_det_ang = None
        self.b_det_base = None
        self.b_det_side = None
        self.b_det_bad = set()
        self.b_det_asked = False
        self.b_det_need = 0
        self.b_det_ext = False                  # 同 A：走满 DET_CELLS 后有没有延长过一次

        # B
        self.group = None
        self.group_steps = 0
        self.walk_n = 0
        self.last_terrain = "未知"
        self.turn_left = 0.0
        self.pitch_target = None
        self.hist = []
        self.asks_this_tree = 0
        self.approach_bad = 0                   # 连续几次询问"净前进 < 2 格"（[我] 2026-12-02 定）
        self.last_ask_pos = None                # 上一次询问时的位置（算净前进量用）
        self.grp_from = None                    # 动作组起点坐标（算“上一步位移”用）
        self.grp_seen = None                    # 动作组开始那一刻看到的情况（第 5 条 B1）
        self.last_shift = None                  # 上一组动作的实际位移（第 5 条 B1）
        self.veto_count = 0                     # 这一棵树被否决了几次（第 5 条 B7）
        self.veto_tree = None                   # 上面这个计数属于哪一棵树
        self.veto_note = None                   # 否决后要给模型看的“干净方向”（第 5 条 B7）
        self.stuck_n = 0                        # 连续几组“该挪动却没挪动”（第 5 条 B7）

        # #14 危险检查（第 7 条 ⑤）
        self.insp_on = False                    # 模型报了水/坠落/峭壁 → 待查
        self.insp_cell = None                   # 前方那一列的地板格（y−1）
        self.insp_top = None                    # 同一列的脚踩层（y）
        self.insp_low = None                    # 同一列再低一层（y−2，地板空的时候才看得见）
        self.insp_stage = 0                     # 0 = 看地板；1 = 再低头一档（低了一层时）
        self.insp_nudge = 0                     # 被"自己脚下那格"挡了几次（前移一点点再核）
        self.insp_shift = 0                     # 窄缝里为了换站位往前挪了几拍（[我] 2026-12-02 定）
        self.insp_turn = 0                      # 检查前转到轴向上花了几个拍（[我] 2026-12-02 定）
        self.front_checked = None               # 上一次已经发起过核对的"前方那一格"（防重复核）
        self.insp_pitch = None                  # 检查前的俯仰（查完要复位到这里）
        self.insp_try = 0
        self.insp_pitch_tried = set()           # [我] 2026-12-03：本次核对里已经试过的俯角档
        self.insp_grass_hits = 0                # [我] 2026-12-03：脚下草/雪层挡射线，打掉几次了
        self.insp_air = 0                       # 对准后连续几拍确认"前方那一列是空"

        # C
        self.chop_cell = None
        self.chop_P = None
        self.chop_stage = "下方"
        self.face_try = 0
        self.chop_stall = 0
        self.chop_cut = 0                       # 这棵树砍掉了几块（#18：判断是不是真砍过）
        self.chop_walked_in = False             # [我] 2026-12-05：砍到 3 块后是否已经走进空腔
        self.chop_walk = 0
        self.chop_started = False               # 这一次是否已经开始砍（砍过才算“这一块没了”）
        self.chop_was_wood = False              # 上一拍砍的是不是树干（砍树叶不算砍掉一块）
        self.chop_aimed = False                 # 上一拍是不是**正对着目标格**在砍（防误判"砍掉了"）
        self.chop_done = []                     # #18：已砍完的树干列坐标 [(x, z), ...]

        # 贴脸树叶（[我] 2026-11-29 定）
        self.leaf_cell = None
        self.leaf_hits = 0
        self.mine_lock_cell = None              # 挖掘锁：正在连续打的方块坐标（[我] 2026-12-03 批准）
        self.mine_lock_n = 0                    # 已经连打了几拍
        self.align_hold = 0                     # 模型选了转向后，本地对准让几拍（[我] 2026-12-03 批准 B）
        self.leaf_stuck = set()

        # 自动跳跃（[我] 2026-11-29 定）
        self.aj_n = 0                           # 连续几拍移动了却没挪动
        self.auto_jump = False                  # 打开后，前进类动作自动带跳
        self.t4_stage = None                    # T4 检查阶段：None=没在查；"look"=看紧邻前方那格；"up"=抬头看头顶
        self.t4_hits = 0                        # 这一格树叶已经打了几拍
        self.prev_y = None                      # 上一拍的高度（用来判断"到底跳起来没有"）
        self.just_rose = False                  # 这一拍高度比上一拍涨了 → 真的跳起来了
        self.jump_base = None                   # 这一跳的起点 (x, y, z)
        self.jump_rose = False                  # 这一跳有没有真的升起来
        self.jump_fails = 0                     # 连续"跳了一次没上去"的次数（到 T4_FAIL_TRIES 进 T4）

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
    def _leaf_block_clear(self, observation, pos, orient):
        """[我] 2026-12-01 定：**只破挡着前进的树叶，破到它没了为止，不许被拉走**。

        条件：准心命中 leaves、够得着（≤3.5 米）、命中格的水平坐标 == 「前方那一列」。
        以前这条排在危险检查/快照/走不动后面，打几拍就被别的判据拽走 → 树干一直露不出来。
        同一片树叶最多打 LEAF_GIVE_UP 拍（防死磕），打掉就自然恢复。
        """
        cell, name, dist = self._hit_cell(observation)
        # [我] 2026-12-05 定：**准心可打范围内出现的树叶，顺手打掉** ——
        #   只打准心正指着的那一块：不锁定、不追踪、不专门走过去打。
        #   （以前是"锁死这一片、连打到打掉为止"，会追着地上一堆树叶满地跑，
        #     tree53 里触发 5 次，浪费大量步数。）
        if name not in LEAVES or cell is None or dist is None:
            self.leaf_target, self.leaf_n = None, 0
            return None
        try:
            d = float(dist)
        except (TypeError, ValueError):
            return None
        if d > REACH:                                   # 够不着，打了也没用
            return None
        key = (int(cell[0]), int(cell[1]), int(cell[2]))
        if key in self.leaf_stuck:
            return None
        if key == self.leaf_blk_cell:
            self.leaf_blk_n += 1
        else:
            self.leaf_blk_cell, self.leaf_blk_n = key, 1
        if self.leaf_blk_n > LEAF_GIVE_UP:
            self.leaf_stuck.add(key)
            self.leaf_blk_cell, self.leaf_blk_n = None, 0
            self.say(f"这片树叶 {key} 打了 {LEAF_GIVE_UP} 拍还在 → 先放过它")
            return None
        if self.leaf_blk_n == 1:
            self.say(f"顺手打掉眼前的树叶 {key}（{d:.1f} 米）")
        return list(ATTACK)

    def _water_gate(self, observation, act):
        """[我] 2026-12-01 定：**准心命中也算检查** —— 命中 water 且 ≤8 格，就低头核一次「面前那一格」。

        体素里"有没有水"只有准心这条射线看得见。以前读到了也只入图、不拦人。
        现在：命中水 → ①先记一笔水（不封路）②**低头核前方那一列**（老的危险检查，读 y / y−1，
        读不到再低头一档，还读不到判摔落）③这一拍先不前进，等下结论：
            核出实心 → 那一列标「实」→ 下一拍照常前进
            核出水/摔落 → 那一列封路 → 直接把转向交给已批准的轴向绕行（不自己编角度）
        前方那一列已经核过（实/验）的，就不再重复核。
        """
        # [我] 2026-12-03 批准：**命中水就要核对** —— 不再要求"这一拍必须是前进"。
        #   依据 world-uuy1btjy：步 199~202 准心连续命中 water，但那几拍的动作是
        #   「低头 / 原地」（人正在顺坡下落，y 64→63→62），水门因为"不是前进"直接放行；
        #   等步 204 真发出「前进」时准心已经打空（水落到脚下），命中水这个前提没了
        #   → 两拍错开 → 人一路走进湖里，泡 1000 多拍淹死（丢 2 分）。
        #   现在：不管这一拍想干什么，只要准心命中水就拦下来先核面前那一列。
        if not act or len(act) < 3:
            act = list(NOOP)
        # [我] 2026-12-05 定：**退出水面之后转 90° 再走** —— 水在正前方时，转 60° 还留着
        #   30° 朝水的分量，两三步又进水（tr19/tr20 在岸边来回跳 26/43 次）；
        #   90° 才是沿岸平行走。这一条必须放在"准心不是水就 return"之前，否则上岸后永远走不到。
        if getattr(self, "water_turn_left", 0) > 0:
            self.water_turn_left = self.water_turn_left - 1
            self.say("退出水面 → 转 90° 沿岸换方向")
            act2 = list(NOOP)
            act2[4] = 12 + 6                       # 6 档 = 90°
            return act2
        cell, name, dist = self._hit_cell(observation)
        n = str(name or "")
        if cell is None or "water" not in n:
            return act
        try:
            d = float(dist) if dist is not None else 99.0
        except (TypeError, ValueError):
            d = 99.0
        if d > FACT_RANGE:                     # 精度红线：8 格外只算"大概"，不拦人
            return act
        pos = self._pos(observation)
        yaw = float(self._orient(observation).get("yaw", 0.0))
        fx, fz = front_cell(pos, yaw)
        cf = self.map.cell(fx, fz)
        self.map.note_water(cell[0], cell[2], n)
        # [我] 2026-12-05 定：**平高水域走进去的补救** —— 水跟岸一样高、不低头看不见，
        #   一旦准心在 1.5 米内读到自己这一格/贴着自己那一格是水，就是"已经站进去了"：
        #     ① 这一拍改发「后退一格 + 跳」回到岸上
        #     ② 把这一格标成验过的水（以后不再往这里走）
        #   依据 tree-46/tr17：步 1331~1349 平视滑进湖面，准心一直是"打空"，水门和
        #   "每降一格"都不触发；步 1349 才读到 water@0.7，之后 NOOP 到淹死（步 2010）。
        pcell = (int(math.floor(pos[0])), int(math.floor(pos[1])), int(math.floor(pos[2])))
        # [我] 2026-12-05 定：**沼泽特化** —— 沼泽里的水当"一格台阶/平地"，照走、不避让；
        #   只有"人已经完全淹没"（命中自己头格的水）才交给下面的"游泳"处理（前进+跳）。
        if str(self.last_biome or "") == "沼泽":
            _head_water = (int(cell[0]) == pcell[0] and int(cell[2]) == pcell[2]
                           and int(cell[1]) > pcell[1])
            if not _head_water:
                return act                      # 沼泽里的水：当平地/台阶，照走
            # 淹没 → 不退回、不封路，直接落下去按"人在水里"游泳
        # [我] 2026-12-05 定：**避让水时发现四面都是水 → 主动判一次"自己是不是已经在水里"**
        #   （由 _water_bailout 置标记；低头 90° 读自己脚下那一列，是水就转成游泳）
        if getattr(self, "water_probe", False):
            _pit = float(self._orient(observation).get("pitch", 0.0))
            if abs(_pit - 90.0) > 12.0:
                act2 = list(NOOP)
                act2[3] = self._pitch_act(observation, 90.0)
                return act2                       # 先低头 90°，下一拍再读
            self.water_probe = False
            if cell[0] == pcell[0] and cell[2] == pcell[2] and d <= 2.0:
                self.say(f"四面都是水 → 低头 90° 读到脚下是水 {cell} "
                         f"→ 人就在水里，改成前进+跳游出去")
                self.water_in = True
                self.water_hold = WATER_HOLD
            else:
                self.say(f"四面都是水 → 低头 90° 读到脚下不是水（{n}{cell}）"
                         f"→ 不在水里，按原逻辑退")
        # [我] 2026-12-05 定：**"人在水里"用准心坐标判** —— 平视准心命中的那一格
        #   **和自己同一列（x、z 相同）** → 说明命中的就是自己身上/脚下这一列的水，
        #   人在水里。（不再用距离阈值。）
        _mine_now = (int(cell[0]) == pcell[0] and int(cell[2]) == pcell[2])
        if _mine_now:
            self.water_in = True
            self.water_hold = WATER_HOLD
        elif int(getattr(self, "water_hold", 0)) > 0:
            self.water_hold -= 1
        else:
            self.water_in = False
            if getattr(self, "water_off", False):
                self.water_off = False        # 真的离开水里 → 下次落水才重新启用
            if int(getattr(self, "water_swim", 0)) > 0:
                self.say("已经上岸 → 恢复正常流程")
                self.water_swim, self.water_dir = 0, None
                self.water_asked = False
                self.water_pos, self.water_stuck = None, 0
        if getattr(self, "water_in", False):
            cw = self.map.cell(cell[0], cell[2])
            cw["step"] = 0
            cw["mark"].add("验")
            # [我] 2026-12-05 定：**已经放弃过就不再替换动作**（一直随缘，直到真的离开水里）——
            #   否则每 91 拍又重来一次，f23 就这样一直泡着。
            if getattr(self, "water_off", False):
                return act
            self.water_swim = int(getattr(self, "water_swim", 0)) + 1
            if self.water_swim > WATER_SWIM_GIVEUP:
                self.say(f"在水里游了 {self.water_swim} 拍还没上岸 → 不再替换动作，随缘")
                self.water_swim, self.water_dir = 0, None
                self.water_asked = False
                self.water_pos, self.water_stuck = None, 0
                self.water_off = True          # 之后不再替换，直到离开水里
                self.water_in = False
                return act
            # ③ 朝 water_dir（若有）转过去，然后「前进 + 跳」
            act2 = list(FORWARD)
            act2[2] = 1
            if getattr(self, "water_dir", None) is not None:
                _want = float(self.water_dir)
                _cur = float(self._orient(observation).get("yaw", 0.0))
                _dy = (_want - _cur + 540.0) % 360.0 - 180.0
                if abs(_dy) > 20.0:
                    act2[4] = 12 + max(-3, min(3, int(round(_dy / 15.0))))
                    act2[2] = 0            # 先转正再跳，免得原地打转
            if self.water_swim % 15 == 1:
                self.say(f"在水里（第 {self.water_swim} 拍）→ 前进+跳，往岸上走")
            self.water_back, self.water_look = 0, 0
            return act2
        self.water_back = 0
        if (cell[0], cell[2]) != (fx, fz):
            # [我] 2026-12-01：命中的水格**坐标是确定的** → 直接封（永久，验过是水），不留成"猜的"
            cw = self.map.cell(cell[0], cell[2])
            cw["step"] = 0
            cw["mark"].add("验")
        # 命中的正好是"面前那一列"时先不封，交给下面那次低头核出结论（免得同一格两种判定打架）
        if "实" in cf["mark"]:
            return act                                    # 面前那一格核过能走 → 放行
        # [我] 2026-12-03 批准：**该核的只核一次，别和已经排上的核对重复** ——
        #   依据 world-r9faiduh / world-ldk4666r（21:30 那两局）：人站在水边，准心一直对着水面，
        #   旧逻辑每拍都拦成 NOOP → 已经判过是水、已经交给绕行的那 2 格一步也走不出去 →
        #   空转 2300 步、0 原木、2500 步收手，两局全废。
        #   现在三种情况分开处理：
        #     ① 这一列正在核 → 放行动作，让核对流程自己走（不重复拦）
        #     ② 这一列已核过是水、且绕行已经开跑 → 放行动作（绕行每格自己先核，不会踩进水）
        #     ③ 其余（没核过 / 还没开始绕）→ 拦下：先把绕行开起来、或先低头核一次
        # [我] 2026-12-05 定：**只要正在核对，就一律放行** —— 让核对自己去转正 / 低头 / 读数。
        #   旧写法要求 `insp_cell` 已经有值才放行，可核对第一步"先转到轴向"时 insp_cell 还是 None
        #   → 条件不成立 → 水门每拍把核对的"转 45°"动作丢掉、返回 NOOP → 转不动 → 下一拍又要求转同样角度。
        #   实测 tree-46/tr16：insp_on=True、insp_cell=None、inner 每拍都是 [0,0,0,12,15,…]，
        #   连续 1500+ 拍原地死锁，收手时只拿到 5 根原木。
        if self.insp_on:
            return act                                     # ① 正在核对 → 别再拦，让核对走完
        if "验" in cf["mark"]:
            _detouring = (self.b_det_ang is not None) if self.has_tree else (self.a_det_ang is not None)
            if _detouring:
                return act                                 # ② 已经在绕 → 放行
            if self._water_said != (cell[0], cell[2], fx, fz):
                self._water_said = (cell[0], cell[2], fx, fz)
                self.say(f"准心命中 {n} {cell}（{d:.1f} 米）→ 面前那一列已核过是水 → 转绕行")
            if self.has_tree:
                if self.b_det_base is None:
                    self.b_det_base = yaw
                if self.b_det_ang is None:
                    # [我] 2026-12-05 定：**绕行两侧都开不起来 → 先后退，再放弃这棵树**
                    #   （不许原地 NOOP）。
                    #   依据 f1 / world-5fz7fb2a：步 2143~5999 共 3855 拍全是 NOOP ——
                    #   左右两侧都记在 b_det_bad 里，_b_detour_start 返回 False 且不打印，
                    #   而日志那句又被 _water_said 去重，于是整整 3855 拍零日志、零调用，
                    #   到 6000 步收手时只有原木 3/6。
                    if not self._b_detour_start(yaw, pos):
                        return self._water_bailout()
            elif self.a_det_ang is None:
                base = self.sector * 30.0 if self.sector is not None else yaw
                self.a_det_ang = self._a_detour_start(pos, base)
                if self.a_det_ang is None:
                    # [我] 2026-12-05 定（统一）：**没有锁定树也照样不许原地 NOOP** ——
                    #   同一个兜底：后退 + 换扇区（有锁定树时才多一步"弃树"）。
                    return self._water_bailout(drop_tree=False)
            self.group = None                              # 打断正在执行的动作组
            return list(NOOP)
        if self._water_said != (cell[0], cell[2], fx, fz):
            self._water_said = (cell[0], cell[2], fx, fz)
            self.say(f"准心命中 {n} {cell}（{d:.1f} 米）→ 这一拍不前进，先低头核面前那一列 ({fx},{fz})")
        self.group = None                                 # 打断正在执行的动作组
        if not self.insp_on:                              # ③ 还没核过 → 低头核一次
            self._start_inspect(f"面前那一列 ({fx},{fz}) 还没核过 → 先低头看一眼")
        # [AI] 2026-12-05 诊断（只打印，不改行为）：tree-46/tr14 在这条路上 3441 拍没有一行日志，
        #   要看清到底是"核对没跑起来"还是"inner 每拍返回 NOOP"。每 60 拍打一行。
        self._wg_n = getattr(self, "_wg_n", 0) + 1
        if self._wg_n % 60 == 1:
            self.say(f"[水门诊断] 第{self._wg_n}拍 insp_on={self.insp_on} "
                     f"insp_cell={self.insp_cell} stage={self.insp_stage} "
                     f"前格=({fx},{fz}) 命中水={cell} inner={act}")
        return list(NOOP)

    def _water_bailout(self, drop_tree=True):
        """水门前**绕行两侧都开不起来**时的兜底（[我] 2026-12-05 定：后退 + 放弃这棵树）。

        依据 f1 / world-5fz7fb2a：步 2143~5999 共 3855 拍全是 NOOP（旧账左右都标死、
        _b_detour_start 返回 False 且不打印、日志那句被 _water_said 去重），
        到 6000 步收手只有原木 3/6。

        动作分两步：
          ① 后退 —— 优先"沿原路退"（`_retreat_start` 会把绕行/动作组一并作废；
            它是**转身朝原路那一格前进**，上坡靠自动跳跃，能爬回去）；
             原路太短（不足 2 格）就这一拍发**后退+跳**（`act[0]=2, act[2]=1`）——
             不发纯后退：背后若是下坡，退下去就爬不上来了（[我] 2026-12-05 提出）。
          ② 换方向 —— 有锁定树：放弃这棵树回 A；没锁定树：把当前扇区作废、让 pick 重选。
             两种情况都把这次失败记到扇区（第 5 条 B7）。
        """
        if drop_tree:
            self.say("水门前绕行两侧都不行 → 先判一次自己是不是已经在水里（四面都是水时的兜底）")
        else:
            self.say("水门前绕行两侧都不行（没有锁定树）→ 先判一次自己是不是在水里")
        # [我] 2026-12-05 定：四面都是水时，先主动判一次"自己是否在水里"；
        #   若确实在水里，_water_gate 会改成「前进+跳」游出去，不再弃树后退。
        self.water_probe = True
        self._fail_sector()                     # 第 5 条 B7：这次失败记到当前扇区
        if not drop_tree:
            self.sector = None                  # 让 pick 重新挑方向
        self._retreat_start()                   # ① 后退（走原路；它会顺手清掉绕行状态）
        act = list(NOOP)
        if self.retreat_left <= 0:               # 原路不够长 → 这一拍"后退+跳"
            act[0] = 2
            act[2] = 1
        # ② 放弃这棵树
        self.near_locked = False
        self.has_tree = False
        self.lock_target = None
        self.lock_band = None
        self.approach_bad = 0
        self.last_ask_pos = None
        self.veto_count = 0
        self.veto_tree = None
        self.a_det_ang = None
        self.a_det_bad = set()
        self.b_det_ang = None
        self.b_det_base = None
        self.b_det_bad = set()
        self.b_det_ext = False
        self.side_want = None
        self.group = None
        return act

    def step(self, observation):
        # [我] 2026-12-03 批准：**挖掘锁优先** —— 正在连续打某一块时，这一拍就继续打它，
        #   不让 T4/平视/危险检查/感知/脱困 这些插进来。
        #   依据：MC 里挖掘进度一被中断就清零；树叶要 10~12 拍、原木要 65 拍、工作台 80 拍，
        #   中间插一拍别的就等于从头再来（world-_oluzogi 就是 8 拍被插断/被上限砍掉）。
        _lock = self._mine_lock_step(observation)
        if _lock is not None:
            return _lock
        # [我] 2026-12-03 定：退路模式（沿原路往回走）期间**不走水门** ——
        #   原路是走过的格子，准心撞到水是正常的，拦住就退不回去了。
        # [我] 2026-12-05 定：**去捡掉落物那段不切水门**（他：这里不检查水）——
        #   绕 8 格捡原木时踩到水也照走，不要被切成"前进+跳游"。
        if getattr(self, "pick_col", None) is not None:
            return self._step_inner(observation)
        if self.retreat_left > 0:
            return self._step_inner(observation)
        return self._water_gate(observation, self._step_inner(observation))

    def _lock_mine(self, cell):
        """开始/继续打某一块 → 上锁，后续每拍先打它（[我] 2026-12-03 批准）。"""
        cell = tuple(int(v) for v in cell)
        if cell != self.mine_lock_cell:
            self.mine_lock_cell, self.mine_lock_n = cell, 0
        return list(ATTACK)

    def _mine_lock_step(self, observation):
        """挖掘锁：准心还指着锁定的那一块 → 直接再打一拍；否则解锁、走正常流程。"""
        if self.mine_lock_cell is None:
            return None
        cell, _name, _dist = self._hit_cell(observation)
        if (cell is None or tuple(cell) != self.mine_lock_cell
                or self.mine_lock_n >= MINE_LOCK_MAX):
            self.mine_lock_cell, self.mine_lock_n = None, 0
            return None
        self.mine_lock_n += 1
        return list(ATTACK)

    def _step_inner(self, observation):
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

        # ①b 步数到顶（[我] 2026-12-03 定）→ 收手交回老链路
        if self.step_no >= STEP_CAP:
            self.finished = True
            self.say(f"到 {STEP_CAP} 步只拿到原木 {logs}/{NEED_LOGS} → 树阶段收手，"
                     f"交回后续流程（让老链路兜底）")
            return None

        pos = self._pos(observation)
        orient = self._orient(observation)

        # 走过的格子记进"原路"（[我] 2026-12-03：卡住时靠它往回退）
        _cell = (int(math.floor(float(pos[0]))), int(math.floor(float(pos[2]))))
        if self.retreat_left <= 0 and (not self.trail or self.trail[-1] != _cell):
            self.trail.append(_cell)
            if len(self.trail) > TRAIL_MAX:
                self.trail.pop(0)
        # 离卡住的地方超过 2.5 格 → "同一片地方反复卡"的计数清零
        if self.stuck_at is not None and math.hypot(
                float(pos[0]) - self.stuck_at[0], float(pos[2]) - self.stuck_at[1]) > 2.5:
            self.stuck_same = 0
            self.stuck_at = None

        # 里程（供快照间隔）
        _moved = 0.0
        if self.prev is not None:
            _d = math.hypot(pos[0] - self.prev[0], pos[2] - self.prev[1])
            self.odo += _d
            _moved = _d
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
                    self.t4_stage, self.t4_hits = None, 0     # 真挪动了 → T4 检查也作废
                    self.corner_esc = 0          # 真挪动了 → 脱困计数清零
                else:
                    self.aj_n += 1
                    if self.aj_n >= AUTOJUMP_TICKS and not self.auto_jump:
                        self.auto_jump = True
                        self.say(f"自动跳跃：连续 {self.aj_n} 拍移动没挪动 → 打开（前进自动带跳）")
        self.prev = (pos[0], pos[2])
        self.moved_now = _moved                  # 这一拍的水平位移（砍树判"已砍掉"要用：滑行中不准判）
        # 高度判断（[我] 2026-12-01）：**到底跳起来没有**只看 y —— 涨了才算真跳，
        #   没涨说明跳没生效（头顶被压住），T4 照样要查。
        _y_now = float(pos[1])
        self.just_rose = (self.prev_y is not None and _y_now > self.prev_y + 0.05)
        self.prev_y = _y_now

        # [我] 2026-12-05 定：**每下降一格就在本地核一次「前方那一列」**（不问模型）。
        #   依据 world-5q8pzvlr / tree-46(tr10)：y 62→61 是顺坡滑下去的，
        #   "空→水"快照要等水进到准心 10 米内才触发（那次是步 630、准心离水 0.6 米），
        #   那时人已经站进水里，再拦只能原地泡到死（310 拍 NOOP → 淹死）。
        self._descend_check(_y_now)

        # [我] 2026-12-01 定（甲）：**"跳失败"按整次跳跃算** ——
        #   起跳（y 涨）→ 落地（y 回到起跳高度）→ 看水平挪没挪；
        #   没挪 = 失败一次。连续 T4_FAIL_TRIES 次失败才允许进 T4
        #   （以前按"连跳几拍"算，一次跳要滞空约 10 拍，第 6 拍就插进来，太早）。
        _la0 = observation.get("last_action")
        if isinstance(_la0, dict):
            _la0 = _la0.get("action")
        _is_jump = (isinstance(_la0, (list, tuple)) and len(_la0) > 2 and int(_la0[2]) == 1)
        if _is_jump and self.jump_base is None:
            self.jump_base = (pos[0], _y_now, pos[2])
            self.jump_rose = False
        if self.jump_base is not None:
            if _y_now > self.jump_base[1] + 0.05:
                self.jump_rose = True
            elif self.jump_rose:
                _dx = math.hypot(pos[0] - self.jump_base[0], pos[2] - self.jump_base[2])
                if _dx <= 0.05:
                    self.jump_fails += 1
                    self.say(f"跳了一次没上去（连续第 {self.jump_fails} 次）")
                else:
                    self.jump_fails = 0
                self.jump_base, self.jump_rose = None, False

        # [我] 2026-12-01 定（甲）：近档的**硬条件** —— 准心真的落在树干上、且读数 ≤2.5 米+0.3
        #   （准心读数 = 0.3 + 实际间距）才算"到了树跟前"。以前只看模型报的"远近：近"，
        #   它会把 5~12 米也报成"近" → 一进近档就站定不动、本地又打不到树干 → 站死 6000 步（run117）。
        _c0, _n0, _d0 = self._hit_cell(observation)
        self.near_ok = (self.lock_band == "近" and _n0 in WOODS
                        and _d0 is not None and float(_d0) <= CHOP_READ)

        # ② C 砍树活跃
        if self.chop_cell is not None:
            return self._chop_step(observation)

        # ②'' 砍完先捡掉落物（[我] 2026-12-02 定）
        if self.pick_col is not None:
            act = self._pick_step(observation)
            if act is not None:
                return act

        # ②' 破「挡着前进的树叶」（[我] 2026-12-01 定）：**优先级仅次于砍树**，
        #    判摔落 / 走不动 / 换方向 / 弃树 一律不许把它打断；破掉自然继续走。
        act = self._leaf_block_clear(observation, pos, orient)
        if act is not None:
            return act

        # ⑤' 退路模式（[我] 2026-12-03 定）：卡住后**沿原路往回走**，退到能给重新选方向的点
        act = self._retreat_step(observation)
        if act is not None:
            return act

        # ③ 建初图：8 向 × 2 俯仰（只记坐标+方向）
        #    ⑦ 砍完一棵树后也重跑一遍这 16 拍 —— 用"准心打到木头"这个本地事实找近树，
        #    不靠模型报（run157：砍完旁边就有两棵，模型那一次答"没报出树"）。
        if (self.sweep_pending and not self.has_tree
                and self.chop_cell is None and self.pick_col is None
                and self.init_i >= 16 and not getattr(self, "_seeded_pending", False)):
            self.sweep_pending = False
            self.sweep_mode = True
            self.init_i = 0
            self.init_base = float(orient.get("yaw", 0.0))
            self.init_readings = []
            self.say("砍完一棵（或放弃这棵）→ 本地扭头扫一圈（8 向 × 2 俯仰）找近树")
        if self.init_base is None:
            self.init_base = float(orient.get("yaw", 0.0))
        if self.init_i < 16:
            return self._init_step(observation)

        # ③' 建初图完成后：**按方向要字段**（首次感知）
        if not getattr(self, "_seeded", False):
            self._seeded = True
            self._perceive(observation, first=True)
            return list(NOOP)

        # ④'' 卡住退完一格 → 问模型往左还是往右绕（[我] 2026-12-03 定：看画面、往亮处往户外）
        if self.side_pending:
            self.side_pending = False
            self._ask_side(observation)
            return list(NOOP)

        # ③'' T4（[我] 2026-12-01 定）：**连着跳 T4_FAIL_TRIES 次都没上去** → 才分清是哪种情况
        if self.jump_fails >= T4_FAIL_TRIES:
            act = self._t4_step(observation)
            if act is not None:
                return act

        # ④ 平视判定（唯一一处，含门控）
        act = self._pitch_rule(observation)
        if act is not None:
            return act

        # ④' 危险检查（第 7 条 ⑤ / #14）：模型报了水/坠落/峭壁 → 对「前方一格」本地读一次
        act = self._inspect_step(observation)
        if act is not None:
            return act

        # ④'' 下坡核查（[我] 2026-12-05）：感知报了「下坡」→ 摆 60° 俯瞰坡下问模型有没有水/坑
        act = self._downslope_step(observation)
        if act is not None:
            return act

        # ⑤ 快照调度：走够间隔就跑一次感知
        #    #9（[我] 2026-11-29）：A 阶段环境一变就**立刻拍**，不等攒够里程。
        #    只在没锁树时查 —— 一旦报出树就进 W2，届时由 B3「每 3 格一拍」负责。
        if not self.has_tree:
            _fired = self._trigger_snap(observation)
            if _fired:
                if _fired.startswith("卡住"):
                    # [我] 2026-12-03 定：**同一个地方卡住要够多次，才动用"原路返回"** ——
                    #   第一次卡住还是老办法（后退 1 格），连续第 RETREAT_AFTER 次同一片地方还卡，
                    #   才说明"当下真的脱不了困"，这时才回头。
                    _p = (int(math.floor(float(pos[0]))), int(math.floor(float(pos[2]))))
                    if (self.stuck_at is not None
                            and abs(self.stuck_at[0] - _p[0]) <= 1
                            and abs(self.stuck_at[1] - _p[1]) <= 1):
                        self.stuck_same += 1
                    else:
                        self.stuck_same = 1
                    self.stuck_at = _p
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
            # [我] 2026-12-02 定：靠近树期间的询问是用来**纠正方向**的 → 手上还忙着调整就先不问
            #   （转向 / 绕行 / 危险检查 / 破叶 / 试跳都算忙）；最多推迟 BUSY_WAIT_MAX 拍兜底。
            if self.has_tree and self._busy_adjusting() and self.busy_wait < BUSY_WAIT_MAX:
                self.busy_wait += 1
            else:
                self.busy_wait = 0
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
                self._lock_mine(tuple(cell))
                return list(ATTACK)
        if name and "water" in str(name):
            # [我] 2026-12-02 定：这里也按轴向取格（原来记的是斜向那一格，与核对的格对不上）
            _wf = front_cell(pos, float(orient.get("yaw", 0.0)))
            self.map.note_water(_wf[0], _wf[1], str(name), self.step_no)

        if cell is not None and name in WOODS:
            dist_v = float(dist if dist is not None else 99)
            # 第 5 条 B6（[我] 2026-11-29 改）：准心命中树干 **且 ≤2.8 米** 才交给 C。
            # 2.5 米这道线从 C 挪到这里 —— C 内部不再检查距离。
            if dist_v <= CHOP_READ:
                self.lock_target = (cell[0], cell[2])
                self.has_tree = True
                self.tree_miss_n = 0
                self.asks_this_tree = 0
                self._start_chop(cell)
                self.say(f"准心命中树干 {cell}（{dist_v:.1f}）→ 启动砍树模块")
                return list(NOOP)
            # [我] 2026-12-02 定（甲-2）：**准心命中树干就是本地事实**，够近就直接锁树，
            #   不再等模型报"有树"（实测模型对树干的漏报率 42%）。
            #   守 8 格精度红线：>8 格只入图、不锁。
            if (dist_v <= FACT_RANGE and not self.has_tree
                    and not self._is_skipped_tree(cell)):
                self.has_tree = True
                self.tree_miss_n = 0            # ⑥ 本地命中锁树 → 漏报计数清零
                self.tree_yaw = float(orient.get("yaw", 0.0)) % 360.0
                _ey = float(pos[1]) + EYE / 2.0
                self.tree_updown = ("上" if float(cell[1]) + 0.5 > _ey + 0.5 else
                                    ("下" if float(cell[1]) + 0.5 < _ey - 0.5 else "中"))
                self.lock_target = (int(cell[0]), int(cell[2]))
                self.lock_band = "近" if dist_v <= CHOP_READ + 2.0 else (
                    "中" if dist_v <= 12.0 else "远")
                self.near_locked = False
                self.asks_this_tree = 0
                self.approach_bad = 0
                self.last_ask_pos = (float(pos[0]), float(pos[2]))
                self.b_det_ang = None
                self.b_det_bad = set()
                self.say(f"准心直接看到树干 {cell}（{dist_v:.1f} 米）→ 本地直接锁这棵树"
                         f"（方位 {self.tree_yaw:.0f}°、远近 {self.lock_band}）")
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
        # [我] 2026-12-05：下坡核查正在摆 60° 俯瞰/等模型回答 → 平视规则**让位**。
        #   否则平视把俯仰掰回 0°、下坡核查再压回 60°，一拍一换、人原地不动。
        #   依据 tree-46/tr11 步 250~2500：动作在 8/16 之间每拍翻一次，准心 0°=wood、60°=grass，
        #   2281 拍一步没走，树阶段 0 原木收手。
        if self.ds_pending or self.ds_stage is not None:
            return None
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
        return bool(self.near_ok)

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
        self.init_readings.append({"方向": want, "俯仰": pitch, "格": cell,
                                   "名": name, "读": dist})
        self.init_i += 1
        if self.init_i >= 16:
            if self.sweep_mode:
                self.sweep_mode = False
                self._lock_from_sweep()
            else:
                self.say(f"建初图完成：{len(self.init_readings)} 条（坐标+方向）")
        return list(NOOP)

    def _lock_from_sweep(self):
        """扫一圈结束后：从 16 条读数里挑**最近的木头**直接锁树（[我] 2026-12-03 定）。

        依据 run157 步 540 附近：砍完一棵树、旁边两根近树干，但那次感知模型答"没报出树"，
        于是它从两棵树中间走进了雪原。准心扫到的木头是**本地事实**（读数 = 0.3 + 间距），
        不依赖模型看没看见。
        """
        best = None
        for r in self.init_readings:
            if str(r.get("名") or "") not in WOODS:
                continue
            d = r.get("读")
            if d is None or float(d) > SWEEP_READ:
                continue
            if best is None or float(d) < float(best["读"]):
                best = r
        if best is None:
            self.say("扫一圈：8 向 × 2 俯仰都没看到 8 格内的木头 → 回 A 按模型报的方位找")
            return
        self.has_tree = True
        self.tree_miss_n = 0
        self.tree_yaw = float(best["方向"]) % 360.0
        self.tree_updown = "中"
        self.lock_band = "近"
        self.lock_target = (int(best["格"][0]), int(best["格"][2])) if best.get("格") else None
        self.approach_bad = 0
        self.last_ask_pos = None
        self.say(f"扫一圈找到木头：{best['格']} 读数 {float(best['读']):.2f} 米"
                 f"（方向 {self.tree_yaw:.0f}°）→ 直接锁这棵")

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

    @staticmethod
    def _is_thin_plant(name):
        """草 / 雪层 / 花这类**薄方块**（没有整格碰撞盒，射线常直接穿过去）。

        [我] 2026-12-01：雪原上射线穿过它们就会打到更远的格 → 坐标对不上 → 被误判成"读不到→摔落"。
        """
        n = str(name or "")
        return n in ("tallgrass", "tall_grass", "grass", "fern", "snow_layer",
                     "yellow_flower", "red_flower", "dandelion", "poppy",
                     "deadbush", "double_plant")

    def _busy_adjusting(self):
        """手上有没有没做完的"调整动作"（[我] 2026-12-02 定）。

        询问（感知）的目的是**纠正方向**，所以要在调整做完、人空下来时才问；
        否则"12 次询问"会被半途的转向 / 挪回中心 / 绕行 / 破叶白白吃掉，
        实际靠近距离远不到 36 格就把树弃了。
        """
        if self.group is not None:              # 动作组还没走完
            return True
        if self.a_det_ang is not None or self.b_det_ang is not None:   # 正在绕行
            return True
        if self.insp_on:                        # 正在危险检查
            return True
        if self.leaf_blk_cell is not None:      # 正在破挡路树叶
            return True
        if self.auto_jump:                      # 正在尝试跳过障碍
            return True
        return False

    @staticmethod
    def _front_gap(pos, yaw):
        """到「前方那一格」边界的水平距离（沿朝向，取最先跨出的那个轴）。"""
        rad = math.radians(yaw)
        gaps = []
        for p_axis, d in ((float(pos[0]), -math.sin(rad)), (float(pos[2]), math.cos(rad))):
            if abs(d) < 1e-6:
                continue
            nb = math.floor(p_axis) + (1 if d > 0 else 0)
            gaps.append((nb - p_axis) / d)
        pos_gaps = [g for g in gaps if g > 0]
        return min(pos_gaps) if pos_gaps else 1.0

    def _can_see_cell(self, pos, orient, tgt, th_deg):
        """这个俯角能不能真的看到「目标格的顶面」—— 两条几何条件都要满足。

        ① 射线不在自己脚下那格落地：1.62/tanθ ≥ g（g = 自己到前方边界的水平距离）
        ② 落点确实在前方那一格内部：g < d/tanθ < g+1（d = 眼睛到目标格顶面的高度差）
        """
        if tgt is None:
            return False
        g = self._front_gap(pos, float(orient.get("yaw", 0.0)))
        g = max(0.05, min(0.95, g))
        t = math.tan(math.radians(float(th_deg)))
        if t <= 1e-6:
            return False
        if EYE / t < g + 0.02:                 # ① 会先砸到自己脚下那格
            return False
        d = (float(pos[1]) + EYE) - (float(tgt[1]) + 1.0)
        if d <= 0.05:
            return False
        x = d / t
        return (g + 0.02) < x < (g + 0.98)     # ② 落点在这一格内部

    def _pick_inspect_pitch(self, pos, orient, tgt):
        """按 g 挑俯角档（[我] 2026-12-02 定），返回动作数组里的俯仰位（12 = 不用转）。

        可选档只有 15° 的倍数（环境粒度，实测 -90~90 全是 15° 的倍数）。
        在 75/60/45/90 里挑**真能看到这一格**、且离当前角最近的那一档；
        都看不到 → None（交给上层按"读不到"处理，仍走保守判定）。
        """
        cur = float(orient.get("pitch", 0.0))
        best = None
        for th in (75.0, 60.0, 45.0, 90.0):
            if not self._can_see_cell(pos, orient, tgt, th):
                continue
            if best is None or abs(th - cur) < abs(best - cur):
                best = th
        if best is None:
            return None
        delta = int(round((best - cur) / TURN_BIN))
        return 12 + max(-12, min(12, delta))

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
        c["tmp"] = 0                      # 升级成永久封 → 临时拦截撤掉

    def _fall_verdict(self, tgt):
        """判摔落的收尾（[我] 2026-12-03 定 A）：第 1 次只拦 3 拍，第 2 次起**封 200 步**，都不永久。

        依据：只拦 3 拍时同一格会被反复判、反复拦（run159 判了 116 次，树阶段一棵没砍成）；
        永久封又太狠（run135 判的 124 格里 19 格玩家后来真站上去了）。折中成"有限封"。
        """
        key = (int(tgt[0]), int(tgt[2]))
        n = self.fall_n.get(key, 0) + 1
        self.fall_n[key] = n
        c = self.map.cell(key[0], key[1])
        if n <= 1:
            c["tmp"] = self.step_no + FALL_TMP_TICKS
            self.say(f"危险检查：判摔落 {tuple(tgt)}（第 {n} 次）→ 只临时拦 {FALL_TMP_TICKS} 拍，"
                     f"不写永久地图（到期再核一次）")
        else:
            c["tmp"] = self.step_no + FALL_BLOCK_TICKS
            self.say(f"危险检查：判摔落 {tuple(tgt)}（第 {n} 次）→ 这一格封 {FALL_BLOCK_TICKS} 步"
                     f"（到期自动解封，不写永久地图）")

    def _end_inspect(self):
        self.insp_on = False
        self.insp_cell = None
        self.insp_top = None
        self.insp_low = None
        self.insp_stage = 0
        self.insp_nudge = 0
        self.insp_shift = 0
        self.insp_try = 0
        self.insp_air = 0
        self.insp_pitch_tried = set()      # [我] 2026-12-03：本次核对里已经试过的俯角档
        self.insp_grass_hits = 0           # [我] 2026-12-03：脚下草/雪层挡射线，打掉几次了
        if self.insp_pitch is not None:
            # 第 7 条 ⑤：查完复位到**检查前**的视角（不是回平视）
            self._checking_pitch = self.insp_pitch
        self.insp_pitch = None

    def _front_unknown(self, pos, yaw):
        """前方那一格是不是"还没核过"（[我] 2026-11-30：要迈之前先核）。

        返回 (fx, fz) = 需要核；None = 已经核过/走过，不用再核。
        同一格只发起一次核对（防止 8 拍结论不明→下一拍又核，死循环）。
        """
        fx, fz = front_cell(pos, yaw)          # ② 沿轴向那一列（45° 不再落对角格）
        c = self.map.cell(fx, fz)
        if "验" in c["mark"] or c["visit"] > 0:
            return None
        if self.front_checked == (fx, fz):
            return None
        self.front_checked = (fx, fz)
        return (fx, fz)

    def _start_inspect(self, why=""):
        """发起一次危险检查（前方那一列）。"""
        self.insp_on = True
        self.insp_cell = None
        self.insp_top = None
        self.insp_low = None
        self.insp_stage = 0
        self.insp_try = 0
        self.insp_air = 0
        self.insp_nudge = 0
        self.insp_shift = 0
        self.insp_turn = 0
        self.insp_pitch_tried = set()      # [我] 2026-12-03：本次核对里已经试过的俯角档
        self.insp_grass_hits = 0           # [我] 2026-12-03：脚下草/雪层挡射线，打掉几次了
        if why:
            self.say(why)

    # ── 下坡核查（[我] 2026-12-05）────────────────────────────────────
    def _descend_check(self, y_now):
        """每下降一格（≥0.9）→ 本地发起一次「前方那一列」的核对（不问模型）。

        [我] 2026-12-05：「下降一格就开本地一下」。依据 tree-46(tr10)：
        y 62→61 是顺坡滑进去的，等快照触发（准心离水 0.6 米）人已经在水里了。
        """
        if self.desc_base_y is None or y_now > self.desc_base_y + 0.05:
            self.desc_base_y = y_now
            return False
        if y_now <= self.desc_base_y - 0.9:
            self.desc_base_y = y_now
            if not self.insp_on:
                self._start_inspect(f"往下掉了一格（y={y_now:.1f}）→ 本地核一下前方那一列")
                return True
        return False

    def _downslope_step(self, observation):
        """感知报「下坡」→ 本地摆 60° 俯角俯瞰坡下 → 拍图问模型有没有水/坑 → 按情况处理。

        四种情况（[我] 2026-12-05 逐条确认）：
          ① 水在眼前 1~2 格 → 不前进，把「前方那一列」拦掉，交给已有的轴向绕行沿岸边走
          ② 水在 5 格以内   → 同上（拦掉、绕）
          ③ 水在远处        → 照常走，走 DS_RECHECK_GRID 格后再核一次
          ④ 看不清/问不出   → 不前进，换 45° 方向再拍一次（最多 DS_ASK_MAX 次），仍不行就按危险拦下

        依据 world-5q8pzvlr：步 74~241 下坡 33 格，本地拦人机制全部不成立（水门要准心命中水，
        平视时水面在脚下方、射线整段掠过），模型也只被问过 0 次 → 一路滑进湖里淹死（步 881）。
        """
        if self.ds_recheck_left is not None:
            self.ds_recheck_left -= max(0.0, float(getattr(self, "moved_now", 0.0) or 0.0))
            if self.ds_recheck_left <= 0:
                self.ds_recheck_left = None
                self.ds_pending = True
                self.ds_stage = None
                self.ds_ask_n = 0
                self.say("下坡核查：走够复查距离 → 再俯瞰一次坡下")
        if not self.ds_pending:
            return None
        # 正在砍树/捡掉落物/近档瞄准 → 这一拍不插队
        if self.chop_cell is not None or self.pick_col is not None or self._is_near():
            return None
        pos = self._pos(observation)
        orient = self._orient(observation)
        _fc = front_cell(pos, float(orient.get("yaw", 0.0)))
        tgt = (int(_fc[0]), int(math.floor(float(pos[1]))), int(_fc[1]))   # 前方那一列（带 y，_mark_unwalkable 要 3 元）
        if self.ds_stage is None:
            self.ds_stage = "AIM"
        if self.ds_stage == "AIM":
            pb = self._pitch_act(observation, DS_PITCH)
            if pb != 12:
                act = list(NOOP)
                act[3] = pb
                return act
            self.ds_stage = "ASK"
            return list(NOOP)
        # ---- ASK ----
        data = self._ask_downslope(observation)
        self.ds_stage = None
        if data is None:
            self.ds_ask_n += 1
            if self.ds_ask_n <= DS_ASK_MAX:
                self.say(f"下坡核查：这次没问出结果 → 转 45° 再看（第 {self.ds_ask_n} 次）")
                act = list(NOOP)
                act[4] = 12 + 3            # 3 档 = 45°
                return act
            self.say("下坡核查：连续问不出结果 → 按危险处理，不往前走了")
            self._mark_unwalkable(tgt, "")
            self.ds_pending = False
            return list(NOOP)
        water = str(data.get("水") or "无")
        far = str(data.get("远近") or "")
        pit = str(data.get("坑") or "无")
        self.say(f"下坡核查：模型答 水={water} 远近={far or '无'} 坑={pit}")
        if pit not in ("无", "", "未知", "None"):
            self._mark_unwalkable(tgt, "")
            self.say("下坡核查：坡下有坑/悬崖 → 前方这一列拦掉，交绕行")
            self.ds_pending = False
            return list(NOOP)
        if water in ("无", "", "未知", "None"):
            self.say("下坡核查：坡下没有水/坑 → 继续走")
            self.ds_pending = False
            return list(NOOP)
        if far in ("远", "很远"):
            self.say(f"下坡核查：水在远处 → 先照常走，{DS_RECHECK_GRID:.0f} 格后再核")
            self.ds_pending = False
            self.ds_recheck_left = DS_RECHECK_GRID
            return list(NOOP)
        self._mark_unwalkable(tgt, "water")
        # [我] 2026-12-05：**这里才是"水的真实距离"** —— 下坡核查专门问了水多远，
        #   用当前画面朝向 + 它给的距离带记一条水面，选树时好跟树的远近比。
        try:
            _band_w = {"眼前": (1.0, 5.0), "近": (3.0, 8.0)}.get(str(far), (8.0, 20.0))
            _yw = float(self._orient(observation).get("yaw", 0.0))
            self.map.add_face("水", "水", _yw, 35.0, _band_w, self.step_no)
        except Exception:
            pass
        self.say(f"下坡核查：坡下有水（{far or '近'}）→ 前方这一列拦掉，交绕行/沿岸边走")
        self.ds_pending = False
        return list(NOOP)

    def _ask_downslope(self, observation):
        """拍一张（当前已是 60° 俯角）问模型：坡下有没有水/坑、水多远。失败返回 None。"""
        pos = self._pos(observation)
        orient = self._orient(observation)
        prompt = (
            "**你是《我的世界》的玩家，正在游玩 1.11.2 版本的 Minecraft，你现在扮演的就是游戏里的这个人物。**\n"
            "这张图是**低头往坡下看**的画面。只回答下面两件事，直接给 JSON：\n"
            f"你位置 x={pos[0]:.1f} y={pos[1]:.1f} z={pos[2]:.1f}，"
            f"朝向 {float(orient.get('yaw', 0.0)):.0f}° 俯仰 {float(orient.get('pitch', 0.0)):.0f}°。\n"
            "①坡下/眼前有没有**水**（湖、河、水面反光都算）？"
            '有 → "水":"有"，再给 "远近":"眼前 / 近 / 远"'
            "（眼前 = 就在脚边一两格；近 = 五格以内；远 = 更远、只是看到一片水面）；没有 → \"水\":\"无\"。\n"
            "②坡下有没有**深坑 / 悬崖 / 大落差**？有 → \"坑\":\"有\"，没有 → \"坑\":\"无\"。\n"
            "**不要思考太多，一眼看完就落笔，不要推演走法。**\n"
            '输出 JSON，例如 {"水":"无","远近":"无","坑":"无"}\n'
        )
        raw = self._call(prompt, observation.get("image_jpeg_base64"))
        data = self._parse_json(raw)
        if not data:
            return None
        return data

    def _inspect_step(self, observation):
        """模型报了 水/坠落/峭壁 → 低头读「前方那一列」。

        [我] 2026-11-29 定 / 2026-11-30 更正：
          · 先垂直看「前方那一列的地板」（y−1 格的中心）
          · 读到 y 或 y−1：水 → 不可以往前；实心 → 可走
          · **读不到（说明前方低了一层）→ 再低头 1 档（15°）看一眼**：
              读到 y−2 是实心 → 可走（下一格低一层）；是水 → 不可以往前
              还读不到 → **判摔落**
          · （y−2 那格平时被地板挡着，只有 y−1 是空的时候才看得见）
        """
        if not self.insp_on:
            return None
        pos = self._pos(observation)
        orient = self._orient(observation)
        if self.insp_pitch is None:
            self.insp_pitch = float(orient.get("pitch", 0.0))   # 检查前的俯仰（查完复位到这里）
        if self.insp_cell is None:
            # [我] 2026-12-02 定：**先转到最近的轴向再低头** —— 取格是轴向的（②），
            #   斜着站时射线走对角、压根进不了那一格 → 再低头也"看不到" → 误判摔落。
            #   转正以后 朝向 / g / 射线 / 目标格 四者才一致。
            _yaw0 = float(orient.get("yaw", 0.0))
            _ax = _nearest_axis(_yaw0)
            _yb = _yaw_bins(_yaw0, _ax)
            # [我] 2026-12-02 定：只有差 ≥30° 才先转正 —— 差 15° 时几何误差约 3%，
            #   不值得花 1~2 拍转（142 局光转向就花了 200+ 拍）。
            if abs(_yb) >= 2 and self.insp_turn < INSP_TURN_MAX:
                self.insp_turn += 1
                self.say(f"危险检查：先转到轴向 {_ax:.0f}°（差 {_yb * int(TURN_BIN):+d}°）再看，斜着看不准")
                act = list(NOOP)
                act[4] = 12 + max(-3, min(3, _yb))
                return act
            fx, fz = front_cell(pos, _ax)          # 已转正 → 就是脚下正对的那一列
            y0 = int(math.floor(pos[1]))
            self.insp_top = (fx, y0, fz)           # 脚踩层（空是正常的）
            self.insp_cell = (fx, y0 - 1, fz)      # 地板格
            self.insp_low = (fx, y0 - 2, fz)       # 再低一层（地板空的时候才看得见）
            self.insp_stage = 0                    # 0 = 看地板；1 = 再低头一档
            self.insp_try = 0
            self.insp_air = 0
            self.say(f"危险检查：看前方那一列的地板 {self.insp_cell}")
        tgt = self.insp_cell
        cand = (self.insp_top, tgt, self.insp_low)
        cell, name, _d = self._hit_cell(observation)
        hit = tuple(cell) if cell is not None else None
        # [我] 2026-12-01 定：**打到草 / 雪层也当安全** —— 雪原上这些薄方块没有整格碰撞盒，
        #   射线常穿过去打到更远的格，坐标对不上就被误判成"读不到 → 摔落"（run126 的 16 次里
        #   有 4 处玩家后来稳稳站上去了，全是误判）。
        if (hit is not None and self._is_thin_plant(name)
                and hit[0] == tgt[0] and hit[2] == tgt[2]
                and tgt[1] <= hit[1] <= tgt[1] + 2):
            # 坐标必须就是「前方那一列」的（草/雪层在地板那一格或它上面一两格），
            #   打到 5 米外别的草不算（[我] 2026-12-01）
            self.map.visit(tgt[0], tgt[2])
            self.map.cell(tgt[0], tgt[2])["mark"].add("实")
            self.map.cell(tgt[0], tgt[2])["tmp"] = 0
            self.say(f"危险检查：打到 {name} {hit}（草/雪层这类薄方块）→ 按可走处理")
            self._end_inspect()
            return list(NOOP)
        if hit is not None and hit in cand:
            if self._is_solid_block(name):
                self.map.visit(tgt[0], tgt[2])
                self.map.cell(tgt[0], tgt[2])["mark"].add("实")
                self.map.cell(tgt[0], tgt[2])["tmp"] = 0      # 核过能走 → 撤掉临时拦截
                self.say(f"危险检查：{hit} 读到实心 {name} → 这格可走")
            else:
                self._mark_unwalkable(cell, name)
                self.say(f"危险检查：{hit} 读到 {name} → 是水，不可以往前")
            self._end_inspect()
            return list(NOOP)

        # 读到的是**自己脚下那格**（被自己的立足方块挡住）→ 按坐标算"还能前进几拍而不跨过格子边界"
        #   （[我] 2026-11-30：前进足够多拍、把误差留在格子里就行，不要跨出去）
        if hit is not None:
            pcell = (int(math.floor(pos[0])), int(math.floor(pos[1])), int(math.floor(pos[2])))
            pfloor = (pcell[0], pcell[1] - 1, pcell[2])
            if hit == pcell or hit == pfloor:
                # [我] 2026-12-03 定：**打到水就是水** —— 不许再绕成"结论不明"。
                #   人站在水边/浅水里，向下的射线必然先撞到自己这格的水面（run150 有 30 拍、
                #   run153 一大片），这种时候结论已经很明确了：前方是水 → 不能走。
                if "water" in str(name or "") or "lava" in str(name or ""):
                    self._mark_unwalkable(tgt, name)
                    self.say(f"危险检查：{hit} 读到 {name}（水就在脚下）→ 前方是水，不可以往前")
                    self._end_inspect()
                    return list(NOOP)
                # [我] 2026-12-03 定：**脚下的草/雪层挡住射线，就随手打掉** ——
                #   它就是挡着看不见前方那一格的东西，换档没用（run153：45→60→75 三档全撞在自己那株草上）。
                if self._is_thin_plant(name) and self.insp_grass_hits < 3:
                    self.insp_grass_hits += 1
                    self.say(f"危险检查：脚下的 {name} {hit} 挡住射线 → 先打掉它"
                             f"（第 {self.insp_grass_hits} 次）")
                    act = list(NOOP)
                    act[5] = 3                       # 3 号位=攻击/挖，打掉它
                    return act
                # [我] 2026-12-03 批准：**命中自己那一列 = 换档条件之一** ——
                #   以前只有"什么都没打到"才换档（`_pick_inspect_pitch` 在后面那条分支），
                #   命中自己那列就直接进"往前挪 → 挪不动 → 结论不明"，一次档都没换过。
                #   依据 run150：命中自己那一列 35 拍（30 拍水面、4 拍雪层/草）全是这么废掉的。
                #   做法：把当前这档记成"试过"，换一档**没试过、离当前角最近**的再看，最多换 4 档。
                _cur = int(round(float(orient.get("pitch", 0.0))))
                self.insp_pitch_tried.add(_cur)
                _cands = [th for th in (75, 60, 45) if th not in self.insp_pitch_tried]
                if _cands:
                    _th = min(_cands, key=lambda th: abs(th - _cur))
                    self.insp_pitch_tried.add(_th)
                    self.say(f"危险检查：命中自己那一列 {hit}（{name}）→ 这个角度看错了，"
                             f"换一档再看（{_cur}° → {_th}°）")
                    act = list(NOOP)
                    act[3] = 12 + int(round((_th - _cur) / int(TURN_BIN)))
                    return act
                yaw_r = math.radians(float(orient.get("yaw", 0.0)))
                dx, dz = -math.sin(yaw_r), math.cos(yaw_r)
                gaps = []
                for p_axis, d in ((pos[0], dx), (pos[2], dz)):
                    if abs(d) < 1e-6:
                        continue
                    nb = math.floor(p_axis) + (1 if d > 0 else 0)
                    gaps.append((nb - p_axis) / d)
                gap = min([g for g in gaps if g > 0] or [0.0])
                # 精确版（[我] 2026-11-30）：按坐标算"还能走几拍"，
                #   目标是停在离边界 0.25 格处（> 1 拍步长，不会跨出去）
                step_len = 0.12                     # 走路约 8.5 拍/格；下面用实测值覆盖
                if self.prev is not None:
                    _sd = math.hypot(pos[0] - self.prev[0], pos[2] - self.prev[1])
                    if _sd > 0.02:
                        step_len = _sd
                keep = 0.25
                n_ticks = int((gap - keep) / step_len) if step_len > 0.02 else 0
                self.insp_nudge += 1
                if n_ticks <= 0 or self.insp_nudge > 6:
                    # [我] 2026-12-01 定：**结论不明就是危险** —— 不许按原判断放行
                    self._mark_unwalkable(self.insp_cell, "")
                    self.say(f"危险检查：离边界 {gap:.2f} 格、一拍走 {step_len:.2f} 格"
                             f" → 还能走 {max(0, n_ticks)} 拍，站住也看不到 → 结论不明，按危险拦下")
                    self._end_inspect()
                    return list(NOOP)
                self.say(f"危险检查：读到的是脚下那格 {hit}（被自己挡住）→ 按坐标还能走 "
                         f"{n_ticks} 拍（离边界 {gap:.2f}，一拍 {step_len:.2f}）")
                self.insp_cell = None          # 按新位置重算前方那一列
                self.insp_top = None
                self.insp_low = None
                self.insp_stage = 0
                self.insp_try = 0
                self.insp_air = 0
                return [1, 0, 0, 12, 12, 0, 0, 0]   # 前进 1 拍（约 0.12 格），不改朝向/俯仰

        # 瞄准「地板格中心」；第 2 阶段改瞄再低一层那一格
        #   [我] 2026-12-02 定：**按 g 用几何挑档**，去掉原来"上限角 atan(眼高/g)−5、
        #   再按 15° 向下取整"那条限制 —— 它把 75° 夹回 60°，而缓坡上「前方低一层」
        #   恰恰只有 75° 看得到（60° 会越过那一格、打到 1.5 米外，于是被判"读不到→摔落"）。
        _stage_tgt = self.insp_cell if self.insp_stage == 0 else (self.insp_low or self.insp_cell)
        pb = self._pick_inspect_pitch(pos, orient, _stage_tgt)
        if pb is None and self.insp_shift < INSP_SHIFT_MAX:
            # 窄缝（约 0.43~0.51 格宽）：这个站位怎么算都看不到前方那一列
            #   → **先往前挪 1 拍改变 g**（[我] 2026-12-02 定）。
            #   安全界：窄缝下界 0.434，挪 2 拍最多 0.56 格，中心越界 0.13 < 踩空阈值 0.3 → 站得住；
            #   再兜一条"g < 0.10 就不挪"，任何情况都不越界。
            _g = self._front_gap(pos, float(orient.get("yaw", 0.0)))
            if _g >= 0.10:
                self.insp_shift += 1
                self.say(f"危险检查：这个站位看不到前方那一列（离边界 {_g:.2f} 格）"
                         f"→ 往前挪 1 拍换站位（第 {self.insp_shift} 拍）")
                self.insp_cell = None
                self.insp_top = None
                self.insp_low = None
                self.insp_stage = 0
                self.insp_try = 0
                self.insp_air = 0
                return [1, 0, 0, 12, 12, 0, 0, 0]      # 前进 1 拍，不改朝向/俯仰
        if pb is not None and pb != 12:
            self.insp_try += 1
            limit = 8 if self.insp_stage == 0 else 4
            if self.insp_try > limit:
                # [我] 2026-12-01 定：**结论不明就是危险** —— 两档都判危险，不再"保留原判断"
                if self.insp_stage == 0:
                    self._mark_unwalkable(tgt, "")
                    self.say(f"危险检查：{limit} 拍没对准前方那一列 → 结论不明，按危险拦下")
                else:
                    self._fall_verdict(tgt)
                self._end_inspect()
                return list(NOOP)
            act = list(NOOP)
            act[3] = pb
            return act

        # 已经对准：第 1 阶段读不到 → 再低头一档看低了多少
        if self.insp_stage == 0:
            self.say(f"危险检查：地板 {tuple(tgt)} 读不到 → 说明前方低了一层，再低头一档看看")
            self.insp_stage = 1
            self.insp_try = 0
            self.insp_air = 0
            return list(NOOP)

        # 第 2 阶段已对准仍读不到（低两层以上 / 打到别的列）→ 判摔落
        self.insp_air += 1
        if self.insp_air < 2:
            return list(NOOP)              # 连续两拍都读不到才算
        self._fall_verdict(tgt)
        self._end_inspect()
        return list(NOOP)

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
        """沿方位走 limit 格、逐格查地图：这一段**有水**（猜的也算）或**核对过的坠落** → 到不了。

        [我] 2026-11-29：**锁定的树不能在水对岸** —— 所以这里对水不看"有没有核对过"。
        limit 由调用方限制在 8 格内（精度红线：8 格外的地图只算大概，不能判能不能走）。
        """
        rad = math.radians(yaw)
        dx, dz = -math.sin(rad), math.cos(rad)
        for i in range(1, max(1, int(limit)) + 1):
            if self.map.water_between(pos[0] + dx * i, pos[2] + dz * i, self.step_no):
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
        # [我] 2026-12-05：**刚放弃的那棵树不参与挑选**（同方位 ±20°）
        _kept = [f for f in cands if not self._is_skipped_tree(yaw=float(f["yaw"]))]
        if _kept:
            cands = _kept
        # [我] 2026-12-05 定：**刚被水逼回来的那个方位，这段时间不选** ——
        #   否则退回岸上立刻又选回同一片水（pick46 里退完马上又朝 325° 那片水走）。
        _av = getattr(self, "avoid_yaw", None)
        _au = int(getattr(self, "avoid_until", 0))
        if _av is not None and int(getattr(self, "step_no", 0)) < _au:
            _rest = []
            for f in cands:
                _d = abs((float(f["yaw"]) - _av + 540.0) % 360.0 - 180.0)
                if _d > 45.0:
                    _rest.append(f)
            if _rest:
                self.say(f"选树：跳过刚被水逼回来的方位 {_av:.0f}°（还有 {_au - int(self.step_no)} 格保护）")
                cands = _rest
        for f in cands:
            f["reachable"] = self._path_ok(pos, f["yaw"], min(f["band"][0], FACT_RANGE))
        # [我] 2026-12-05 定：**同方向上比远近，判断树是不是在水对面** ——
        #   水的"近端距离"比树的"近端距离"更近 → 水在前、树在后 → 树在水对面 → 不锁。
        wet = []
        for f in self.map.faces:
            if f["kind"] == "水":
                wet.append((float(f["yaw"]), float(f["band"][0])))

        def _wet(f):
            if not wet:
                return False
            _y = float(f["yaw"])
            _near = float(f["band"][0])
            for _wy, _wnear in wet:
                if (abs((_y - _wy + 540.0) % 360.0 - 180.0) <= 30.0
                        and _wnear < _near - 1.0):
                    return True
            return False

        ok = [f for f in cands if f["reachable"]]
        pool = ok if ok else cands
        dry = [f for f in pool if not _wet(f)]
        if dry and len(dry) < len(pool):
            self.say(f"选树：跳过 {len(pool) - len(dry)} 棵「隔着一片水」的树，"
                     f"在 {len(dry)} 棵干地上选")
        if dry:
            pool = dry
        return min(pool, key=lambda f: f["band"][0])

    def _center_nudge(self, pos, yaw):
        """起跳前先回到本格中心（[我] 2026-12-02 定）。

        玩家身体半宽 0.3 格；贴边起跳时半个身子压在相邻格里，旁边那格只要有树叶/方块
        就把上升挡住 —— 实测 38 次跳跃里 8 次起跳偏移 ≥0.30（最贴的一次 0.48）。
        返回 None = 已在中心附近，可以跳；否则返回"朝中心挪一格"的动作。
        """
        cx = math.floor(float(pos[0])) + 0.5
        cz = math.floor(float(pos[2])) + 0.5
        ex, ez = cx - float(pos[0]), cz - float(pos[2])
        if max(abs(ex), abs(ez)) <= CENTER_TOL:
            return None
        rad = math.radians(float(yaw))
        fx, fz = -math.sin(rad), math.cos(rad)      # 前
        rx, rz = -math.cos(rad), -math.sin(rad)     # 右
        fwd = ex * fx + ez * fz
        rgt = ex * rx + ez * rz
        act = list(NOOP)
        if abs(fwd) >= abs(rgt):
            act[0] = 1 if fwd > 0 else 2            # 前进 / 后退
        else:
            act[1] = 2 if rgt > 0 else 1            # 右移 / 左移
        if self._cen_said != (cx, cz):
            self._cen_said = (cx, cz)
            self.say(f"起跳前先回本格中心：偏移 x{ex:+.2f} z{ez:+.2f}（> {CENTER_TOL}）→ 先挪一下")
        return act

    def _maybe_jump(self, observation, act):
        """自动跳跃：开着、这一下是**前进**、且准心不是正指"身前一列头部那格" → 改成「前进+跳」。

        [我] 2026-12-01：模型自己选的前进（0 号组）以前不走这里，撞台阶只能干顶着走
        （run134 在湖岸顶着水连按 85 拍、整局 0 次跳跃）。现在本地前进和模型前进都走这条。
        贴脸两格墙/树干（准心正中身前头部那格）不跳，跳也上不去。
        """
        if not self.auto_jump or not act or act[0] != 1:
            return act
        _pos = self._pos(observation)
        _fx, _fz = front_cell(_pos, float(self._orient(observation).get("yaw", 0.0)))
        _fy = int(math.floor(_pos[1])) + 1          # 身前一列头部那格
        _c, _n, _d = self._hit_cell(observation)
        if _c is not None and tuple(_c) == (_fx, _fy, _fz):
            return act                              # 贴脸两格墙/树干 → 跳也上不去
        _cen = self._center_nudge(_pos, float(self._orient(observation).get("yaw", 0.0)))
        if _cen is not None:
            return _cen                            # [我] 2026-12-02：先回本格中心再起跳
        out = list(act)
        out[2] = 1                                  # 2 号位 = 跳（动作数组 8 位：[前, 平移, 跳, 俯仰, 偏航, 攻击, ?, ?]）
        return out

    def _walk_forward(self, observation):
        """发「前进一格」；自动跳跃开着就统一走 `_maybe_jump` 判一次。

        [我] 2026-12-01：以前只接在 W2 的动作组上 → A 的探索/绕行全程不跳（run116 一整局 0 次跳跃）。
        """
        return self._maybe_jump(observation, list(FORWARD))

    def _retreat_start(self, cells=None):
        """⑧ 进入退路模式：沿"走过的格子"往回退 RETREAT_CELLS 格（[我] 2026-12-03 定）。

        依据 run161：卡在湖岸死角，每次只退 1 格 → 立刻回原方向又撞上，退 134 次没挪出 10 格。
        原路是走过的格子（安全的），退到那里再重新选方向，比"原地打转"靠谱。
        cells：这一次退多少格（[我] 2026-12-05：换路时越退越远 3/6/9 格）。
        """
        if self.retreat_left > 0:
            return
        if len(self.trail) < 2:
            return
        self._ret_w_said = False        # [我] 2026-12-05：每次新退路都重新判断"是否在水里"
        _n = int(cells) if cells is not None else RETREAT_CELLS
        k = max(0, len(self.trail) - 1 - _n)
        self.retreat_to = self.trail[k]
        # [我] 2026-12-03 批准（A）：拍数按**距离**给足，别再一刀切 30 拍。
        #   依据 world-1ap4rniy（seed46，树阶段 2500 步 0 原木）：从 (123,62,198) 退回 (124,189)
        #   有 9 格，实测约 0.22 格/拍 → 需要 41 拍，而原来只给 RETREAT_MAX_TICKS=30 拍，
        #   必然走不到；走到一半额度用完就把"退路"悄悄撤销，接着又原地打转。
        _p = self.prev if self.prev is not None else (self.retreat_to[0] + 0.5, self.retreat_to[1] + 0.5)
        _need = math.hypot(self.retreat_to[0] + 0.5 - float(_p[0]),
                           self.retreat_to[1] + 0.5 - float(_p[1]))
        self.retreat_left = max(RETREAT_MAX_TICKS, int(_need / 0.18) + 10)
        # 退路优先：把同时开着的绕行 / 动作组全部作废，否则下一拍会被它们抢走
        self.a_det_ang = None
        self.a_det_bad = set()
        self.b_det_ang = None
        self.b_det_bad = set()
        self.b_det_ext = False
        self.side_want = None
        self.group = None
        # [我] 2026-12-03 定：扇区是**客观方向**，不清它 —— 走不通就给它记 1 次失败，
        #   由 pick 自己决定下次换不换（"12 个扇区全是湖"是不可能的事，原路返回才是出路）。
        if self.sector is not None:
            self.sectors[self.sector]["fail"] += 1
        self.say(f"卡住 → 沿原路往回退到 {self.retreat_to}（最多 {self.retreat_left} 拍），再重新看方向")

    def _retreat_step(self, observation):
        """退路模式：朝"原路上那一格"转过去、走过去。返回 None = 退完了（交回正常流程）。"""
        if self.retreat_left <= 0 or self.retreat_to is None:
            return None
        pos = self._pos(observation)
        yaw = float(self._orient(observation).get("yaw", 0.0))
        # [我] 2026-12-03 定：**退路上看到树就捡** —— 来的时候只朝前找，路边的树全漏了。
        _cell0, _name0, _dist0 = self._hit_cell(observation)
        if (str(_name0 or "") in WOODS and _dist0 is not None
                and float(_dist0) <= SWEEP_READ):
            self.retreat_left = 0
            self.retreat_to = None
            self.has_tree = True
            self.tree_miss_n = 0
            self.tree_yaw = yaw
            self.lock_band = "近"
            self.lock_target = (int(_cell0[0]), int(_cell0[2])) if _cell0 else None
            self.approach_bad = 0
            self.last_ask_pos = None
            self.say(f"退路上准心打到木头 {_cell0}（{float(_dist0):.2f} 米）→ 取消退路，锁这棵")
            return None
        tx = float(self.retreat_to[0]) + 0.5
        tz = float(self.retreat_to[1]) + 0.5
        dx, dz = tx - float(pos[0]), tz - float(pos[2])
        d = math.hypot(dx, dz)
        self.retreat_left -= 1
        if d < 0.7 or self.retreat_left <= 0:
            self.retreat_left = 0
            self.retreat_to = None
            self.group = None
            self.say("退路走完 → 重新选方向")
            return None
        act = list(NOOP)
        want = math.degrees(math.atan2(-dx, dz)) % 360.0
        yb = _yaw_bins(yaw, want)
        # [我] 2026-12-05 定：**退路时人在水里 → 后退也带跳**（水里光退容易陷住）
        _cw = (int(math.floor(float(pos[0]))), int(math.floor(float(pos[2]))))
        _in_w = (str(_name0 or "") and "water" in str(_name0)
                 and _dist0 is not None and float(_dist0) <= 1.5
                 and _cell0 is not None
                 and int(_cell0[0]) == _cw[0] and int(_cell0[2]) == _cw[1])
        if abs(yb) > 0:
            act[4] = 12 + max(-3, min(3, yb))
        else:
            act[0] = 1
            if _in_w:
                act[2] = 1
                if not getattr(self, "_ret_w_said", False):
                    self._ret_w_said = True
                    self.say("退路上人在水里 → 后退改成「后退+跳」")
        return act

    def _corner_escape(self):
        """卡住时的**本地脱困**（[我] 2026-11-29 定：只后退，不转向；并把"这里前进会卡住"告诉模型）。

        退一格 + 记一条提示，下一次决策时把「那个方向前进会卡住、而且危险」说给模型听。

        [我] 2026-12-03 批准：卡住不再"钉死同一个方向" ——
          绕行挑边时会先扣掉「这一格试过不行」的边（`side_bad_memo`），
          左右都试过不行就**立刻原路回退**（见 `_a_detour_start` / `_b_detour_start`）。
          依据 world-u2rgvncd：同一格反复「卡住 → 后退 → 还是往左绕」300 拍。
        """
        self.corner_esc += 1
        self.side_pending = True                # ④ 退完这一格，下一拍问模型往哪边绕
        # [我] 2026-12-05 定：**记住这一边不行就够了** —— 卡住就说明上一回给的边走不通：
        #   把那一侧记进"这一格往这边不行"（side_bad_memo），并把答案换成另一侧。
        #   注意：**这里不弃树**（弃树只在"连续多组走不动 / 否决太多次 / 树漏报"这些地方发生）。
        _p = self.prev or (0.0, 0.0)
        _ppos = (float(_p[0]), 0.0, float(_p[1]))      # 传 3 元组：里面只取 x / z
        _cell = (int(math.floor(_ppos[0])), int(math.floor(_ppos[2])))
        _memo = getattr(self, "side_memo", {})
        _last = _memo.get(_cell)
        if _last:                               # 上一次给的边，事实证明走不通 → 记住
            self._note_side_bad(_ppos, _last)
            _other = "右" if _last == "左" else "左"
            _memo[_cell] = _other
            self.side_want = None
            self.say(f"这一格往{_last}卡住了 → 记下这一边不行，这次改往{_other}")
        # ⑧ 只有在**同一片地方连续卡 RETREAT_AFTER 次**（真的脱不了困）时才原路返回
        if self.stuck_same >= RETREAT_AFTER:
            self._retreat_start()
        self.corner_note = ("**⚠ 刚才往那边走卡住了**：连续 9 拍一点没动，而且那个方向有危险。"
                            "**别再直接往那个方向前进**：要么用 4~9 转向换个方向，要么继续后退绕开。")
        self.say(f"卡住 → 本地后退一格（第 {self.corner_esc} 次）")
        return [2, 0, 0, 12, 12, 0, 0, 0]      # 0 号位=2 后退

    def _ask_side(self, observation):
        """④ 退完一格，问模型"往哪边绕"（[我] 2026-12-03 定）。

        只给画面 + 一句「往亮的方向、往户外走」，**不给准心读数、不给左右两格的事实** ——
        让它靠"亮不亮、是不是户外"来选，避免往矿洞里拐。
        同一格只问一次（`side_memo`），再卡就用上次的答案；答不出就留在 None，由本地左先右后兜底。
        """
        pos = self._pos(observation)
        cell = (int(math.floor(float(pos[0]))), int(math.floor(float(pos[2]))))
        if cell in self.side_memo:
            side = self.side_memo[cell]
            if side:
                self.side_want = side
                self.say(f"这一格上次问过了 → 还是往{side}绕")
            else:
                self.say("这一格上次模型就没给出左右 → 直接按左先右后兜底，不再问")
            return
        raw = str(self._call(SIDE_PROMPT, observation.get("image_jpeg_base64")) or "")
        side = None
        for ch in raw:
            if ch in ("左", "右"):
                side = ch
                break
        self.side_memo[cell] = side               # 答不出也记下来：同一格不再重复问
        if side is None:
            self.say(f"模型没给出左/右（回的是 {(raw or '').strip()[:20]!r}）→ 本地按左先右后兜底")
            return
        self.side_want = side
        self.say(f"模型裁决：往{side}绕（往亮处 / 往户外）")

    # ── T4：跳了也没用 → 分清是"前方墙"还是"头顶被压"（[我] 2026-12-01 定）──
    def _t4_finish(self):
        self.t4_stage, self.t4_hits = None, 0
        self.aj_n, self.auto_jump = 0, False
        self.jump_fails = 0
        self.jump_base, self.jump_rose = None, False

    def _t4_restart(self):
        """判出来"既不是前方实心、也不是头顶被压"→ 清零、再让他跳几次（[我] 2026-12-01 定）。"""
        self.say("T4：既不是前方实心、也不是头顶被压 → 再跳几次试试")
        self.t4_stage, self.t4_hits = None, 0
        self.jump_fails = 0
        self.jump_base, self.jump_rose = None, False
        self.aj_n = AUTOJUMP_TICKS - 1
        self.auto_jump = True

    def _t4_switch_way(self, pos, yaw):
        """换方向绕（[我] 2026-12-01 定：都改成转到最近的轴再走，每格先核）；两侧都不行 → 后退一格。"""
        self._t4_finish()
        if self.has_tree:
            self.b_det_base = yaw
            self.b_det_bad = set()
            self.b_det_asked = False
            if self._b_detour_start(yaw, pos):
                self.group = None
                return list(NOOP)
        else:
            ang = self._a_detour_start(
                pos, self.sector * 30.0 if self.sector is not None else yaw)
            if ang is not None:
                self.a_det_ang = ang
                return list(NOOP)
        self.say("T4：两侧都核过不能走 → 后退一格")
        return self._corner_escape()

    def _t4_found(self, cell, name, pos, yaw):
        """确认这一格挡路：树叶 → 打掉（打不破就"先不管这一格"、**不封路**）；
        其他实心 → 标记走不通，再换方向绕。"""
        if name in LEAVES:
            if self.t4_hits < LEAF_MAX_HITS:
                self.t4_hits += 1
                self.say(f"T4：树叶 ({cell[0]},{cell[1]},{cell[2]}) 挡路 → 打掉（第 {self.t4_hits} 拍）")
                return self._lock_mine(cell)
            # [我] 2026-12-01 定（乙）：打不破就"先不管这一格"—— 不封路、不标记，只换方向
            self.leaf_stuck.add(tuple(cell))
            self.say(f"T4：树叶 {cell} 打 {LEAF_MAX_HITS} 拍没破 → 先不管这一格（不标记），换方向")
            return self._t4_switch_way(pos, yaw)
        self._mark_unwalkable(cell, name)
        self.say(f"T4：({cell[0]},{cell[1]},{cell[2]}) 是 {name} 挡路 → 标记走不通，换方向绕")
        return self._t4_switch_way(pos, yaw)

    def _t4_step(self, observation):
        """T4 检查（[我] 2026-12-01 口述）：

        ① 平视看**紧邻自己前方那一格**（眼睛那层）：
             是实心 → 树叶打掉；其他标记"走不通"再换方向绕
             不是那格（打空 / 命中更远处的格）→ 用"高度有没有变化"进 ②
        ② 抬头看**自己头顶正上方那一格**（脚底 +2）：
             树叶打掉；其他实心 → 标记"此路不通"再绕；也是空 → 再跳几次
        """
        pos = self._pos(observation)
        orient = self._orient(observation)
        yaw = float(orient.get("yaw", 0.0))
        pitch = float(orient.get("pitch", 0.0))
        cell, name, _dist = self._hit_cell(observation)

        if self.t4_stage is None:
            self.t4_stage, self.t4_hits = "look", 0
            self.say("T4：跳了也没走 → 先平视看紧邻前方那一格")

        # ── ① 平视看紧邻自己前方那一格（眼睛那层）──
        if self.t4_stage == "look":
            if abs(pitch) > 2.0:
                act = list(NOOP)
                act[3] = self._pitch_act(observation, 0.0)
                return act
            fx, fz = front_cell(pos, yaw)       # ② 沿轴向那一列
            fy = int(math.floor(pos[1])) + 1
            if cell is not None and tuple(cell) == (fx, fy, fz) and self._is_solid_block(name):
                return self._t4_found((fx, fy, fz), name, pos, yaw)
            self.t4_stage, self.t4_hits = "up", 0
            self.say("T4：前方那格不是实心 → 抬头看头顶那一格")

        # ── ② 抬头看自己头顶正上方那一格（脚底 +2）──
        tx = int(math.floor(pos[0]))
        ty = int(math.floor(pos[1])) + 2
        tz = int(math.floor(pos[2]))
        yb, pb = _bins_to_point(pos, orient, (tx + 0.5, ty + 0.5, tz + 0.5))
        if yb != 0 or pb != 12:
            act = list(NOOP)
            act[3] = pb
            act[4] = 12 + max(-2, min(2, yb))
            return act
        if cell is not None and tuple(cell) == (tx, ty, tz) and self._is_solid_block(name):
            return self._t4_found((tx, ty, tz), name, pos, yaw)
        self._t4_restart()
        return list(NOOP)

    def _cell_key(self, pos):
        return (int(math.floor(float(pos[0]))), int(math.floor(float(pos[2]))))

    def _note_side_bad(self, pos, side):
        """记下「在这一格，往这一边绕不行」（[我] 2026-12-03 批准）。

        [我] 2026-12-05 改：**带时效** —— 记的是"多少步之前试过不行"，
        超过 SIDE_BAD_TTL 步就作废。原来记成永久，结果同一格一旦两边都记过，
        以后每次卡住都立刻"弃树"，tree56 因此丢了 66 棵树。
        """
        if not side:
            return
        key = self._cell_key(pos)
        memo = self.side_bad_memo.setdefault(key, {})
        memo[side] = int(getattr(self, "step_no", 0))
        if len(self.side_bad_memo) > 300:          # 只留最近用到的，防止无限增长
            self.side_bad_memo.pop(next(iter(self.side_bad_memo)))

    def _side_bad_here(self, pos):
        memo = self.side_bad_memo.get(self._cell_key(pos)) or {}
        _now = int(getattr(self, "step_no", 0))
        # [我] 2026-12-05：兼容旧探针把 memo 设成 set 的情况（不许因为类型不对方就崩）
        if not hasattr(memo, "items"):
            return set(memo or ())
        return {s for s, t in memo.items() if _now - int(t) <= SIDE_BAD_TTL}

    def _a_detour_start(self, pos, base_ang):
        """A 的绕行（[我] 2026-12-01 定）：被核对过的格子挡住 → 转到最近的轴，往外走 DET_CELLS 格。

        只挑"地图上没被核对过不行"的侧；**每一格能不能走，都由下一拍的低头核对决定**。
        返回绕行方向角（轴向）；None = 两侧都已经不行。
        """
        _sides = _axial_detour(base_ang)
        if self.side_want:                      # ④ 模型裁决的边优先（[我] 2026-12-03 定）
            _sides = sorted(_sides, key=lambda x: 0 if x[0] == self.side_want else 1)
        skipped_bad = False
        for side, ang2 in _sides:
            # [我] 2026-12-05 定（统一）：**只按「当前格的左右」判**，不再看按左/右记、
            #   跟位置无关的 a_det_bad 旧账（与 B 链同一处修正）。
            if side in self._side_bad_here(pos):      # 这一格往这边试过不行 → 换边
                skipped_bad = True
                continue
            fx, fz = front_cell(pos, ang2)      # ② 沿轴向那一格
            if self.map.blocked(fx + 0.5, fz + 0.5, self.step_no, pos):
                continue
            self.a_det_side = side
            self.a_det_need = DET_CELLS
            self.say(f"被挡 → 往{side}转成轴向 {ang2:.0f}° 绕（往外走 {DET_CELLS} 格，每格先核）")
            self.side_want = None               # 用完就清
            return ang2
        self.side_want = None
        if skipped_bad:
            # [我] 2026-12-03 批准：左右都试过不行 → **立刻原路回退**，不再原地重试
            self.say("左右两侧在这一格都试过不行 → 立刻原路回退")
            self._retreat_start()
        return None

    def _moved_since_last_snap(self, pos):
        """上一次拍照之后挪了几格（还没拍过 → 当作挪得很远）。"""
        if self.last_snap_pos is None:
            return 1e9
        return math.hypot(float(pos[0]) - self.last_snap_pos[0],
                          float(pos[2]) - self.last_snap_pos[1])

    def _moved_in_sector(self, pos):
        """进入当前扇区之后挪了几格（没记过 → 当作挪得很远）。"""
        if self.sector_pos is None:
            return 1e9
        return math.hypot(float(pos[0]) - self.sector_pos[0],
                          float(pos[2]) - self.sector_pos[1])

    def _sector_fail(self, pos, msg):
        """给当前扇区记 1 次失败、换下一个 —— 但**人没挪动时不许这么算账**。

        [我] 2026-12-03 批准（③）：run134 里人一直卡在 (-266,-118) 没动，扇区却一路数到 57 个，
        每换一个扇区还要拍照。现在：同一扇区里挪不到 SECTOR_MOVE_MIN 格 → 先走**已批准的本地后退一格**，
        连续 SECTOR_STUCK_MAX 次才放行换扇区（保证永远不会真的卡死）。
        """
        if self.sector_stuck < SECTOR_STUCK_MAX and self._moved_in_sector(pos) < SECTOR_MOVE_MIN:
            self.sector_stuck += 1
            self.a_det_bad = set()
            self.a_det_ang = None
            self.a_det_asked = False
            self.say(f"人在原地（扇区内挪不到 {SECTOR_MOVE_MIN:.0f} 格）→ 先不记扇区失败、不换扇区"
                     f"（第 {self.sector_stuck}/{SECTOR_STUCK_MAX} 次），本地后退一格")
            return self._corner_escape()
        if self.sector is not None:
            self.sectors[self.sector]["fail"] += 1
        self.sector = None
        self.a_det_bad = set()
        self.say(msg)
        return list(NOOP)

    def _veto_bump(self, fx, fz, pos):
        """⑤ 复核（[我] 2026-12-03 定）：同一格被否决到 VETO_RECHECK 次 → 撤掉"永久封"，重新核一次。

        依据 run151：前方和左右三格同时被标"核对过是水/危险"，人原地否决 106 次才烧光步数；
        这些标记是低头核对过的（步号 0 = 永久有效），但**核对本身会错**（run135 里有 19 格被判
        摔落、玩家后来真站上去了）。所以否决够次数就让位一次，宁可再核一遍。
        返回 True = 这一拍该去复核（调用方负责发起核对）。
        """
        key = (int(fx), int(fz))
        self.veto_n[key] = self.veto_n.get(key, 0) + 1
        if self.veto_n[key] < VETO_RECHECK or self.insp_on:
            return False
        self.veto_n[key] = 0
        c = self.map.cell(key[0], key[1])
        c["step"] = self.step_no          # 不再"永久有效"
        c["mark"].discard("验")
        c["tmp"] = 0
        self.say(f"({key[0]},{key[1]}) 这一格已经被否决 {VETO_RECHECK} 次 → "
                 f"撤销永久封，重新低头核一次")
        return True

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
                # [我] 2026-11-29（甲）：猜出来的水/危险**不封路**，只给这个方向降权
                if self.map.suspect(tx, tz, self.step_no):
                    score += 3.0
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
            self.sector_pos = (float(pos[0]), float(pos[2]))   # ③ 记下进扇区时的位置
            self.sector_stuck = 0
            self.a_det_ang = None               # 换扇区 → 绕行作废
            self.a_det_bad = set()
            self.a_det_asked = False
            if best != self.last_snap_sector:     # [我] 2026-11-29：只有真的换了新扇区才拍
                self.last_snap_sector = best
                # [我] 2026-12-03 批准（②）：人还在原地就别拍 —— 画面没变，拍了也是白问。
                #   run134 就是 57 个扇区各拍一张、每张问 3 遍把预算烧光的。
                if self._moved_since_last_snap(pos) >= SNAP_MOVE_MIN:
                    self.tr_force = "到扇区边界"  # #9 ④：换扇区就当边界，立刻拍一拍
            self.say(f"开始扇区 {best}（{best * 30}°）")

        ang = self.sector * 30.0
        if self.a_det_ang is not None:          # 绕行中：目标角临时用绕行方向
            ang = self.a_det_ang

        radius = self.RADII[self.radius_i]
        left = radius - self.accum
        if left <= 2.0:
            self.sectors[self.sector]["done"] = self.accum
            self.sector = None
            self.a_det_ang = None
            self.a_det_bad = set()
            self.a_det_asked = False
            if all(s["done"] > 0 or s["fail"] >= 4 for s in self.sectors):
                self.radius_i = min(len(self.RADII) - 1, self.radius_i + 1)
                self.sectors = [{"done": 0.0, "fail": 0} for _ in range(12)]
                self.say(f"12 扇区探完 → 半径扩到 {self.RADII[self.radius_i]:.0f} 格")
            return list(NOOP)

        yb = _yaw_bins(yaw, ang)
        # [我] 2026-12-01 定：绕行是**轴向走**，所以必须正对那条轴（差 15° 都先转正再走）
        if abs(yb) > (0 if self.a_det_ang is not None else 1):
            act = list(NOOP)
            act[4] = 12 + yb
            return act

        # ── 绕行中（[我] 2026-12-01 定，改轴向）：转到最近的轴 → **每一格都先核** → 走满 DET_CELLS 格才回头 ──
        if self.a_det_ang is not None:
            fx, fz = front_cell(pos, ang)       # ② 沿轴向那一格
            c = self.map.cell(fx, fz)
            if self.map.blocked(fx + 0.5, fz + 0.5, self.step_no, pos):
                self.say(f"绕行那一格 ({fx},{fz}) 核过是水/危险 → 换另一侧")
                self.a_det_bad.add(self.a_det_side)
                self._note_side_bad(pos, self.a_det_side)   # 按格记住：这边试过不行
                self.a_det_ang = self._a_detour_start(pos, self.sector * 30.0)
                self.a_det_asked = False
                if self.a_det_ang is None:
                    return self._sector_fail(
                        pos, "两侧都核过不能走 → 给这个扇区记 1 次失败，换下一个")
                return list(NOOP)
            if "实" in c["mark"] or c["visit"]:
                self.a_det_need = max(0, self.a_det_need - 1)
                self.say(f"绕行那一格 ({fx},{fz}) 核过是实心 → 走 1 格（还差 {self.a_det_need} 格）")
                self.a_veto_run = 0
                self.accum += 1.0 / 8.5
                if self.a_det_need <= 0:
                    # [我] 2026-12-03 定：**走满 DET_CELLS 不马上回头**，再沿同方向走 DET_EXTRA 格。
                    #   只绕 2 格就回原方向，等于"挪两格又撞同一面墙"（run158 画面：顶着土墙 900 拍）。
                    if not self.a_det_ext:
                        self.a_det_ext = True
                        self.a_det_need = DET_EXTRA
                        self.say(f"往外走了 {DET_CELLS} 格 → 还没出去，沿这个方向再走 {DET_EXTRA} 格")
                    else:
                        self.a_det_ang = None
                        self.a_det_bad = set()
                        self.a_det_asked = False
                        self.a_det_ext = False
                        self.say(f"一共往外走了 {DET_CELLS + DET_EXTRA} 格 → 转回原方向")
                act = self._walk_forward(observation)
                act[4] = 12 + yb
                return act
            if self.a_det_asked:
                self.say(f"绕行那一格 ({fx},{fz}) 核不出结论 → 换另一侧")
                self.a_det_bad.add(self.a_det_side)
                self._note_side_bad(pos, self.a_det_side)
                self.a_det_ang = self._a_detour_start(pos, self.sector * 30.0)
                self.a_det_asked = False
                if self.a_det_ang is None:
                    return self._sector_fail(
                        pos, "两侧都核不出/不能走 → 给这个扇区记 1 次失败，换下一个")
                return list(NOOP)
            # 还没核过 → 触发危险检查（下一拍 step() 的 ④' 会跑）
            self.a_det_asked = True
            self.insp_on = True
            self.insp_cell = None
            self.insp_top = None
            self.insp_low = None
            self.insp_stage = 0
            self.insp_nudge = 0
            self.insp_try = 0
            self.insp_air = 0
            self.say(f"绕行前先低头核前方一格 ({fx},{fz})")
            return list(NOOP)

        # 走路安全（能不能迈这一步只看核对过的格子）
        cell, name, dist = self._hit_cell(observation)
        # [我] 2026-12-02 定：按**轴向取格**（和核对、front_cell 一致）
        _fx, _fz = front_cell(pos, ang)
        nx, nz = float(_fx) + 0.5, float(_fz) + 0.5
        # [我] 2026-11-29（乙）：**否掉的只是这一格** —— 不换扇区、不拍照；
        #   连续否决 3 次才给当前扇区记 1 次失败；然后转到最近的轴往外绕（下一拍先核那一格）。
        if self.map.blocked(nx, nz, self.step_no, pos):
            if self._veto_bump(nx, nz, pos):      # ⑤ 复核：否决够次数就重新核一次
                self._start_inspect(f"复核被否决过的 ({int(math.floor(nx))},{int(math.floor(nz))})")
                return list(NOOP)
            self.a_veto_run += 1
            self.say(f"下一格 ({int(math.floor(nx))},{int(math.floor(nz))}) 核对过是水/危险"
                     f" → 这拍不迈（连续第 {self.a_veto_run} 次）")
            if self.a_veto_run >= 3:
                self.sectors[self.sector]["fail"] += 1
                self.a_veto_run = 0
                self.say(f"连续否决 3 次 → 扇区 {self.sector} 记 1 次失败")
            self.a_det_bad = set()
            self.a_det_ang = self._a_detour_start(pos, ang)
            self.a_det_asked = False
            if self.a_det_ang is None:
                return self._sector_fail(
                    pos, "两侧都已经核过不能走 → 给这个扇区记 1 次失败，换下一个")
            return list(NOOP)

        self.a_veto_run = 0
        # [我] 2026-12-03 定：**正常前进不再"先核一眼"** —— 只在①感知报了水/危险/悬崖、
        #   ②被否决/绕行/卡住 时才低头核对。以前每迈一格都核一次，雪原上一格一停
        #   （run157 一段就核了 121 次，光转头低头就 400 拍）。
        if self.walk_left <= 0:
            self.walk_left = int(min(self.SEG, left) * 8.5)
        self.walk_left -= 1
        self.accum += 1.0 / 8.5
        act = self._walk_forward(observation)
        act[4] = 12 + yb
        return act

    # ── 感知（第 2 条 ①）────────────────────────────────────────────
    def _perceive(self, observation, first=False):
        self.last_snap_step = self.step_no      # 记下最近一次拍照的步号（卡住拍照限频用）
        pos = self._pos(observation)
        self.last_snap_pos = (float(pos[0]), float(pos[2]))   # 记下拍照时站的位置（②"原地不拍"用）
        orient = self._orient(observation)
        yaw = float(orient.get("yaw", 0.0))
        # 甲（[我] 2026-12-02 定）：每问一次就结算一次"朝树方位的净前进量"
        #   —— 绕行/横移不改变这个投影，只有真的在打转、撞墙才会连续不前进。
        if self.has_tree and self.tree_yaw is not None and self.last_ask_pos is not None:
            _rad = math.radians(float(self.tree_yaw))
            _fx, _fz = -math.sin(_rad), math.cos(_rad)
            _prog = ((float(pos[0]) - self.last_ask_pos[0]) * _fx
                     + (float(pos[2]) - self.last_ask_pos[1]) * _fz)
            if _prog < APPROACH_MIN:
                self.approach_bad += 1
                self.say(f"这次询问之间只朝树推进了 {_prog:.1f} 格（要 ≥{APPROACH_MIN}）"
                         f"→ 第 {self.approach_bad} 次")
            else:
                self.approach_bad = 0
            self.last_ask_pos = (float(pos[0]), float(pos[2]))
        head = ("**你是《我的世界》的玩家，正在游玩 1.11.2 版本的 Minecraft，你现在扮演的就是游戏里的这个人物。**\n"
                "你在 Minecraft 里观察环境。**只回字段，不要给动作**。\n"
                f"你位置 x={pos[0]:.1f} y={pos[1]:.1f} z={pos[2]:.1f}，"
                f"朝向 {yaw:.0f}° 俯仰 {float(orient.get('pitch', 0.0)):.0f}°。\n")
        if first:
            head += "这是开局扫视的 16 条读数（方向+坐标，绝对方位）：\n" + self._init_digest() + "\n"
        prompt = head + (
            "看图。**这次最要紧的是找树干**（树是我们要找的东西），其它都是次要信息，按下面顺序答：\n"
            "①【最重要】画面里有没有**树干**？\n"
            "   **树干 = 一根竖直的柱子，表面是树皮竖纹**（细长竖条纹理，不是草、不是石头、不是泥土）；\n"
            "   颜色按树种不同，都算：**棕褐（橡木）、灰白/浅灰（白桦）、深褐近黑（云杉）、"
            "灰红（金合欢）、深棕（深色橡木）**；\n"
            "   **多数树干上面连着一片树叶**（绿色一团）——看到「绿团 + 下面一根竖纹柱子」就是树。\n"
            "   土墙 / 石头柱 / 木栅栏 / 纯树叶堆 / 草都不算；**只要能看到一段树皮竖纹就算有**。\n"
            '     有 → "树":"有"，再给 "树干位置":"很左 / 偏左 / 正中 / 偏右 / 很右"、'
            '"树干高低":"上 / 中 / 下"（上 = 树干在画面中线以上，下 = 中线以下）、'
            '"远近":"近 / 中 / 远"（近 = 树干占画面 ≥40%；中 = 明显看得到；远 = 只是小影子）\n'
            '     真的没有 → "树":"无"（没看到树干就别猜位置）\n'
            f"②【次要】水：<{'/'.join(WATERS)}>（没有写 无；有水再给 \"水位置\" 五档、"
            f"\"水远近\"：眼前/近/中/远）\n"
            f"③【次要】危险：<{'/'.join(DANGERS)}>（没有写 无；有危险再给 \"危险位置\" 五档、"
            f"\"危险远近\"：近/中/远）\n"
            f"④【次要】群系：<{'/'.join(BIOMES)}>；交界：有/无\n"
            f"⑤【最次要，最后答】地形：<{'/'.join(TERRAINS)}>（有精力再给 \"地形位置\" 五档、"
            f"\"地形远近\"：近/中/远）\n"
            '**直接给 JSON 本身：不要写思考过程、不要解释、不要复述题目，字段能少写就少写。**\n'
            '**不要思考太多：这次只做"看一眼 → 认出有没有树干 → 报那几档位置"，'
            '不要推理地块、不要推演走法、不要权衡选项；一两句话的功夫就落笔写 JSON。**\n'
            '输出 JSON，例如 {"树":"有","树干位置":"偏左","树干高低":"中","远近":"近",'
            '"水":"无","危险":"无","群系":"森林","交界":"无","地形":"平地","地形位置":"正中"}\n'
            "注意：位置只写那五个词之一，不要写数字；没看到树干就不要给位置。\n")
        raw = self._call(prompt, observation.get("image_jpeg_base64"))
        data = self._parse_json(raw)
        # [我] 2026-12-03 定：**一次重问保底** —— 第一次没报出树就再问一遍（最多共 2 次）。
        #   以前是"最多问 3 遍"（run134 里光重问就烧了 117 次调用）；后来改成"一次都不重问"，
        #   结果 run157 模型偶发漏看一次，整个方向就当没树。折中成 1 次重问。
        if (data is not None and str(data.get("树") or "") != "有"
                and self._ok_call() and PERCEIVE_ASK_MAX > 1):
            self.say("感知没报出树 → 重问一次（保底）")
            _d2 = self._parse_json(self._call(prompt, observation.get("image_jpeg_base64")))
            if _d2 is not None and str(_d2.get("树") or "") == "有":
                data = _d2
        if data is not None and str(data.get("树") or "") != "有":
            self.say("感知：两次都没报出树")
        if not data:
            self.say("感知无有效返回")
            return
        # 换算入图（绝对方位）—— 位置是五档文字，本地换成 -1~+1
        # [我] 2026-12-01 定：**模型没给位置就不写这一条面**，绝不按"正前方"瞎写。
        _g, _w, _d = data.get("地形位置"), data.get("水位置"), data.get("危险位置")
        yaw_t = (yaw + self._dir01(_g) * 35.0) % 360.0 if _g else None
        yaw_w = (yaw + self._dir01(_w) * 35.0) % 360.0 if _w else None
        yaw_d = (yaw + self._dir01(_d) * 35.0) % 360.0 if _d else None
        _BANDS = {"眼前": (1.0, 5.0), "近": (5.0, 12.0), "中": (12.0, 28.0),
                  "远": (28.0, 60.0), "很远": (40.0, 80.0)}
        band = _BANDS.get(str(data.get("远近") or "中"), (12.0, 28.0))         # 树的远近
        band_w = _BANDS.get(str(data.get("水远近") or "近"), (5.0, 12.0))      # [我] 水的远近
        band_d = _BANDS.get(str(data.get("危险远近") or "近"), (5.0, 12.0))    # [我] 危险的远近
        band_t = _BANDS.get(str(data.get("地形远近") or "中"), (12.0, 28.0))   # [我] 地形的远近
        span = 20.0        # 规模字段没人用到，已删

        terrain = str(data.get("地形") or "未知")
        if terrain in ("悬崖", "峭壁", "裂谷") and yaw_t is not None:
            self.map.note_danger(pos[0] - math.sin(math.radians(yaw_t)) * band_t[0],
                                 pos[2] + math.cos(math.radians(yaw_t)) * band_t[0],
                                 terrain, self.step_no)
        if terrain in TERRAINS:
            self.last_terrain = terrain
            if yaw_t is not None:       # 没报位置 → 不写这一条面（[我] 2026-12-01）
                self.map.add_face("地形", terrain, yaw_t, span, band_t, self.step_no)

        # [我] 2026-12-05 定：**报了下坡就摆 60° 俯瞰坡下、问模型有没有水/坑**。
        #   依据 world-5q8pzvlr：步 74~241 下坡 33 格，本地一条拦人机制都不成立
        #   （水门要准心命中水，可平视时水面在脚下方、射线整段掠过），模型也只被问过 0 次
        #   （上一次感知"两次没报出树"→ 间隔拉到 40 格，这 33 格没到阈值）→ 一路滑进湖里淹死。
        if terrain == "下坡":
            self.ds_pending = True
            self.ds_stage = None
            self.ds_ask_n = 0
            self.ds_recheck_left = None
            self.say("感知报「下坡」→ 下一拍摆 60° 俯角俯瞰坡下，问模型有没有水/坑")

        water = str(data.get("水") or "未知")
        # [我] 2026-12-05：水面方位用模型报的「水位置」（有该字段才记，不瞎写）。
        if water in WATERS and yaw_w is not None:
            self.map.note_water(pos[0] - math.sin(math.radians(yaw_w)) * band_w[0],
                                pos[2] + math.cos(math.radians(yaw_w)) * band_w[0],
                                water, self.step_no)
            self.map.add_face("水", water, yaw_w, span, band_w, self.step_no)

        danger = str(data.get("危险") or "未知")
        if danger in DANGERS and yaw_d is not None:
            self.map.note_danger(pos[0] - math.sin(math.radians(yaw_d)) * band_d[0],
                                 pos[2] + math.cos(math.radians(yaw_d)) * band_d[0],
                                 danger, self.step_no)
            self.map.add_face("危险", danger, yaw_d, span, band_d, self.step_no)

        biome = str(data.get("群系") or "未知")
        biome_jump = False
        if biome in BIOMES:
            self.map.cell(pos[0], pos[2])["biome"] = biome
            self.map.add_face("群系", biome, yaw, span, band, self.step_no)
            # #9 ⑤：群系变了 → 说明走远了，间隔复位 25 格
            #    [我] 2026-11-29：只复位间隔，**不再额外补拍一张**（刚拍的这张就是最新的）
            if self.last_biome is not None and biome != self.last_biome and not self.has_tree:
                biome_jump = True
                self.say(f"群系变了 {self.last_biome}→{biome} → 间隔复位 25 格")
            self.last_biome = biome

        # [我] 2026-12-05：**不再往地图里写"交界"这条面** —— 没有任何逻辑读它；
        #   "有没有交界"这句话本身仍用（沙漠间隔判断：报了交界就恢复原间隔）。

        # #14（第 7 条 ⑤）：报了 水 / 坠落·岩浆 / 悬崖·峭壁·裂谷 → 下一拍对「前方一格」本地读一次
        if (water in WATERS) or (danger in DANGERS) or (terrain in ("悬崖", "峭壁", "裂谷")):
            # [我] 2026-12-01 定（乙）：**前方那一格已经核过（带"实"/"验"）就不再重复核**
            #   —— run119 同一格被反复核了 756 次，白烧步数。
            _fx0, _fz0 = front_cell(pos, float(orient.get("yaw", 0.0)))     # ② 沿轴向那一列
            _already = bool(self.map.cell(_fx0, _fz0)["mark"] & {"实", "验"})
            if not _already:
                if not self.insp_on:
                    self.say(f"感知报危险（{terrain}/{water}/{danger}）→ 准备检查前方一格")
                self.insp_on = True
                self.insp_cell = None
                self.insp_top = None
                self.insp_low = None
                self.insp_stage = 0
                self.insp_nudge = 0
                self.insp_try = 0
                self.insp_air = 0

        # 树：模型报有 → 锁这棵树（方位用「树干位置」五档算，远近档用模型自己报的）
        if str(data.get("树")) == "有":
            self.tree_miss_n = 0                # ⑥ 报出树了 → "连续没报"的计数清零
            yaw_tree = (yaw + self._dir01(data.get("树干位置")) * 35.0) % 360.0
            self.map.add_face("树", "树", yaw_tree, span, band, self.step_no)
            # [我] 2026-12-05 定：**感知报"近处有树"就直接锁它**，不再去地图里挑 12~28 米外的
            #   （pick46：明明路过近树，却去选了 12~28 米外的树）
            _rep0 = str(data.get("远近") or "中")
            if ((not self.has_tree) and _rep0 == "近"
                    and not self._is_skipped_tree(yaw=yaw_tree)):
                self.has_tree = True
                self.tree_miss_n = 0
                self.approach_bad = 0
                self.last_ask_pos = (float(pos[0]), float(pos[2]))
                self.near_locked = True
                self.lock_band = "近"
                self.tree_yaw = yaw_tree
                self.tree_updown = str(data.get("树干高低") or "中")
                self.asks_this_tree = 0
                self.say(f"感知报近处有树（方位 {yaw_tree:.0f}°）→ 直接锁这棵，不挑远的")
            # 第 4 条 A4：还没锁树 → 从候选里选「最近且本地能到」的一棵
            #   （锁了就不再重选，否则目标方位会被每 3 格一拍反复改写）
            if not self.has_tree:
                pick = self._pick_tree(pos)
                if pick is not None:
                    self.has_tree = True
                    self.tree_miss_n = 0        # ⑥ 新锁一棵 → 漏报计数从零算
                    self.approach_bad = 0       # 新锁一棵树 → 净前进量判据从零算
                    self.last_ask_pos = (float(pos[0]), float(pos[2]))
                    self.b_det_ang = None       # 换了一棵树 → 绕行作废
                    self.b_det_bad = set()
                    self.near_locked = False    # 新锁一棵树 → 近档标记重新算
                    self.asks_this_tree = 0
                    how = ("本地能到" if pick.get("reachable")
                           else "8 格内这段挡着/判不了 → 只按远近挑，走过去再验")
                    self.say(f"选树：方位 {pick['yaw']:.0f}°、"
                             f"{pick['band'][0]:.0f}~{pick['band'][1]:.0f} 米（{how}）→ 进 W2")
                    # [我] 2026-12-01 定（甲）：**锁树那一刻把树方位定死**，之后感知再报别的树
                    #   一律不覆盖 —— 否则本地对准每拍跟着变，人原地左右摇（run121 步 310~370 摇了 60 拍）
                    self.tree_yaw = yaw_tree
                    self.tree_updown = str(data.get("树干高低") or "中")
            rep_band = str(data.get("远近") or "中")
            if rep_band == "近":
                self.near_locked = True
            if self.near_locked and rep_band != "近":
                self.say(f"近档已锁定（这次报 {rep_band}）→ 继续站定瞄准，不再回靠近流程")
            self.lock_band = "近" if self.near_locked else rep_band
        elif str(data.get("树")) in ("无",):
            # [我] 2026-12-03 定：**一次不报树不算数** —— 连续 TREE_MISS_MAX 次都报"无"才解锁。
            #   依据 run155：9 次选树里 12 次感知报"无"，每次都被立刻解锁、回 A 重选，
            #   把已经花掉的靠近努力全扔掉，最后 300 次调用打满只砍成 1 棵。
            self.tree_miss_n += 1
            if self.has_tree and self.tree_miss_n < TREE_MISS_MAX:
                self.say(f"感知这次没报出树（第 {self.tree_miss_n}/{TREE_MISS_MAX} 次）"
                         f"→ 树还锁着，继续靠近")
            else:
                if self.has_tree:
                    self.say(f"连续 {self.tree_miss_n} 次没报出树 → 放弃这棵树，回 A")
                    self._note_skip_tree()
                self.tree_miss_n = 0
                self.has_tree = False
                self.b_det_ang = None           # 树没了 → 绕行作废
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
        # [我] 2026-12-05 定：**沙漠直接拉最长周期** —— 沙漠里几乎没有树，按 25 格一拍纯属白烧
        #   拍照/调用（设计稿里"沙漠路线点 12 格"就是同一思路，之前只写在文档里没实现）。
        #   [我] 2026-12-05 补：**群系交界也恢复原间隔** —— 报了"交界"就说明不是纯沙漠了。
        _cross = str(data.get("交界") or "")
        if str(self.last_biome or "") == "沙漠" and _cross in ("无", "未知", "None", ""):
            self.snap_gap = SNAP_EMPTY_2
        self.say(f"感知入图（间隔下次 {self.snap_gap:.0f} 格）")

    @staticmethod
    def _dir01(v):
        """把「很左/偏左/正中/偏右/很右」或 -1~+1 的数字，换成 -1~+1。"""
        if isinstance(v, (int, float)):
            return max(-1.0, min(1.0, float(v)))
        s = str(v or "").strip()
        return {"很左": -1.0, "左": -1.0, "偏左": -0.5, "正中": 0.0, "中": 0.0,
                "偏右": 0.5, "右": 1.0, "很右": 1.0}.get(s, 0.0)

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
    def _b_detour_start(self, base_yaw, pos):
        """B 的绕行起点（[我] 2026-12-01 定，改轴向）：转到最近的轴，往外走 DET_CELLS 格、每格先核。

        返回 True = 已经开始绕（下一拍由 `_w2_step` 的绕行块接手：转正 → 核那一格 → 走 1 格）。
        """
        _sides = _axial_detour(base_yaw)
        if self.side_want:                      # ④ 模型裁决的边优先（[我] 2026-12-03 定）
            _sides = sorted(_sides, key=lambda x: 0 if x[0] == self.side_want else 1)
        skipped_bad = False
        for side, ang2 in _sides:
            key = -1 if side == "左" else 1
            # [我] 2026-12-05 定（统一）：**只按「当前格的左右」判**，不再看 b_det_bad
            #   那本"按左/右记、跟位置无关"的旧账。依据 f1/world-5fz7fb2a：步 2143~5999
            #   共 3855 拍 NOOP，就是这本旧账把左右都标死 → 绕行永远开不起来。
            if side in self._side_bad_here(pos):      # 这一格往这边试过不行 → 换边
                skipped_bad = True
                continue
            fx, fz = front_cell(pos, ang2)      # ② 沿轴向那一格
            if self.map.blocked(fx + 0.5, fz + 0.5, self.step_no, pos):
                self.b_det_bad.add(key)
                self._note_side_bad(pos, side)
                continue
            self.b_det_side = key
            self.b_det_ang = ang2
            self.b_det_asked = False
            self.b_det_need = DET_CELLS
            self.say(f"被否 → 往{side}转成轴向 {ang2:.0f}° 绕（往外走 {DET_CELLS} 格，每格先核）")
            self.side_want = None               # 用完就清
            return True
        self.side_want = None
        if skipped_bad:
            # [我] 2026-12-03 批准：左右都试过不行 → **立刻原路回退**
            self.say("左右两侧在这一格都试过不行 → 立刻原路回退")
            self._retreat_start()
        return False

    def _w2_step(self, observation):
        pos = self._pos(observation)
        orient = self._orient(observation)
        cell, name, dist = self._hit_cell(observation)

        # 已经执行中的动作组
        if self.group is not None:
            act = self._exec(observation)
            if act is not None:
                return act

        # ── B 的绕行（[我] 2026-12-01 定，改轴向）：转到最近的轴 → **每格先核** → 走满 DET_CELLS 格才回树方位 ──
        if self.b_det_ang is not None and self._is_near():
            self.say("已经进近档（站定瞄准）→ 取消绕行，原地站定")
            self.b_det_ang = None
            self.b_det_bad = set()
        if self.b_det_ang is not None:
            _yaw = float(orient.get("yaw", 0.0))
            _yb = _yaw_bins(_yaw, self.b_det_ang)
            if abs(_yb) >= 1:
                act = list(NOOP)
                act[4] = 12 + max(-2, min(2, _yb))
                return act
            fx, fz = front_cell(pos, self.b_det_ang)    # ② 沿轴向那一格
            c = self.map.cell(fx, fz)
            if self.map.blocked(fx + 0.5, fz + 0.5, self.step_no, pos):
                self.say(f"绕行那一格 ({fx},{fz}) 核过不能走 → 换另一侧")
                self.b_det_bad.add(self.b_det_side)
                self._note_side_bad(pos, "左" if self.b_det_side == -1 else "右")
                self.b_det_asked = False
                if not self._b_detour_start(
                        self.b_det_base if self.b_det_base is not None else _yaw, pos):
                    self.say("两侧都核过不能走 → 不绕了，交回模型自己选")
                    self.b_det_ang = None
                return list(NOOP)
            if "实" in c["mark"] or c["visit"]:
                self.b_det_need = max(0, self.b_det_need - 1)
                self.say(f"绕行那一格 ({fx},{fz}) 核过是实心 → 走 1 格（还差 {self.b_det_need} 格）")
                if self.b_det_need <= 0:
                    # [我] 2026-12-03 定：同 A —— 走满 DET_CELLS 再沿同方向走 DET_EXTRA 格才回树方位
                    if not self.b_det_ext:
                        self.b_det_ext = True
                        self.b_det_need = DET_EXTRA
                        self.say(f"往外走了 {DET_CELLS} 格 → 还没出去，沿这个方向再走 {DET_EXTRA} 格")
                    else:
                        self.b_det_ang = None
                        self.b_det_bad = set()
                        self.b_det_ext = False
                        self.say(f"一共往外走了 {DET_CELLS + DET_EXTRA} 格 → 回树方位")
                act = self._walk_forward(observation)
                act[4] = 12
                return act
            if self.b_det_asked:
                self.say(f"绕行那一格 ({fx},{fz}) 核不出结论 → 换另一侧")
                self.b_det_bad.add(self.b_det_side)
                self._note_side_bad(pos, "左" if self.b_det_side == -1 else "右")
                self.b_det_asked = False
                if not self._b_detour_start(
                        self.b_det_base if self.b_det_base is not None else _yaw, pos):
                    self.say("两侧都核不出 → 不绕了，交回模型自己选")
                    self.b_det_ang = None
                return list(NOOP)
            self.b_det_asked = True
            self.insp_on = True
            self.insp_cell = None
            self.insp_top = None
            self.insp_low = None
            self.insp_stage = 0
            self.insp_nudge = 0
            self.insp_try = 0
            self.insp_air = 0
            self.say(f"绕行前先低头核前方一格 ({fx},{fz})")
            return list(NOOP)

        # ── 本地对准（[我] 2026-11-29 定：只在 W2 里做）──────────────────
        #   "朝向转到位"是确定性的事；模型实测从不选转向（537 次决策只有 1 次转向），
        #   所以它以前一路直走、从树旁边擦过去，准心一次都没打到树干。
        #   这里每拍把朝向往"感知报的树方位"转 15° 档，转到位了才去问模型。
        if self.has_tree and self.tree_yaw is not None:
            # [我] 2026-12-03 批准（B）：**模型刚选了转向，本地对准先让几拍**。
            #   依据 world-1ap4rniy：「本地对准 朝向0°→树方位18°（要转+15°）」→「模型选 9(右转15°)」
            #   →「本地对准 朝向45°→18°（要转-30°）」→ 模型又选转向…
            #   每拍本地都把朝向拽回树方位，模型选的转向立刻被抵消，人原地摇。
            if self.align_hold > 0:
                self.align_hold -= 1
            else:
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
            self._note_skip_tree()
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
        # [我] 2026-12-02 定（甲-1）：否决次数**不能单独判死** —— 绕行本来就常常被否决，
        #   只要还在往树那边推进就不该弃。所以"否决满 5 次"且"没有净前进"才弃；否则清零继续。
        if VETO_GIVE_UP and self.veto_count >= VETO_MAX:
            if self.approach_bad >= 1:
                self.say(f"同一棵树否决 {self.veto_count} 次、而且没有净前进 → 放弃这棵树，回 A")
                self._note_skip_tree()
                self._fail_sector()
                self.veto_count = 0
                self.veto_tree = None
                self.near_locked = False
                self.has_tree = False
                self.lock_target = None
                self.lock_band = None
                return list(NOOP)
            self.veto_count = 0
            self.say("否决满 5 次，但一直在往树那边推进 → 不弃树，继续绕")

        # 甲（[我] 2026-12-02 定）：**按"净前进量"判走不到** —— 光数询问次数分不清
        #   "还在接近"和"原地打转"（绕出去再回来、撞墙、后退都算路径，不算靠近）。
        #   连续 3 次询问"朝树方位的净前进 < 2 格"才弃；次数上限只当兜底（ASK_PER_TREE_HARD）。
        if self.asks_this_tree >= ASK_PER_TREE_HARD or not self._ok_call() or self.approach_bad >= 3:
            why = ("连续 3 次询问都没往树那边推进 → 认为走不到" if self.approach_bad >= 3
                   else "询问次数/预算超限")
            self.say(f"{why} → 放弃这棵树，回 A")
            self._note_skip_tree()
            self.near_locked = False
            self.has_tree = False
            self.lock_target = None
            self.lock_band = None
            self.approach_bad = 0
            self.last_ask_pos = None
            return list(NOOP)

        # ── 近档（站定瞄准）：**不再问模型选动作**，只按"树干位置 + 树干高低"本地摆准心 ──
        #   （[我] 2026-12-01：近档还让模型选动作，它只会选"前进"，被否就原地站着耗到放弃）
        if self._is_near():
            return self._aim_on_trunk(observation)

        # [我] 2026-12-03 定：**正常前进不再"先核一眼"**（同 A 阶段）——
        #   只在①感知报了水/危险/悬崖、②被否决/绕行/卡住 时才核。
        idx = self._decide(observation)
        # [我] 2026-12-05 定（B）：**绕行 / 被否 / 脱困期间的询问不计入额度** ——
        #   额度只算"正常靠近"。tree53 那棵长在水边陡坎上的树，40 次额度全被
        #   "落点是水/危险 → 绕行 → 再问" 吃光，最后丢树。
        _busy = (self.b_det_ang is not None or self.a_det_ang is not None
                 or getattr(self, "retreat_left", 0) > 0
                 or getattr(self, "water_swim", 0) > 0
                 or getattr(self, "veto_count", 0) > 0)
        if not _busy:
            if self.asks_this_tree == 0:        # 新锁的一棵树 → 绕行额度/换路计数也归零
                self.busy_asks = 0
                self.road_tries = 0
            self.asks_this_tree += 1
        else:
            # [我] 2026-12-05 定：这些"绕行/脱困"询问**不占靠近额度，但另有自己的上限**
            #   （不然地形恶心的时候会无限问下去）。
            self.busy_asks = int(getattr(self, "busy_asks", 0)) + 1
            if self.busy_asks > BUSY_ASK_MAX:
                self.say(f"绕行/脱困期间已经问了 {self.busy_asks} 次（上限 {BUSY_ASK_MAX}）"
                         f"→ 这棵树不追了，换下一棵")
                self.near_locked = False
                self.has_tree = False
                self.lock_target = None
                self.lock_band = None
                self.busy_asks = 0
                self.b_det_ang = None
                self.a_det_ang = None
                return list(NOOP)
        self._start_group(idx, observation)
        self.say(f"W2 模型选 {idx}({GROUPS.get(idx, '?')})")
        act = self._exec(observation)
        return act if act is not None else list(NOOP)

    def _aim_on_trunk(self, observation):
        """近档（站定瞄准）本地校准（[我] 2026-12-01 定）：

        **不问模型选动作**，只按感知报的「树干位置（水平五档）」+「树干高低（上/中/下）」摆准心。
        准心已经在木头上时主入口会直接交砍树模块，走不到这里；
        命中树叶 → 就地打掉；否则一次只调一档（水平最多 30°，竖直 15°）。
        """
        orient = self._orient(observation)
        cell, name, _dist = self._hit_cell(observation)
        if cell is not None and name in LEAVES:
            return self._lock_mine(cell)
        # 水平：朝感知报的树方位转
        if self.tree_yaw is not None:
            yb = _yaw_bins(float(orient.get("yaw", 0.0)), self.tree_yaw)
            if abs(yb) >= 1:
                act = list(NOOP)
                act[4] = 12 + max(-2, min(2, yb))
                return act
        # 竖直：按"树干高低"一次调一档
        cur = float(orient.get("pitch", 0.0))
        updown = str(self.tree_updown or "中")
        if updown == "上" and cur > -80.0:
            pb = self._pitch_act(observation, max(-90.0, cur - TURN_BIN))
            if pb != 12:
                act = list(NOOP)
                act[3] = pb
                return act
        elif updown == "下" and cur < 80.0:
            pb = self._pitch_act(observation, min(90.0, cur + TURN_BIN))
            if pb != 12:
                act = list(NOOP)
                act[3] = pb
                return act
        # 都摆好了还没打到树干 → 站住等下一拍读数
        return list(NOOP)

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
            "**不要思考太多**：看一眼画面 + 上面几个事实，直接挑一个 id 就行；"
            "不要推演路线、不要权衡多个方案、不要解释。",
            "**游戏常识（Minecraft 1.11.2）**：",
            "  · **你扮演的人物高度是两格**（脚下一格 + 头上一格）：这两格里必须**没有实心方块**；"
            "头顶那一格有实心方块就过不去。"
            "注意：**高草、花、雪层、火把这类薄东西不挡路，不算实心**；",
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
            _fx, _fz = front_cell(_pos, _yaw)           # ② 沿轴向那一列
            _fy = int(math.floor(_pos[1])) + 1          # 身前那一列的"上面那一格"（头部层）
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
            # [我] 2026-12-02 定：这里也按**轴向取格**，否则"核的格 / 否的格 / 踏进去的格"三不一致
            #   （run144 就是靠这个缝钻进水里的：被否的是 (-211,-66)/(-210,-67)，人却进了 (-210,-66)）
            pos = self._pos(observation)
            rad = math.radians(yaw)
            if idx == 14:
                nx, nz = front_cell(pos, (yaw + 180.0) % 360.0)
            else:
                nx, nz = front_cell(pos, yaw)
            nx, nz = float(nx) + 0.5, float(nz) + 0.5
            if self.map.blocked(nx, nz, self.step_no, pos):
                self.veto_count += 1
                if self._veto_bump(nx, nz, pos):   # ⑤ 复核：否决够次数就重新核一次
                    # **原地低头重核，不后退**（[我] 2026-12-03 指正）：
                    #   后退一格会让"前方那一列"变成自己刚站过的空格，核它没意义、
                    #   核完还会再走回去。复核就站在原地核那一格。
                    self._start_inspect(
                        f"复核被否决过的 ({int(math.floor(nx))},{int(math.floor(nz))})")
                    self.group = None
                    self.group_steps = 0
                    return
                # 第 5 条 B7：算一遍 左/前/右 哪个方向的落点格是干净的，留给下一次决策
                clean = []
                for label, dyaw in (("前", 0.0), ("左", -90.0), ("右", 90.0)):
                    cx2, cz2 = front_cell(pos, yaw + dyaw)
                    if not self.map.blocked(cx2 + 0.5, cz2 + 0.5, self.step_no, pos):
                        clean.append(label)
                self.veto_note = (
                    f"**刚才那条路被否掉**：前方一格 ({int(math.floor(nx))},{int(math.floor(nz))}) "
                    f"在地图上是水/危险，这次前进被拦下了。"
                    f"干净方向 = {('、'.join(clean)) if clean else '三个方向都标过危险（先转向换个视角再看）'}"
                )
                self.say(f"落点在地图上是水/危险 → 否掉这次移动"
                         f"（这棵树第 {self.veto_count} 次否决；干净方向 {'、'.join(clean) or '无'}）")
                # [我] 2026-11-29 定：不换扇区、不拍照；先转到最近的轴往外绕，
                #   下一拍由 W2 的绕行块接手：转向 → **先核那一格** → 核过才走 1 格
                self.b_det_base = yaw
                self.b_det_bad = set()
                self.b_det_asked = False
                if self._is_near():
                    # [我] 2026-11-29 定：近档就是**站定瞄准**，被否也不绕行、不移动
                    self.b_det_ang = None
                    self.group = None
                    self.say("近档（站定瞄准）被否 → 原地站定，不绕行")
                elif self._b_detour_start(yaw, pos):
                    self.group = None          # 交给绕行块，不在这里硬转
                else:
                    # [我] 2026-12-01 定（甲）：两侧都不能绕 → **不再"硬转 30°"**（那样下一拍本地对准
                    #   又把朝向拉回树方位、又被否，原地死锁到放弃），改成按已经算出来的干净方向横移一格。
                    _side = next((c for c in clean if c in ("左", "右")), None)
                    if _side is not None:
                        self.say(f"两侧都不能绕 → 按干净方向「{_side}」横移一格（不再硬转）")
                        self.group = 1 if _side == "左" else 2
                        self.group_steps = 0
                    else:
                        # [我] 2026-12-03 定：左右都不干净（三个方向全被封）→ **能退就退**，
                        #   不要再"硬转 30°"原地打转（run151 就是这么原地否决 106 次的）。
                        self.say("前后左右都被标过水/危险 → 本地后退一格（能退就退）")
                        self.group = 14
                        self.group_steps = 0
        elif idx in (4, 5, 6, 7, 8, 9):
            self.align_hold = 9          # 模型选了转向 → 本地对准让 9 拍（[我] 2026-12-03 批准 B）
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
            # [我] 2026-12-03 批准（方案 A）：动作组**每迈一拍之前**先查一次「要走进去的那一格」
            #   有没有被封（低头核过的水/危险）。命中就当场中断这一组，这一拍不迈。
            #   依据 world-abarfxu_（seed 46 重跑）步 203~222：
            #     步 204 危险检查已判 (123,192) 是水、也写进了地图，
            #     可「前进一格」动作组已经开跑，组内不复查 → 人一路走进水里，
            #     之后 841 拍泡在原地（y 62~63 浮沉、四周全是水、所有方向被自己否掉）。
            #   拦在这一处 = 不管封路标记是危险检查 / 绕行前核 / 复核重核 / 水门
            #   哪一处写进去的，只要人要迈进去就拦住。
            _pos = self._pos(observation)
            _yaw = float(self._orient(observation).get("yaw", 0.0))
            _ang = _yaw + {0: 0.0, 1: -90.0, 2: 90.0, 3: 0.0, 14: 180.0}[g]
            _cx, _cz = front_cell(_pos, _ang)
            if self.map.blocked(_cx + 0.5, _cz + 0.5, self.step_no, _pos):
                self._finish(f"下一格 ({_cx},{_cz}) 是核过的水/危险 → 动作组当场中断",
                             observation)
                return None
            self.walk_n -= 1
            self.group_steps += 1
            if g == 0:
                act[0] = 1
                # [我] 2026-12-01：模型自己选的前进也要接自动跳跃（run134 在湖岸顶着走 85 拍、整局 0 跳）
                act = self._maybe_jump(observation, act)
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
    def _note_skip_tree(self):
        """弃树时记一笔「这棵树先别锁」。"""
        try:
            tgt = self.lock_target
            yaw = float(self.tree_yaw or 0.0)
            keep = [t for t in getattr(self, "skip_trees", [])
                    if int(t[3]) > self.step_no - SKIP_TREE_STEPS]
            keep.append(((tgt[0] if tgt else None), (tgt[1] if tgt else None),
                         yaw, self.step_no))
            self.skip_trees = keep
            self.say(f"记下：这棵树先不锁（列 {tgt}，方位 {yaw:.0f}°）")
        except Exception:
            pass

    def _is_skipped_tree(self, cell=None, yaw=None):
        """这棵树是不是刚被放弃过？"""
        now = self.step_no
        for t in getattr(self, "skip_trees", []):
            if int(t[3]) <= now - SKIP_TREE_STEPS:
                continue
            if (cell is not None and t[0] is not None and t[1] is not None
                    and abs(int(cell[0]) - int(t[0])) <= 1
                    and abs(int(cell[2]) - int(t[1])) <= 1):
                return True
            if (yaw is not None and t[2] is not None
                    and abs((float(yaw) - float(t[2]) + 540.0) % 360.0 - 180.0) <= 20.0):
                return True
        return False

    def _start_chop(self, cell):
        # 开始砍新的一棵 → 之前那棵的"去捡掉落物"作废（[我] 2026-12-02：别和砍树抢）
        self.pick_col = None
        self.pick_n = 0
        # [我] 2026-12-05：拾取那一套的计数/指针也一起清 —— 否则上一棵没走完的
        #   "绕圈走到第几个位置"会带到这一棵，下一个拾取从半路开始。
        self.pick_i, self.pick_hold = 0, 0
        self.pick_pos, self.pick_stuck, self.pick_last_pos = None, 0, None
        self.pick_cut = 0
        self.pick_clear_n = 0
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

        # ⓪'' [我] 2026-12-05 定：**砍完才在周围走**（砍的中途不走进空腔 —— 那样视野会被
        #   树叶糊住、砍上面那截特别慢）。这里只保留旧的 chop_walk 计数器给它自然归零。
        if getattr(self, "chop_walk", 0) > 0 and self.chop_P is not None:
            self.chop_walk -= 1
            # [我] 2026-12-05 定：**走不进去就回原来打法** —— 连续 3 拍没挪动就放弃走进空腔
            _here = (round(float(pos[0]), 2), round(float(pos[2]), 2))
            if _here == getattr(self, "chop_walk_pos", None):
                self.chop_walk_stuck = getattr(self, "chop_walk_stuck", 0) + 1
            else:
                self.chop_walk_pos, self.chop_walk_stuck = _here, 0
            if self.chop_walk_stuck >= 3:
                self.chop_walk, self.chop_walk_pos, self.chop_walk_stuck = 0, None, 0
                self.say("走不进空腔（连续没挪动）→ 放弃走进，按原来的打法站着砍")
                return list(NOOP)
            tx = float(self.chop_P[0]) + 0.5
            tz = float(self.chop_P[2]) + 0.5
            want = math.degrees(math.atan2(-(tx - float(pos[0])), tz - float(pos[2]))) % 360.0
            yb = _yaw_bins(float(orient.get("yaw", 0.0)), want)
            if abs(yb) > 1:
                act = list(NOOP)
                act[4] = 12 + max(-3, min(3, yb))
                return act
            return self._maybe_jump(observation, list(FORWARD))

        # ⓪ 上一拍是**对着目标格**在砍树干、这一拍那格没了 → 这一块砍掉了，换下一块
        #    （必须带 chop_aimed：否则"准心被挪到别处"会被误判成"砍掉了"——
        #      run100 就是这样，目标格一路飙到 y=2535、丢了 2466 步）
        if (self.chop_started and self.chop_was_wood and self.chop_aimed
                and (cell is None or tuple(cell) != tuple(self.chop_cell))
                and self.moved_now < 0.02):
            # [我] 2026-12-01 定（甲）：**这一拍人没动**才算"这块砍掉了"——
            #   滑行中准心会往下/往旁边移一格，那不是砍掉了（run124：整棵树被"切"了一遍，原木 0）
            where = "打空" if cell is None else f"落到 {cell}"
            self.say(f"目标块 {self.chop_cell} 已砍掉（准心{where}）→ 切换下一块（当前阶段 {self.chop_stage}）")
            self.chop_cut += 1                    # #18：这棵树真砍掉了一块
            # [我] 2026-12-05 定：**砍伐全程站着不动**（不走进空腔）；捡掉落物统一放到
            #   "整棵砍完"之后，先看背包对不对得上，再决定要不要去走一圈。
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
            return self._lock_mine(self.chop_cell)   # 挖掘锁：连打不被打断（原木要 65 拍）

        # ①' 准心正落在目标格上、可它不是木头 → 这一格没木头
        if cell is not None and tuple(cell) == tuple(self.chop_cell):
            self.chop_aimed = False
            self._skip_or_end(f"目标格 {self.chop_cell} 不是木头（读到 {name}）")
            return list(NOOP)

        # ①''（[我] 2026-12-01 定）：**瞄准过程中准心落在树叶上 → 先破坏树叶**再继续瞄。
        #   注意距离上限 3.5 米（run98：对 7 米外的树叶狂砍 4206 拍没有任何效果）。
        if cell is not None and name in LEAVES and dist_v <= REACH:
            self.chop_stall = 0
            if getattr(self, "_chop_leaf", None) != tuple(cell):
                self._chop_leaf = tuple(cell)
                self.say(f"砍树：准心落在树叶 {cell} 上（挡住目标格）→ 先打掉")
            return self._lock_mine(cell)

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
        # [我] 2026-12-05 定：**换目标必须把“瞄不到的计时”清零** ——
        #   否则上一块攒满的 60 拍会立刻套到新目标上，一拍都没瞄就判"瞄不到"、
        #   直接把整棵树结束（tree53 就是这么只砍 1 块就收工的）。
        self.chop_stall = 0
        self.face_try = 0
        self.chop_stage = ("下方" if self.chop_off < 0
                           else ("上方" if self.chop_off == 1
                                 else f"上方+{self.chop_off - 1}"))

    def _end_pick(self):
        self.pick_col = None
        self.pick_n = 0
        self.pick_before = 0
        self.pick_last_logs = 0
        self.pick_idle = 0
        self.pick_move = 0
        self.pick_i = 0
        self.pick_hold = 0
        self.pick_pos = None
        self.pick_stuck = 0
        self.pick_last_pos = None

    def _pick_step(self, observation):
        """砍完去捡掉落物（[我] 2026-12-02 定）。

        "走到那一列里去捡一下，不用完全走进去，捡到就可以了"：
          · 已经离树干那一列 ≤1 格 → 原地站着等拾取（MC 拾取半径约 1 格）
          · 还远 → 先转到最近轴向，再走 1 格（不跳）
          · 原木数比开始多 → 捡到了，立刻结束
          · 超过 PICK_MAX_TICKS 拍没捡到 → 不追，继续找树
        """
        logs = self.log_count(observation)
        if self.pick_col is None:
            return None
        pos = self._pos(observation)
        orient = self._orient(observation)
        yaw = float(orient.get("yaw", 0.0))
        tx, tz = self.pick_col
        # 照老 pick 的做法：按"到那一列中心"的实际距离判，≤1.2 米就站着等拾取
        dist = math.hypot(float(tx) + 0.5 - float(pos[0]), float(tz) + 0.5 - float(pos[2]))
        self.pick_n += 1
        # [我] 2026-12-05 定：**砍完树先回平视**再走动/等待 ——
        #   砍树时仰头瞄树干，直接接着走就是"仰着头转一圈"，看不见脚下也判断不了路。
        #   （注意：动作里 12 = "俯仰不变"，不是回平视；要按当前角度算档位。）
        _pitch = float(orient.get("pitch", 0.0))
        if abs(_pitch) > 7.0:
            _pa = self._pitch_act(observation, 0.0)
            if _pa != 12:
                self.pick_n = max(0, self.pick_n - 1)      # 回平视这一拍不算等待拍
                act = list(NOOP)
                act[3] = _pa
                return act
        if self.pick_n > PICK_MAX_TICKS:
            self.say(f"在树干那一列附近站了 {PICK_MAX_TICKS} 拍还是没捡到 → 不追了")
            self._end_pick()
            return None
        # [我] 2026-12-05 定：**先站着等几拍看背包对不对得上** ——
        #   拿到手的原木数 == 砍掉的块数 → 全捡到了，直接跳过，不用走过去绕一圈。
        _cut = int(getattr(self, "pick_cut", 0))
        if _cut > 0:
            self.pick_wait = getattr(self, "pick_wait", 0) + 1
            _got = logs - int(self.pick_before)
            if _got >= _cut:
                self.say(f"背包对上了（砍 {_cut} 块、拿到 {_got} 根，等了 {self.pick_wait} 拍）"
                         f"→ 不用去捡，直接找下一棵")
                self._end_pick()
                return None
            if self.pick_wait <= 8:
                return list(NOOP)
            if self.pick_wait == 9:
                self.say(f"等了 {self.pick_wait - 1} 拍只拿到 {_got}/{_cut} 根 → "
                         f"走到树干列中央，再绕周围 8 格找一遍")
        if dist <= 1.2:
            # [我] 2026-12-05 定：**把树干列周围 8 格都走一遍**（相邻 8 格是空的就走过去），
            #   掉落物常落在斜角那一格，只走前/后/左/右覆盖不到（pick48 只捡回 2 根）。
            #   顺序：中心 → 正前/右/后/左 → 四个斜角；每格停 3 拍看原木涨不涨；
            #   走不动（连卡 2 拍）就跳过这一格。（安全仍由外层水门/危险检查把关）
            if logs > getattr(self, "pick_last_logs", self.pick_before):
                self.pick_last_logs = logs
                self.pick_idle = 0
                self.pick_hold = 0
            _order = self.PICK_RING
            _i = int(getattr(self, "pick_i", 0))
            if _i >= len(_order):
                self.say(f"周围 8 格都走过了（原木 {self.pick_before}→{logs}）→ 这一树到此为止")
                self._end_pick()
                return None
            _ox, _oz = _order[_i]
            _gx = float(tx) + _ox + 0.5
            _gz = float(tz) + _oz + 0.5
            _d = math.hypot(_gx - float(pos[0]), _gz - float(pos[2]))
            if _d > 0.55:
                # 还没到这一格 → 转过去走一小步
                _want = math.degrees(math.atan2(-(_gx - float(pos[0])),
                                                _gz - float(pos[2]))) % 360.0
                _yb = _yaw_bins(yaw, _want)
                if abs(_yb) > 1:
                    act = list(NOOP)
                    act[4] = 12 + max(-3, min(3, _yb))
                    return act
                _here = (round(float(pos[0]), 2), round(float(pos[2]), 2))
                if _here == getattr(self, "pick_pos", None):
                    self.pick_stuck = getattr(self, "pick_stuck", 0) + 1
                else:
                    self.pick_pos, self.pick_stuck = _here, 0
                if self.pick_stuck >= 1:
                    # [我] 2026-12-05 定：照 T4 那套复刻 —— ①平视那格是树叶就打掉；
                    #   ②还卡 → 抬头看**头顶正上方**那格，是树叶就打掉；都不是才判走不通。
                    _c, _n, _dv = self._hit_cell(observation)
                    if (_c is not None and _n in LEAVES and _dv is not None
                            and float(_dv) <= REACH):
                        return self._lock_mine(tuple(_c))
                    if not getattr(self, "pick_head_tried", False):
                        _tx = int(math.floor(float(pos[0])))
                        _ty = int(math.floor(float(pos[1]))) + 2
                        _tz = int(math.floor(float(pos[2])))
                        _yb, _pb = _bins_to_point(pos, orient, (_tx + 0.5, _ty + 0.5, _tz + 0.5))
                        if _yb != 0 or _pb != 12:
                            act = list(NOOP)
                            act[3] = _pb
                            act[4] = 12 + max(-2, min(2, _yb))
                            return act
                        self.pick_head_tried = True
                        if (_c is not None and tuple(_c) == (_tx, _ty, _tz)
                                and _n in LEAVES):
                            self.say(f"头顶那格是树叶 {(_tx, _ty, _tz)} 卡住跳跃 → 打掉")
                            return self._lock_mine((_tx, _ty, _tz))
                if self.pick_stuck >= 2:
                    self.say(f"周围那一格 ({int(_gx)},{int(_gz)}) 走不过去 → 跳过")
                    self.pick_i = _i + 1
                    self.pick_pos, self.pick_stuck = None, 0
                    self.pick_head_tried = False
                    return list(NOOP)
                return self._maybe_jump(observation, list(FORWARD))
            # 到了这一格 → 停 3 拍再换下一格
            self.pick_hold = getattr(self, "pick_hold", 0) + 1
            if self.pick_hold >= 3:
                self.pick_hold = 0
                self.pick_i = _i + 1
                self.pick_pos, self.pick_stuck = None, 0
            return list(NOOP)
        if dist <= 1.2:
            # 到了 1.2 格但还没到列中心 → 继续朝列中心走
            dx = int(tx) - int(math.floor(pos[0]))
            dz = int(tz) - int(math.floor(pos[2]))
            if abs(dx) >= abs(dz):
                want = 270.0 if dx > 0 else 90.0
            else:
                want = 0.0 if dz > 0 else 180.0
            yb = _yaw_bins(yaw, want)
            if yb != 0:
                act = list(NOOP)
                act[4] = 12 + max(-3, min(3, yb))
                return act
            # [我] 2026-12-05 定：**走不到也不能一直耗** —— 连续 5 拍没挪动就放弃这棵树的拾取
            _here = (round(float(pos[0]), 2), round(float(pos[2]), 2))
            if _here == getattr(self, "pick_last_pos", None):
                self.pick_stuck = getattr(self, "pick_stuck", 0) + 1
            else:
                self.pick_last_pos, self.pick_stuck = _here, 0
            if self.pick_stuck >= 5:
                self.say(f"走不到树干列中心（连卡 {self.pick_stuck} 拍）→ 不追了")
                self.pick_last_pos, self.pick_stuck = None, 0
                self._end_pick()
                return None
            return self._maybe_jump(observation, list(FORWARD))
        dx = int(tx) - int(math.floor(pos[0]))
        dz = int(tz) - int(math.floor(pos[2]))
        if abs(dx) >= abs(dz):
            want = 270.0 if dx > 0 else 90.0       # yaw 270 → 朝 +x；90 → 朝 −x
        else:
            want = 0.0 if dz > 0 else 180.0
        yb = _yaw_bins(yaw, want)
        if yb != 0:
            act = list(NOOP)
            act[4] = 12 + max(-3, min(3, yb))
            return act
        # [我] 2026-12-05 定：**这条"离树干列还远"的路也要有卡住处理** ——
        #   以前这里只发前进、没有卡住检测，撞墙能撞 150 拍（ms42 步 3380~3560：
        #   141 次前进、坐标一格没动）。现在：连卡 3 拍 → 挖掉准心挡住的那格；
        #   挖两次还不动 → 放弃这次拾取。
        _here = (round(float(pos[0]), 2), round(float(pos[2]), 2))
        if _here == getattr(self, "pick_last_pos", None):
            self.pick_stuck = getattr(self, "pick_stuck", 0) + 1
        else:
            self.pick_last_pos, self.pick_stuck = _here, 0
        if self.pick_stuck >= 3:
            _c2, _n2, _dv2 = self._hit_cell(observation)
            _can = (_c2 is not None and _n2 is not None
                    and _n2 not in ("lava", "water")
                    and str(_n2) not in ("none_in_range", "none")
                    and _dv2 is not None and float(_dv2) <= REACH)
            if _can and int(getattr(self, "pick_clear_n", 0)) < 2:
                self.pick_clear_n = int(getattr(self, "pick_clear_n", 0)) + 1
                self.pick_last_pos, self.pick_stuck = None, 0
                self.say(f"走向树干列被 {_n2}{_c2} 挡住（连卡 3 拍）→ 挖掉它"
                         f"（第 {self.pick_clear_n}/2 次）")
                return self._lock_mine(tuple(_c2))
            self.say(f"走向树干列一直过不去（挡路={_n2}{_c2}）→ 放弃这次拾取")
            self.pick_last_pos, self.pick_stuck = None, 0
            self.pick_clear_n = 0
            self._end_pick()
            return None
        # [我] 2026-12-05：**这里也要接自动跳跃** —— 以前直接发「前进」，绕过了自动加跳，
        #   所以陷进树坑时 141 次前进一次都没跳（ms42 步 3380~3560）。
        return self._maybe_jump(observation, list(FORWARD))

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
            # [我] 2026-12-02 定：砍下来先往那一列走一两格把掉落物捡了（捡到就走，不追远）
            self.pick_col = col
            self.pick_before = int(getattr(self, "_last_logs", 0) or 0)
            self.pick_n = 0
            # [我] 2026-12-05 定：记下"这棵砍掉了几块"，等下跟背包增量比 ——
            #   相等就直接跳过捡 log（不用走过去）。
            self.pick_cut = int(self.chop_cut)
            self.pick_i, self.pick_hold = 0, 0
            self.pick_wait = 0
            self.pick_pos, self.pick_stuck = None, 0
            self.say(f"砍完这棵（砍掉 {self.pick_cut} 块）→ 先看背包几拍能不能对上")
        self.chop_cell = None
        self.chop_P = None
        self.chop_stage = "下方"
        self.face_try = 0
        self.chop_stall = 0
        self.near_locked = False          # 这棵树砍完 → 近档标记清掉，下一棵重新判
        # [我] 2026-12-03 定：这棵树已经砍完了 → **解除锁树**，否则下面那条"砍完扫一圈"
        #   会被 `not has_tree` 挡住，一直等到这棵树被放弃才扫（run158 就是这样：
        #   步 558 砍完，直到步 964 放弃这棵树才扫，视频里根本看不到扫）。
        self.has_tree = False
        self.sweep_pending = True         # ⑦ 砍完一棵 → 下一拍本地扭头扫一圈找近树
        # C4：复位平视（俯仰回 0）
        self._checking_pitch = 0.0
