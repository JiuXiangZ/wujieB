"""无界探索 B 赛道 · 参赛 agent（v4.0）——分层架构见 import 之后的 ARCHITECTURE 注释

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
import re

from model_api import ModelClient

# 【崩溃留痕】把未捕获异常写到 /tmp/agent-crash.log，跑完 docker cp 出来就能看到行号
# （[我] 2026-11-26：之前 agent 崩了完全看不到 traceback，只能猜）
import sys as _sys
import traceback as _tb


def _dump_exc(exc_type, exc, tb):
    text = "".join(_tb.format_exception(exc_type, exc, tb))
    try:
        _sys.stderr.write(text)      # 照常打到控制台（否则异常被吞，什么都看不到）
        _sys.stderr.flush()
    except Exception:
        pass
    try:
        with open("/tmp/agent-crash.log", "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except Exception:
        pass


_sys.excepthook = _dump_exc

# ============================================================================
# ARCHITECTURE —— 四层职责严格分离（依据 行走模块设计.md §6）
#
#   【任务层】按任务终局目标选动作，不关心"看到什么"
#        SEARCH 找树取木 → CRAFT 木制合成 → DIG 下矿 → CRAFT 石制合成
#   【感知层】EnvPerception：只输出事实（格网 / g / 坐标 / 地形类别），
#            绝不产生动作。看到"一格台阶"不会自动去跳 —— 跳不跳由任务决定。
#   【守卫层】横切否决：岩浆、水、悬空 → 停手
#   【恢复层】卡住才介入：挖了但没下降 → 前进 1 步
#
#   感知的两个粒度：
#       scan_step()  4 方向 × 2 俯仰 = 8 条射线 = 8 步 → env_map 格网（开挖前一次）
#       probe_step() 1 条 45° 前方射线 = 1~2 步 → g = EYE_H − d/√2（每格一次）
# ============================================================================

WOODS = {"wood", "log", "log2"}

# 必须靠近工作台（3x3）才能合成的物品。木镐虽是 3x1+2x1 也属于 3x3 配方。
TABLE_3X3 = {"wooden_pickaxe", "stone_pickaxe", "wooden_axe", "stone_axe",
             "wooden_shovel", "stone_shovel", "wooden_hoe", "stone_hoe",
             "wooden_sword", "stone_sword", "furnace", "iron_pickaxe",
             "iron_axe", "iron_shovel", "iron_sword", "bucket", "shield"}
LEAVES = {"leaves", "leaves2"}
REACH = 3.5          # 挖的距离：样本局 4.05m 能挖断；站远一点免得钻进树冠
LEASH = 30.0         # 离出生点超过这个距离就先回撤

# ---- 视觉方向 ----
FOV_HALF = 35.0      # 水平半视角（度）：画面最左/最右约等于 ±35°
REASK_STEPS = 8      # v3.0：每 8 步重问一次（token 不计分，宁可多问）
REASK_MAX = 200      # 2026-11-12 由 12 提高：配合 max_calls=300，token 不计分、多问是净收益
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
FOCUS_LOCK = 120     # 进入专注时给的上限步数。必须 ≥ 单块最慢的破坏时间：
                     # 徒手砍木头要约 60 步（实测 61），原来 60 会在快砍断时放手、打断工作。
# ---- 丢失重捕：贴太近看不到时，退几步再看 ----
BACK_STEPS = 6       # 后退 6 步 ≈ 1.3 米
BACK_MAX = 2         # 一局最多重捕 2 轮
# ---- 距离估短：全程没命中过任何方块时，沿原方位再推 10 米（模型把远处的树说成「近」）----
EXTEND_M = 10.0
EXTEND_MAX = 2

# ============ v3.0 · 木制合成 ============
# 决策频率：token 不计分、也不计环境步，所以「多问模型」在效率分上是免费的；
# 这里把复核周期从 30 步压到 8 步，用 token 换成功率。
NEED_LOGS = 6                 # [我] 2026-11-19 定：6 根原木 = 24 板。
                              # 账：木镐 3 板 + 工作台 ×2 共 8 板 + 木棍 20 根需 5 板 = 16 板，
                              # 余 8 板留给熔炼燃料（熔 3 锭只需 2 板）。
CRAFT_INDEX = {               # 官方 action_items.json 的 craft_smelt_items 编号
    "planks": 29, "stick": 41, "crafting_table": 7,
    "wooden_pickaxe": 219, "stone_pickaxe": 207,
    "furnace": 119, "iron_ingot": 239, "iron_pickaxe": 146,
    "coal": 227, "torch": 48,
}
CRAFT_COOLDOWN = 3            # 发一次合成后等几步再读背包
PLACE_COOLDOWN = 3            # 放置工作台后等几步再看 nearby_tools
CRAFT_RETRY_MAX = 6           # 同一目标连续无进展几次就放弃
TABLES_WANTED = 1             # 工作台只做 1 张（[我] 2026-12-03 定）：合成完就拆回背包，
                              # 同一张带到矿井下继续用；以前做 2 张是留备用，没必要。
                              # （实测：只做 1 张时，挖到地下 5 格后 table 超出范围，
                              #   stone_pickaxe 的 craft[207] 连发几十次全部无效）
PLACE_PITCH = 50              # 放置前先低头 50°，让准心落在脚前地面的顶面
PLACE_REACH = 3.0             # 准心命中不超过这个距离才认为「可放置」
PICK_MAX = 40                 # PICK 阶段总步数上限，防止追着掉落点无限游走
S2_MAX = 60                   # 对准阶段步数上限，防止看得见够不到时无限前进
S3_MAX = 60                   # 挖掘阶段「够不到就走近」的步数上限
STALL_MAX = 40                # 看门狗：连续多少步「动作一样 + 位置没变」就判定空转并强制换阶段

# ============ 下挖参数 ============
DIG_MAX = 500                 # 下挖步数上限，防止无限挖
STONE_NEED = 3                # 单把石镐：3 圆石
STONE_PICKS_WANTED = 7       # 按 350 格矿道目标配 7 把石镐（一把 131 点 ≈ 54 格，
                             # 矿道 2.4 点/格）。石镐数只影响圆石，不影响木板：
                             # 木棍一次合成给 4 根，6 把(17 根)和 7 把(19 根)都是合 5 次。
FURNACE_NEED = 8              # 熔炉：8 圆石

# ---------- 第三种下矿法 · PAIR（两格交界下挖法，用户方案 2026-11-11）----------
# 与另两种的关系（三种并存，互不覆盖）：
#   dig_vertical = 1 格竖井，低头挖正下方，靠「挖掉就掉」下降（存档）
#   dig_alt      = 交替挖相邻格，目标格靠 floor(y)−1 推算（会打偏，存档）
#   dig_pair     = 站位跨两格 + 目标格全部由准心实际命中确定（当前主路径）
PAIR_TARGET_FRAC = 0.0   # 「两格交界」那一轴的坐标小数部分：0.0 = 方块边界（人跨两格）
PAIR_CENTER_FRAC = 0.5   # 另一轴要落在格中心：这样 AABB 只跨两列 × 一列，井恰好 2 格宽
                         # （若两轴都在 .0 上，人就跨 4 格，得挖 4 格才掉 —— 自检台实测）
PAIR_ALIGN_TOL = 0.16    # 对齐容差（格）：一次平移 0.216，取 0.16 可收敛不震荡
PAIR_EDGE_SAFE = 0.30    # 「非交界轴」离最近方块边界至少要有这么远，AABB 才只占一列。
                         # 注意格中心有 +0.5 和 −0.5 两种等价写法，判据只看绝对值。
PAIR_ALIGN_MAX = 16      # 对齐最多走多少步；超了→再对齐一轮（绝不硬挖）
PAIR_ALIGN_ROUNDS = 3    # 对齐最多重来几轮；仍不成 → 停手（用户定：对齐稳定后才施工）
PAIR_DROP_RETRY = 3      # 「两格都空了却没下落」最多重对齐几次，超了停手（不瞎挖第三列）
PAIR_DOWN_PITCH = 90     # 「看脚下」的俯仰绝对角（低头 90° 时准心读数 = 眼高 1.62）
PAIR_SIDE_PITCH = 90     # 挖邻列时从 90° 起步，逐步抬头直到准心离开本列
PAIR_SIDE_MIN_PITCH = 45 # 抬头到它仍在本列 → 邻列不可达，停手（不瞎挖）
PAIR_MINE_MAX = 100      # 单个方块最多攻击步数（2026-11-12 由 40 提高：
                         # 木头徒手约 3 秒 = 60 tick，40 步只有 2 秒，树干打不破）
PAIR_BLOCKER_MAX = 4     # 第二格上方最多先清掉几块挡路的（防止无限清）
DIG_RETRY_STEPS = 150    # 挖矿停手后，隔多少步允许重试（不再一局永久放弃）
DIG_MAX_RETRIES = 6      # 挖矿最多重试几轮
PAIR_TARGET_Y = 52       # 下矿目标深度（2026-11-12 [我] 定 52）：
                         # 铁矿 Y0–64 均匀分布，y≥64 没有；y<11 的洞穴/峡谷被岩浆灌满
                         # → 52 既在富集带内、又远离岩浆带，竖井步数也省
IRON_NEED = 3            # 铁镐要 3 个铁锭 → 3 个铁矿石
TUN_MINE_MAX = 180       # 水平矿道：单个方块最多攻击步数（[我] 2026-12-05：100 → 180）
TUN_RETREAT_MAX = 4      # 回退循环最多几轮（每轮沿来路退 3 格）
TUN_RETREAT_CELLS = 3    # 每轮回退几格
TUN_NO_ORE_MAX = 20      # 连续挖多少格没见矿就换方向
TUN_MAX_STEPS = 30000    # 水平矿道总步数上限（[我] 2026-12-03 定：6000 → 30000）
                         # 6000 步只够挖 75~95 格，而目标口径是 350 格 / 7 把石镐
                         # （`README` 4.8：350 格 ≈ 92% 命中）。按 63~83 步/格，
                         # 350 格 ≈ 22000~29000 步，取 30000 留余量；
                         # 正式局 3600 秒 ≈ 9 万步，仍在预算内。
                         # （原注释：2026-11-12 由 1500 提高）
PICK_RANK = {"wooden_pickaxe": 1, "stone_pickaxe": 2, "iron_pickaxe": 3}
# 拆工作台「砍多少步算打不破」：工作台硬度 2.5，徒手/镐敲都约 75 tick = 75 步
# （石头 1.5 硬度实测 17~22 步就破，对得上「1 步 = 1 tick」）。
# 原来只给 80 步 —— 只比理论值多 5 步，实战必失败（world-pumz57ix 步 447 实测）。
TBL_BREAK_MAX = 240
# [我] 2026-12-03 批准：拆台段是「捡回背包」才算完，这一段必须有**步数硬预算**——
# 以前整段能在原地转到步数耗光（world-j7gl7mob 步 2770~24000 只转头，2.1 万步零日志）。
TBL_BREAK_BUDGET = 240   # 从进入拆台那一步算起，超这么多步没捡回 → 收手回掘进
TBL_BREAK_AIM_MAX = 60   # 连续这么多次「瞄不到/走不到」→ 收手
TBL_PICK_TOL = 0.5       # 走到离「台子那一格中心」这么近才算到位（原来是 1.0）
TBL_PICK_WAIT = 10       # 到位后原地站这么多拍等掉落物自动入包
# 前进卡住自愈（[我] 2026-11-18 方案 A）：连续几步没挪动 → 破坏前方头格/脚格 → 查地板
TUN_ADV_STUCK = 3        # 连续几步位置不变就判定「被挡住」
# [我] 2026-11-18 口径：**只在这种情况下例外** —— 最后一块矿是「地板矿」（在地板层/
# 脚下层）时，熔炉不放矿格，改用「居中平视对齐轴 → 破坏面前的格 → 放熔炉」，
# 熔完破坏熔炉回收，再在熔炉空出来的那格放工作台合铁镐。
# 其它情况（熔炉正常放在矿格里）**保持原设计**：熔炼前照旧预放工作台。
SMELT_PREPLACE_TABLE = True
# ==== 临时验证开关（[我] 2026-11-18 要求；定稿前必须改回 None）====
# 作用：进水平矿道时强制一个初始掘进方向，用来在短场景里直奔已知矿脉、
# 验证「矿脉 → 熔炉 → 熔 3 锭 → 铁镐」这段下游链路。
# 依据：体素诊断显示 seed 44 出生点 +z 方向 13 格处有 8 块铁（(-7,53,257) 一窝）。
TUN_FORCE_HDIR = None    # [我] 2026-12-03 关掉：以前是 (0, 1)，强制矿道朝 +z 去凑 seed 44
                         # 那窝铁，属验证用临时开关。关掉后按实际朝向掘进。
TUN_ADV_CLEARS_MAX = 12  # 同一处最多清几次（沙砾会连锁塌落，4 次不够）→ 超了才停手
TUN_STABLE = 2           # 「准心不再命中该格」要连续几步才算稳定（防读数抖动误判）
# 沙土类（沙砾/沙子）：镐对它没有加速，破一块照样约 18 步，但**照样扣 1 点耐久**。
# [我] 2026-11-18：清这种方块前先把手里换成泥土，破完再换回镐 —— 省耐久，速度不变。
TUN_GRAVEL = {"gravel", "sand"}
TUN_SWAP_ITEM = "dirt"   # 换手用的杂物（优先泥土，没有就跳过换手）

# ==== 树阶段重写总开关（[我] 2026-11-25 定：默认关）====
# 关 = 完全走旧 S0/S1（行为与 11-18 那版一致，用于回归对比）；
# 开 = 空手→走到树旁这一段交给新的「快照 + 扇区探索 + W2 直奔」流水线，
#      走到树 3.5 格内就交回旧逻辑砍树/捡拾（砍/捡沿用已验证代码）。
TREE_V3 = True    # 实验：新的独立树阶段（tree_stage.py）
TREE_V2 = False   # 旧的"新链路"（TreeAttendant）已停用，保留开关以便回退
PAIR_HANDOFF = ("HANDOFF_C", "HANDOFF_P", "HANDOFF_Y")   # PAIR→矿道 交接三步的子阶段
PAIR_HANDOFF_TOL = 0.12    # 交接①「回到格中心」的容差（一步 0.216）
PAIR_HANDOFF_MAX = 10      # 交接①最多挪几步，超了就带着残差进矿道（只记日志）
PAIR_SETTLE = 10         # 挖完 / 待落地的观察步数上限
PAIR_MAX_STEPS = 1400    # PAIR 单次下挖的步数上限（与旧模块的 DIG_MAX 分开）
                         # 实测每层约 55~70 步、11 个圆石约需 800 步，DIG_MAX=500 会提前停

# ---- PAIR 前置保障 SITE（[我] 2026-11-18 口述算法，2026-11-18 [AI] 实现）----
# 目的：先确认「脚下这格 + 顺时针某个方向上的一格」能组成一块
#       「水平能自由横移的 2 格空腔」的站位，再去对齐；否则对齐必然被墙夹死。
SITE_CENTER_TOL = 0.12   # 居中判定：x / z 各自离格中心 ≤ 该值（一步 0.216）
SITE_YAW_TOL = 7         # 朝向判定：离目标轴向 ≤ 该角度就认（转头一格 = 15°）
SITE_MOVE_TOL = 0.10     # 走到交界判定：离交界 ≤ 该值就交 ALIGN
SITE_MAX_CLEAR = 6       # 单个方向最多清掉几块「非实体」挡路方块
# 无碰撞方块：射线若真的打到它们，就按 [我] 的要求「破坏该非实体方块」。
# （若环境射线直接穿过它们，则会读成「空腔」——功能上同样可以站，已在日志里区分。）
SITE_NOSOLID = {"tallgrass", "grass", "fern", "deadbush", "yellow_flower", "red_flower",
                "sapling", "vine", "torch", "reeds", "brown_mushroom", "red_mushroom",
                "double_plant", "snow_layer", "air",
                # [我] 2026-12-05：Malmo 把一格小草/花统称 plant —— 它会挡射线但不挡人，
                #   必须当"非实体、可打掉"，否则 PAIR 的 SITE 会读到 plant 就判"没地板"。
                #   f16/world-* 步 8000+ 就是这么四个方向全否、原地重测 46 轮。
                "plant", "wheat", "carrots", "potatoes"}

# ============ 感知参数：全向扫描的采样网格 ============
# 依据：行走模块设计.md §5 L2（pitch 45° 下视反解前方地面高度 g = EYE_H − d/√2）
# 一条射线只给一个点，但「射线命中格之前经过的格都是空气」，
# 所以 4 个方向 × 2 个俯仰 = 8 条射线就能反推出身边一小块格网。
EYE_H = 1.62                  # 眼高（实测：低头 90° 时准心读数 = 1.620）
SCAN_DYAWS = (0, 6, 12, 18)   # yaw 偏移（动作格，1 格 = 15°）：0° / 90° / 180° / 270°
SCAN_PITCHES = (45, 75)       # 俯仰角（度，正 = 低头）
SCAN_STEPS = len(SCAN_DYAWS) * len(SCAN_PITCHES)   # 8 条射线 = 8 步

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
            "snow_layer", "plant", "waterlily", "reeds", "cactus"}

# 不能作为「放置面」的方块：植物 / 花草 / 藤蔓 / 甘蔗 / 仙人掌 / 睡莲 / 雪层。
# 它们可被穿过、也撑不住方块 —— 往它们身上放工作台必定失败
# （实测：面=plant@0.91m 连试 6 次全部失败）。
NOT_PLACE_ON = set(PASSABLE) | {"torch", "fire", "air"}

# 同一份知识要同时给模型和本地闭合判定，避免"模型以为能放、本地放不下"。
SOLID_RULE = ("注意：草、花、高草、蘑菇、藤蔓、甘蔗、仙人掌、睡莲、雪层这类方块是"
              "「非实体、可穿过」的，不能作为放置方块的支撑面；判断能否站人 / 能否放置时，"
              "必须以石头、泥土、沙子、木头等实体方块为准。")

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FORWARD = [1, 0, 0, 12, 12, 0, 0, 0]

# ============ 脱困（用户 2026-11-11 决定：先整段交给 API）============
# 背景：本地 start_escape() 只会「右转 30°」，卡在 0.35 m 的泥土前会原地转圈
# （实测一局 61% 的步数都在扫视/转身，3500 步只砍到 2 个原木）。
# 现在改成：本地只负责给出「卡住了」这个事实，选什么动作由模型决定。
ESCAPE_PROMPT = """你在 Minecraft 里被方块卡住了，现在要脱困。
看这张第一人称截图，只输出一个 JSON，不要解释：
{"id": 5}
可选动作（id）：
0 前进
1 后退
2 左移
3 右移
4 原地跳
5 前进+跳
6 后退+跳
7 左移+跳
8 右移+跳
9 挖掉准心正对的方块
10 右转 90°
11 左转 90°
规则：
- 准心正对着一格挡路的方块（画面中央有明显的方块面）→ 优先选 9，其次选 5。
- 前方是一格高差/台阶 → 选 5。
- 前方是高处或悬空 → 选 1 后退，再考虑 10/11 换方向。
- 不要连续三次选同一个动作。
只输出 JSON，例如 {"id": 5}"""

# id → 8 整数动作
ESCAPE_ACTIONS = {
    0: [1, 0, 0, 12, 12, 0, 0, 0],
    1: [2, 0, 0, 12, 12, 0, 0, 0],
    2: [0, 1, 0, 12, 12, 0, 0, 0],
    3: [0, 2, 0, 12, 12, 0, 0, 0],
    4: [0, 0, 1, 12, 12, 0, 0, 0],
    5: [1, 0, 1, 12, 12, 0, 0, 0],
    6: [2, 0, 1, 12, 12, 0, 0, 0],
    7: [0, 1, 1, 12, 12, 0, 0, 0],
    8: [0, 2, 1, 12, 12, 0, 0, 0],
    9: [0, 0, 0, 12, 12, 3, 0, 0],
    10: [0, 0, 0, 12, 18, 0, 0, 0],
    11: [0, 0, 0, 12, 6, 0, 0, 0],
}
ESCAPE_STEPS = 8      # 选中一个动作后连做几步，再交回主循环
ESCAPE_MINE_STEPS = 26  # 「挖掘」要够挖掉一格（草/泥土徒手约 15~20 tick）
ESCAPE_MAX_ASKS = 120  # 一局最多问几次脱困（2026-11-12 由 8 提高：8 次在开局几百步就烧光，
                       # 之后 132 次脱困全部退化成「本地右转 30°」→ 原地打转）

DISCOVER_PROMPT = """你在 Minecraft 里找树（树干=棕色或白色的木头方块，树冠=绿色叶子）。
看这张第一人称截图，只输出一个 JSON，不要解释：
{"tree": true, "x": -1.0, "vertical": "up", "size": "near"}
规则：
- tree：画面里有没有树（只看树冠轮廓也算有）。
- x：树干中心相对画面中心的水平位置，最左 -1，正中 0，最右 +1。
- vertical：树干在画面中线以上填 up，中线附近 level，中线以下 down。
- size：near（树干占画面高度 1/3 以上）/ mid（树干完整）/ far（只有小轮廓）。
只输出 JSON，例如 {"tree": true, "x": -0.4, "vertical": "up", "size": "mid"}"""
# 把「非实体方块不能当放置面」这条规则也告诉模型，保持模型认知与本地判定一致
DISCOVER_PROMPT = DISCOVER_PROMPT + "\n" + SOLID_RULE


class EnvPerception:
    """局部环境感知模块（独立，可被挖掘 / 行走 / 恢复各层调用）。

    设计定论（用户 2026-11-11）：感知是**为寻路控制服务**的，不塞进下挖循环。
    挖掘只在开挖前调一次 start_scan()；之后每降一格只做一次 probe() 廉价检查。

    两种感知粒度：
      · 全向扫描 scan_step()：4 方向 × 2 俯仰 = 8 条射线 = 8 步，得到 env_map 格网
      · 单次探测 probe()      ：1 条 45° 前方射线，用距离反解地面高度 g（1~2 步）

    核心公式（来自 行走模块设计.md §5-L2）：
        g = EYE_H − d / √2          # 前方地面高度（相对脚下）
        g ≈ +1.3 墙    +1.0 一格台阶    0 平地    −1.2 一格下坡    −4 断崖
    目标格坐标：
        ty = floor(cy + g) − 1      # 方块 y 的顶面是 y+1，所以可挖块比顶面低 1
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.env_map = {}       # {(bx,by,bz): 方块名}
        self.base_yaw = None    # 扫描基准朝向（None = 需要重开扫描）
        self.idx = 0            # 当前采样序号
        self.pending = False    # 上一步发了转向，这一步该记录读数
        self.last = None        # 上一步的采样方向 (dyaw, pitch)
        self.front_d = None     # 45° 前方射线的距离
        self.front_name = None  # 45° 前方命中的方块名

    # ---------- 纯数学 ----------
    @staticmethod
    def g_of(d):
        """g = EYE_H − d/√2；d 为 45° 下视射线的命中距离。"""
        if not d:
            return None
        return EYE_H - float(d) / math.sqrt(2)

    @classmethod
    def terrain_of(cls, d):
        """把距离翻译成地形类别（阈值取自 §5-L2 的对照表）。"""
        g = cls.g_of(d)
        if g is None:
            return "void"
        if g > 1.5:
            return "wall"
        if g > 0.7:
            return "step"
        if g > -0.6:
            return "flat"
        if g > -3.0:
            return "slope"
        return "cliff"

    @staticmethod
    def below_block(observation):
        """脚下那一格的方块坐标（事实，不含任何决策）。"""
        px, py, pz = observation["position"]
        return (int(math.floor(px)), int(math.floor(py)) - 1, int(math.floor(pz)))

    @staticmethod
    def target_from_g(observation, g):
        """由 g 算出「前下方那一格」的方块坐标。"""
        px, py, pz = observation["position"]
        cx, cy, cz = int(math.floor(px)), int(math.floor(py)), int(math.floor(pz))
        yaw = math.radians(observation["orientation"]["yaw"])
        fx, fz = -math.sin(yaw), math.cos(yaw)
        return (cx + int(round(fx)), int(math.floor(cy + g)) - 1, cz + int(round(fz)))

    @staticmethod
    def aim_at_point(observation, tx, ty, tz):
        """对准任意一个**三维点**（不是格子中心）需要的 (yaw_bins, pitch_bins)。
        [我] 2026-11-29 新增：放置时瞄"地面格的顶面中心"用它 —— 保证射线从顶面进去。"""
        px, py, pz = observation["position"]
        eye = py + EYE_H
        dx = float(tx) - px
        dz = float(tz) - pz
        horiz = math.hypot(dx, dz)
        want_yaw = math.degrees(math.atan2(-dx, dz)) % 360
        want_pitch = math.degrees(math.atan2(eye - float(ty), max(0.3, horiz)))
        cur = observation["orientation"]
        dyaw = (want_yaw - cur["yaw"] + 540) % 360 - 180
        yb = max(-12, min(12, int(round(dyaw / 15))))
        pb = max(0, min(24, 12 + int(round((want_pitch - cur["pitch"]) / 15))))
        return yb, pb

    @staticmethod
    def aim_at(observation, bx, by, bz):
        """由目标格坐标算出对准它需要的 (yaw_bins, pitch_bins)。"""
        px, py, pz = observation["position"]
        eye = py + EYE_H
        dx = (bx + 0.5) - px
        dz = (bz + 0.5) - pz
        horiz = math.hypot(dx, dz)
        want_yaw = math.degrees(math.atan2(-dx, dz)) % 360
        want_pitch = math.degrees(math.atan2(eye - (by + 0.5), max(0.3, horiz)))
        cur = observation["orientation"]
        dyaw = (want_yaw - cur["yaw"] + 540) % 360 - 180
        yb = max(-12, min(12, int(round(dyaw / 15))))
        pb = max(0, min(24, 12 + int(round((want_pitch - cur["pitch"]) / 15))))
        return yb, pb

    @staticmethod
    def pitch_action(observation, target_deg):
        """把俯仰调到绝对角度 target_deg（正 = 低头）。"""
        cur = observation["orientation"]["pitch"]
        return max(0, min(24, 12 + int(round((target_deg - cur) / 15))))

    # ---------- 全向扫描 ----------
    def start_scan(self):
        self.base_yaw = None
        self.idx = 0
        self.pending = False
        self.env_map = {}

    def record(self, observation):
        """把当前准心射线写进格网（只记实心命中格）。"""
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        bx, by, bz = (hit.get("traced_block_x"), hit.get("traced_block_y"),
                      hit.get("traced_block_z"))
        if name is None or name in NO_HIT or bx is None:
            return None
        key = (int(bx), int(by), int(bz))
        self.env_map[key] = name
        return key

    def scan_step(self, observation):
        """返回下一步要发的动作；扫描结束时返回 None。"""
        if self.base_yaw is None:
            self.base_yaw = observation["orientation"]["yaw"]
            self.idx = 0
            self.pending = False
            self.env_map = {}
        if self.pending:
            self.record(observation)
            if self.last == (0, SCAN_PITCHES[0]):
                front = observation.get("crosshair_hit") or {}
                self.front_d = front.get("block_distance")
                self.front_name = front.get("block_name")
            self.pending = False
        if self.idx >= SCAN_STEPS:
            return None
        d = SCAN_DYAWS[self.idx // len(SCAN_PITCHES)]
        p = SCAN_PITCHES[self.idx % len(SCAN_PITCHES)]
        self.idx += 1
        want_yaw = (self.base_yaw + d * 15) % 360
        cur = observation["orientation"]
        dyaw = (want_yaw - cur["yaw"] + 540) % 360 - 180
        yb = max(-12, min(12, int(round(dyaw / 15))))
        pb = self.pitch_action(observation, p)
        self.pending = True
        self.last = (d, p)
        return [0, 0, 0, pb, 12 + yb, 0, 0, 0]

    # ---------- 单次廉价探测 ----------
    def probe_step(self, observation):
        """把俯仰压到 45° 并读前方距离。返回动作；已就位则返回 None 表示可以读 g。"""
        pb = self.pitch_action(observation, SCAN_PITCHES[0])
        if pb != 12:
            return [0, 0, 0, pb, 12, 0, 0, 0]
        front = observation.get("crosshair_hit") or {}
        self.front_d = front.get("block_distance")
        self.front_name = front.get("block_name")
        return None

    def summary(self):
        return (f"格网{len(self.env_map)}格 front={self.front_name}"
                f"@{self.front_d} g={self.g_of(self.front_d)}")


# ============ T8 · 防摔底线（本地每步；2026-11-25 树阶段重写第 1 批）============
class FallGuard:
    """防摔底线：只做「防止一步踩空」，不替代快照对悬崖/裂谷的判断。

    设计稿 §9（`docs/设计-树阶段重写.md`）：
      · 读「脚下 + 前方 3 格」；准心打空 = 报警；高差 g ≤ −3.0 = 悬崖（MC 摔落伤害从 3 格起）
      · 地形的主判断在快照（API），本地只是最后一道闸
    读数约定：45° 下视那条射线（game-reference §16）只覆盖前方约 1.62 米 ≈ 1 格多，
    所以「前方 3 格」= 每走 3 步复测一次，不是一条射线看 3 格。

    本类**只算事实 + 结论，不产生动作**（接线放到 T4/T6，避免现在干扰已跑通的行走逻辑）。
    """

    CLIFF_G = -3.0          # 高差 ≤ 这个值 = 悬崖（MC 摔落伤害从 3 格起）
    STEP_WARN_G = -1.0      # 比一格下坡还陡 → 报警但允许走（一格下坡本身无损）
    PROBE_EVERY = 3         # 前方读数每 3 步复测一次
    VOID_PITCH = 30.0       # 俯仰 ≥ 这个角度（往下看）还打空，才算"前面是深谷"

    @staticmethod
    def front_g(observation):
        """从当前准心读数反解前方地面高度 g；拿不到就 None。"""
        hit = observation.get("crosshair_hit") or {}
        return EnvPerception.g_of(hit.get("block_distance"))

    @staticmethod
    def verdict(g):
        """把一个 g 翻译成本地结论：ok / warn / cliff / void（打空 = 不知道，按危险处理）。"""
        if g is None:
            return "void"
        if g <= FallGuard.CLIFF_G:
            return "cliff"
        if g < FallGuard.STEP_WARN_G:
            return "warn"
        return "ok"

    @staticmethod
    def drop_gap(prev_y, now_y):
        """这一小步掉了多少格（>0 = 往下掉）。"""
        if prev_y is None or now_y is None:
            return 0.0
        return float(prev_y) - float(now_y)

    @classmethod
    def check(cls, observation, prev_y=None):
        """每步调一次，返回事实 + 结论（不产生动作，由调用方决定）。

        [我] 2026-11-25 修正：**打空只报警、不禁行**。
        正常平视时准心经常打空（正对远处/天空），把它当危险会把人锁死在原地
        （实测 `world-zkdx14nz`：开局每步都判"打空"→ 一直后退 → 40 步触发看门狗，循环 4 次）。
        禁行的唯一依据是「45° 下视读数明确读出悬崖 g ≤ −3」。
        """
        hit = observation.get("crosshair_hit") or {}
        g = cls.front_g(observation)
        v = cls.verdict(g)
        gap = cls.drop_gap(prev_y, observation["position"][1])
        # [我] 2026-11-26 纠正：**只有"已经往下看、还打空"才算危险**（前面是深谷）。
        # 平视时打空（看远处/天空）是常态，既不是危险也不需要复核 —— 之前把它当"要复核"，
        # 结果和"扫描要把俯仰放回 0°"每步互相覆盖，实测空转 5629 步。
        pitch = float((observation.get("orientation") or {}).get("pitch", 0.0))
        looking_down = pitch >= cls.VOID_PITCH
        void_danger = (v == "void" and looking_down)
        if v == "void" and not looking_down:
            v = "no_reading"          # 平视打空 = 这拍没读数，不是危险
        return {
            "g": g,
            "方块": hit.get("block_name"),
            "格": (hit.get("traced_block_x"), hit.get("traced_block_y"),
                   hit.get("traced_block_z")),
            "结论": "void" if void_danger else v,
            "可走": (v != "cliff") and not void_danger,
            "打空报警": void_danger,
            "需复核": False,          # 已经在往下看了，不需要再低头
            "掉落格数": round(gap, 2),
            "踩空事故": gap >= 2.0,
        }


# ============ T1 · 世界地图（树阶段重写 · 两层；2026-11-25）============
class WorldMap:
    """两层地图（设计稿 §4，A 方案：稀疏字典）。

    格层：走过的格子逐格记 —— 地板高度 / 水置信 / 水类型 / 访问次数 / 坡度 / 群系 / 标记 / 步号
    面层：整片只存**扇形几何**（中心方位 + 张角 + 半径带），查询时现算「这个点是否落在扇形内」
          —— 不铺成格子，省内存也不丢精度。

    方位角约定与项目其它地方一致：**0° = 朝 +z，90° = 朝 −x**
    （与 `EnvPerception.aim_at` 的 `want_yaw = atan2(−dx, dz)` 同一套）。

    两条规矩（设计稿 §4.4）：
      · 精度红线：8 格内算事实、8 格外只算「大概」→ `sure` 字段
      · 保质期 200 步：过期从「确定」降为「待复核」→ `fresh` / `expire`
    """

    WATER_TYPES = ("河流", "湖泊", "海洋", "水塘")
    SLOPES = ("上", "平", "下")
    MARKS = ("树", "卡住", "桥", "危险")
    CATEGORIES = ("地形", "群系", "水", "障碍")
    # 规模 → 张角（设计稿 §5.3）
    SPAN = {"窄": 10.0, "中": 20.0, "宽": 35.0}
    # 远近 → 半径带（设计稿 §5.3）
    BAND = {"近": (5.0, 12.0), "中": (12.0, 28.0), "远": (28.0, 60.0)}

    CONF_SURE_R = 8.0          # 8 格内算事实
    FRESH_STEPS = 200          # 信息保质期（步）
    W_NEW, W_OLD = 0.6, 0.4    # 权重融合：新 0.6 / 旧 0.4
    W_OVERRIDE_GAP = 7         # 新旧权差别 ≥ 这个值 → 直接覆盖（设计稿 §4.5 第③条）
    SAME_DIR = 15.0            # 「同一个对象」的方位容差

    def __init__(self):
        self.cells = {}        # {(x, z): {…八字段…}}
        self.faces = []        # [face dict]

    # ---------- 格层 ----------
    def note_cell(self, x, z, step, floor_y=None, water=0, water_type=None,
                  slope=None, biome=None, mark=None, danger=0):
        """记一格。**只写非空字段**，其它字段保持原值（快照/读数各管一部分）。

        `danger` = 本地读数确认的「这一格危险」，每次 +1，最高 3（可信度）。
        注意：**本地只看得到"那一格"**，区域级判断必须留给 API 快照的面层。
        """
        c = self.cells.setdefault((int(x), int(z)), {
            "地板": None, "水置信": 0, "水类型": None, "访问次数": 0,
            "坡度": None, "群系": None, "标记": set(), "步号": step,
            "危险置信": 0,
        })
        if floor_y is not None:
            c["地板"] = int(floor_y)
        if water:
            c["水置信"] = max(0, min(3, int(water)))
        if water_type in self.WATER_TYPES:
            c["水类型"] = water_type
        if slope in self.SLOPES:
            c["坡度"] = slope
        if biome:
            c["群系"] = biome
        if mark in self.MARKS:
            c["标记"].add(mark)
        if danger:
            c["危险置信"] = max(0, min(3, int(c.get("危险置信", 0)) + int(danger)))
            c["标记"].add("危险")
        c["步号"] = int(step)
        return c

    def visit(self, x, z, step):
        """每走一格 +1（用来避免重复走同一片）。"""
        c = self.note_cell(x, z, step)
        c["访问次数"] += 1
        return c["访问次数"]

    def cell(self, x, z):
        """读一格（返回副本；不存在返回 None）。"""
        c = self.cells.get((int(x), int(z)))
        if c is None:
            return None
        out = dict(c)
        out["标记"] = sorted(c["标记"])
        return out

    def danger_near(self, px, pz, radius=8.0):
        """这个点周围 radius 格内，各格「危险置信」之和（给选方向打分用）。"""
        total = 0
        r2 = float(radius) ** 2
        for (cx, cz), c in self.cells.items():
            if not c.get("危险置信"):
                continue
            if (cx + 0.5 - px) ** 2 + (cz + 0.5 - pz) ** 2 <= r2:
                total += int(c["危险置信"])
        return total

    def water_near(self, px, pz, radius=8.0):
        """这个点周围 radius 格内，各格「水置信」之和（[我] 2026-11-26：水改用格级统计）。"""
        total = 0
        r2 = float(radius) ** 2
        for (cx, cz), c in self.cells.items():
            if not c.get("水置信"):
                continue
            if (cx + 0.5 - px) ** 2 + (cz + 0.5 - pz) ** 2 <= r2:
                total += int(c["水置信"])
        return total

    # ---------- 面层 ----------
    @staticmethod
    def bearing(px, pz, ox, oz):
        """点 (px,pz) 相对原点 (ox,oz) 的世界方位角（0~360，0 = +z）。"""
        dx, dz = float(px) - float(ox), float(pz) - float(oz)
        return math.degrees(math.atan2(-dx, dz)) % 360.0

    @staticmethod
    def angle_diff(a, b):
        """两个方位角的夹角（0~180）。"""
        d = (float(a) - float(b)) % 360.0
        return min(d, 360.0 - d)

    @classmethod
    def point_in_face(cls, px, pz, face):
        """这个点是否落在该扇形面里（几何判定，唯一判据）。"""
        dx = float(px) - float(face["原点"][0])
        dz = float(pz) - float(face["原点"][1])
        dist = math.hypot(dx, dz)
        r_min, r_max = face["半径带"]
        if dist < r_min or dist > r_max:
            return False
        if dist <= 1e-9:
            return False
        return cls.angle_diff(cls.bearing(px, pz, *face["原点"]), face["中心方位"]) <= face["张角"]

    def add_face(self, category, name, weight, center_yaw, half_span,
                 r_min, r_max, step, origin, border=False, confidence=None, width=None):
        """加一个扇形面（面层一条记录）。

        同一个「类别 + 名字」且方位差 ≤15°、半径带重叠 → 认为是同一个对象，
        按设计稿 §4.5 做 **0.6 新 / 0.4 旧** 融合，并记「同向次数」（第三次起可当实据）。
        """
        old = self._same_face(category, name, center_yaw, r_min, r_max)
        if old is None:
            face = {
                "类别": category, "候选": {name: int(weight)},
                "交界": bool(border), "中心方位": float(center_yaw) % 360.0,
                "张角": float(half_span), "半径带": (float(r_min), float(r_max)),
                "置信": int(confidence if confidence is not None else weight),
                "原点": (float(origin[0]), float(origin[1])),
                "步号": int(step), "同向次数": 1,
                "宽度": float(width) if width is not None else None,
            }
            self.faces.append(face)
            return face
        if width is not None:
            old["宽度"] = float(width)
        # 设计稿 §4.5 的两条"直接覆盖"（[我] 2026-11-26 提醒还有这两条没做）：
        #   ② 同一来源连续两次给同一答案 → 直接覆盖
        #   ③ 新旧权差别 ≥7 → 直接覆盖（不再 0.6/0.4 慢慢磨）
        new_w = int(weight)
        old_w = int(old["候选"].get(name, 0))
        if old.get("上次新权重") == new_w or abs(new_w - old_w) >= WorldMap.W_OVERRIDE_GAP:
            old["候选"][name] = int(new_w)
            old["置信"] = int(max(confidence if confidence is not None else new_w, new_w))
        else:
            old["候选"][name] = self.blend_weight(old_w, new_w)
            old["置信"] = self.blend_weight(old["置信"], new_w)
        old["上次新权重"] = new_w
        old["步号"] = int(step)
        old["同向次数"] += 1
        # 多轮收缩（设计稿 §5.4）：第 2 次同向确认 → 半径带 ×0.7、张角收窄；
        # 第 3 次再收一次并标「实」（之后不再当先验）。两次矛盾不会走到这里（会另起一个面）。
        if old["同向次数"] in (2, 3):
            r0, r1 = old["半径带"]
            old["半径带"] = (round(r0 * 0.7, 2), round(r1 * 0.7, 2))
            old["张角"] = round(max(5.0, old["张角"] * 0.8), 2)
        if old["同向次数"] >= 3:
            old["实"] = True
        return old

    @staticmethod
    def blend_weight(old, new):
        """权重融合：新 0.6 / 旧 0.4，10 分制取整。"""
        return int(round(WorldMap.W_NEW * float(new) + WorldMap.W_OLD * float(old)))

    def _same_face(self, category, name, center_yaw, r_min, r_max):
        for f in self.faces:
            if f["类别"] != category or name not in f["候选"]:
                continue
            if self.angle_diff(f["中心方位"], center_yaw) > self.SAME_DIR:
                continue
            if r_max < f["半径带"][0] or r_min > f["半径带"][1]:
                continue
            return f
        return None

    def faces_at(self, px, pz, category=None, step=None, include_expired=False):
        """查询这个点落在哪些面里（可按类别过滤；默认剔除过期面）。"""
        out = []
        for f in self.faces:
            if category is not None and f["类别"] != category:
                continue
            if not include_expired and step is not None and not self.fresh(f, step):
                continue
            if self.point_in_face(px, pz, f):
                out.append(f)
        return out

    # ---------- 时效 ----------
    @staticmethod
    def fresh(face, step):
        """保质期 200 步：没过期 = 可信。"""
        return (int(step) - int(face["步号"])) <= WorldMap.FRESH_STEPS

    def expire(self, step):
        """把过期面的置信降一档（从「确定」降为「待复核」），返回降级了几个面。

        只降一次：降级后记 `降级=True`，避免每次调用都继续往下砍。
        """
        n = 0
        for f in self.faces:
            if f.get("降级"):
                continue
            if not self.fresh(f, step):
                f["置信"] = max(0, int(f["置信"]) - 2)
                f["降级"] = True
                n += 1
        return n

    def sure(self, px, pz, face):
        """精度红线：距原点 8 格内算事实，8 格外只算大概（不许拿它做「能不能走」的判决）。"""
        d = math.hypot(float(px) - face["原点"][0], float(pz) - face["原点"][1])
        return d <= self.CONF_SURE_R

    def summary(self):
        return f"格层{len(self.cells)}格 / 面层{len(self.faces)}面"


# ============ T2 · 环境快照：提示词 + 解析 + 画面→世界换算（2026-11-25）============
# 设计稿 §5：一次快照返回全部；模型只填「看见了」的项；位置只能取固定档，不许自编数字。
SNAPSHOT_TERRAIN = ("平地", "上坡", "下坡", "谷地", "山脊", "台地", "悬崖", "裂谷", "洞穴口")
SNAPSHOT_BIOMES = ("森林", "平原", "沙漠", "沼泽", "山地", "雪原", "沙滩", "热带草原", "丛林", "海洋")
SNAPSHOT_WATERS = ("河流", "湖泊", "海洋", "水塘")
SNAPSHOT_HAZARDS = ("悬崖边", "岩浆", "峡谷底", "树", "挡路草丛")
SNAPSHOT_REFS = ("坡顶", "山脊", "谷边", "河对岸", "台地边缘")   # 参照物封闭 5 个
SNAPSHOT_UPDOWN = ("上", "中", "下")
SNAPSHOT_BANDS = ("近", "中", "远")
SNAPSHOT_SIZES = ("窄", "中", "宽")
SNAPSHOT_FOV_HALF = 35.0        # 水平比例 ±1 对应 ±35°（设计稿 §5.3）
# 水宽只能从快照的「规模」档反推（设计稿 §7 规则②用宽度判「能不能跨」）：
SNAPSHOT_WIDTH = {"窄": 2.0, "中": 5.0, "宽": 10.0}

SNAPSHOT_PROMPT = """看这一帧 Minecraft 画面，只报你**确实看见**的东西，看不见的不要写。

只能从下面这些名字里选（不许自造名字）：
地形：{terrain}
群系：{biomes}
水：{waters}
危险/目标：{hazards}

严格按这个 JSON 输出，不要加解释、不要加别的字段：
{{"看到":[{{"名字":"树","水平":0.5,"上下":"中","远近":"近","规模":"中","权重":7}}],
 "交界":{{"有":false,"群系":[],"方位":0}},
 "关系":{{"对象":"","参照":"","关系":""}},
 "优先级":{{"类型":"","方位":0,"远近":"近"}}}}

字段取值范围（越界我就当没看见）：
· 水平：-1 / -0.5 / 0 / 0.5 / 1 （-1 最左，+1 最右）
· 上下：上 / 中 / 下
· 远近：近 / 中 / 远
· 规模：窄 / 中 / 宽（水与裂谷才填，其余填「中」）
· 权重：0~10 的整数（只给地形和群系填，其余填 0）
· 交界：只答「有/没有」；有就给两个群系名 + 方位
· 关系：对象 + 参照物 + 关系，参照物只能取「坡顶 / 山脊 / 谷边 / 河对岸 / 台地边缘」
· 优先级：整帧只填一条最该注意的（类型 + 方位 + 远近）

没有的东西就整项省略，别编。""".format(
    terrain="、".join(SNAPSHOT_TERRAIN), biomes="、".join(SNAPSHOT_BIOMES),
    waters="、".join(SNAPSHOT_WATERS), hazards="、".join(SNAPSHOT_HAZARDS))


def snapshot_category(name):
    """名字 → 类别（类别不让模型填，省一个容易写错的字段）。

    注意顺序：**先判水再判群系** —— 「海洋」在两张清单里都有，
    水是更具体的身份（宽度/禁行规则都按水走），所以水优先。
    """
    if name in SNAPSHOT_TERRAIN:
        return "地形"
    if name in SNAPSHOT_WATERS:
        return "水"
    if name in SNAPSHOT_BIOMES:
        return "群系"
    if name in SNAPSHOT_HAZARDS:
        return "障碍"
    return None


def _snap_h(x):
    """水平比例归一化到固定档；不是固定档就返回 None（丢弃该项）。"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    for slot in (-1.0, -0.5, 0.0, 0.5, 1.0):
        if abs(v - slot) <= 0.01:
            return slot
    return None


def _snap_choice(x, allowed):
    s = str(x).strip() if x is not None else ""
    return s if s in allowed else None


def parse_snapshot(text):
    """把模型回的那段 JSON 解析成规范结构；结构性坏掉返回 None（调用方沿用旧图）。

    容错策略：整体结构坏了 → None；**单项**越界（名字自造 / 档位越界）→ 只丢那一项。
    """
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1] if "```" in raw[3:] else raw[3:]
        if raw.lower().startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        data = json.loads(raw[i:j + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    # 「看到」必须是列表；给了别的东西 = 结构性坏了，整段作废（沿用旧图）
    seen_raw = data.get("看到")
    if seen_raw is not None and not isinstance(seen_raw, list):
        return None

    seen, dropped = [], 0
    for item in (seen_raw or []):
        if not isinstance(item, dict):
            dropped += 1
            continue
        name = str(item.get("名字", "")).strip()
        cat = snapshot_category(name)
        if cat is None:
            dropped += 1
            continue
        h = _snap_h(item.get("水平", 0))
        up = _snap_choice(item.get("上下", "中"), SNAPSHOT_UPDOWN)
        band = _snap_choice(item.get("远近", "中"), SNAPSHOT_BANDS)
        size = _snap_choice(item.get("规模", "中"), SNAPSHOT_SIZES)
        if h is None or up is None or band is None or size is None:
            dropped += 1
            continue
        try:
            weight = int(round(float(item.get("权重", 0) or 0)))
        except (TypeError, ValueError):
            weight = 0
        weight = max(0, min(10, weight))
        seen.append({"类别": cat, "名字": name, "水平": h, "上下": up,
                     "远近": band, "规模": size, "权重": weight})

    border = None
    b = data.get("交界")
    if isinstance(b, dict) and b.get("有"):
        biomes = [str(x).strip() for x in (b.get("群系") or [])
                  if str(x).strip() in SNAPSHOT_BIOMES]
        if len(biomes) >= 2:
            try:
                yaw = float(b.get("方位", 0) or 0) % 360.0
            except (TypeError, ValueError):
                yaw = 0.0
            border = {"群系": biomes[:2], "方位": yaw}

    rel = None
    r = data.get("关系")
    if isinstance(r, dict):
        ref = str(r.get("参照", "")).strip()
        obj = str(r.get("对象", "")).strip()
        if ref in SNAPSHOT_REFS and obj:
            rel = {"对象": obj, "参照": ref, "关系": str(r.get("关系", "")).strip()}

    prio = None
    p = data.get("优先级")
    if isinstance(p, dict):
        typ = str(p.get("类型", "")).strip()
        if typ:
            try:
                yaw = float(p.get("方位", 0) or 0) % 360.0
            except (TypeError, ValueError):
                yaw = 0.0
            prio = {"类型": typ, "方位": yaw,
                    "远近": _snap_choice(p.get("远近", "近"), SNAPSHOT_BANDS) or "近"}

    return {"看到": seen, "交界": border, "关系": rel, "优先级": prio, "丢弃": dropped}


def shift_band(band, updown):
    """上下槽位对距离带的影响：上方 → 外扩一档；下方 → 内收一档（设计稿 §5.3）。"""
    order = list(SNAPSHOT_BANDS)
    i = order.index(band) if band in order else 1
    if updown == "上":
        i = min(len(order) - 1, i + 1)
    elif updown == "下":
        i = max(0, i - 1)
    return order[i]


def snapshot_faces(parsed, yaw, step, origin):
    """快照 → 扇形面参数表（交给 WorldMap.add_face 用）。

    换算（设计稿 §5.3）：
      世界方位 = 当前朝向 + 水平比例 × 35°
      半径带   = 远近档（上/下再各挪一档）
      张角     = 规模档 窄 ±10° / 中 ±20° / 宽 ±35°
    """
    out = []
    if not parsed:
        return out
    for item in parsed.get("看到", []):
        band = shift_band(item["远近"], item["上下"])
        r_min, r_max = WorldMap.BAND[band]
        out.append({
            "类别": item["类别"], "名字": item["名字"],
            "权重": item["权重"],
            "中心方位": (float(yaw) + float(item["水平"]) * SNAPSHOT_FOV_HALF) % 360.0,
            "张角": WorldMap.SPAN[item["规模"]],
            "半径带": (r_min, r_max),
            "宽度": SNAPSHOT_WIDTH[item["规模"]] if item["类别"] == "水" else None,
            "步号": int(step), "原点": (float(origin[0]), float(origin[1])),
        })
    if parsed.get("交界"):
        b = parsed["交界"]
        out.append({
            "类别": "地形", "名字": "群系交界" + "+".join(b["群系"]),
            "权重": 6, "中心方位": b["方位"], "张角": SNAPSHOT_FOV_HALF,
            "半径带": WorldMap.BAND["中"], "步号": int(step),
            "原点": (float(origin[0]), float(origin[1])), "交界": True,
        })
    return out


# ============ T10 · 路线日志与路径图（2026-11-25）============
class RouteLog:
    """路线记录：**每步只读一次 position，0 额外环境步**（设计稿 §10）。

    · 路线点：累计走过 8 格落一个（林地/山地 6 格、沙漠 12 格）
    · 走过的格子：每个整数格 +1，用来算「重复率」
    · 扇区：以外出点为中心分 12 个 30° 扇区，走过即算覆盖
    两个指标：重复率 <20%、扇区覆盖率 >70%。
    """

    INTERVAL = {"森林": 6.0, "山地": 6.0, "沙漠": 12.0}
    DEFAULT_INTERVAL = 8.0
    SECTORS = 12

    def __init__(self):
        self.interval = self.DEFAULT_INTERVAL
        self.origin = None
        self.points = []          # [(step, x, y, z)]
        self.last = None
        self.acc = 0.0            # 距上一个路线点已走的距离
        self.cells = {}           # (x, z) -> 走过几次
        self.hits = {}            # 准心命中方块统计
        self.sectors = set()      # 走过的扇区号
        self.marks = (50, 100, 200, 400, 800)   # 第几个路线点时打一次汇总

    def set_biome(self, biome):
        """按群系换路线点间隔（林/山 6 格、沙漠 12 格）。"""
        name = str(biome or "")
        for key, val in self.INTERVAL.items():
            if key in name:
                self.interval = val
                return self.interval
        self.interval = self.DEFAULT_INTERVAL
        return self.interval

    def tick(self, observation, step):
        """每步调一次；返回这一步要打印的行（多半是空列表）。"""
        out = []
        px, py, pz = observation["position"]
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        self.cells[(cx, cz)] = self.cells.get((cx, cz), 0) + 1
        name = (observation.get("crosshair_hit") or {}).get("block_name")
        if name:
            self.hits[name] = self.hits.get(name, 0) + 1
        if self.origin is None:
            self.origin = (px, pz)
        else:
            b = WorldMap.bearing(px, pz, self.origin[0], self.origin[1])
            self.sectors.add(int(b // (360.0 / self.SECTORS)) % self.SECTORS)
        if self.last is not None:
            self.acc += math.hypot(px - self.last[0], pz - self.last[1])
        self.last = (px, pz)
        if self.acc >= self.interval:
            self.acc = 0.0
            self.points.append((int(step), round(px, 2), round(py, 2), round(pz, 2)))
            out.append(f"[ROUTE] step={step} x={px:.2f} y={py:.2f} z={pz:.2f} "
                       f"点={len(self.points)} 格={len(self.cells)}")
            if len(self.points) in self.marks:
                out.append(self.summary(step))
        return out

    def repeat_rate(self):
        """走过 ≥2 次的格数 / 走过的格数。"""
        if not self.cells:
            return 0.0
        twice = sum(1 for v in self.cells.values() if v > 1)
        return twice / float(len(self.cells))

    def coverage(self):
        """12 个扇区里走过几个。"""
        return len(self.sectors) / float(self.SECTORS)

    def summary(self, step=None):
        return (f"[ROUTE-SUM] step={step} 路线点={len(self.points)} 走过格={len(self.cells)} "
                f"重复率={self.repeat_rate() * 100:.1f}% 覆盖率={self.coverage() * 100:.1f}%"
                f"（扇区 {len(self.sectors)}/{self.SECTORS}）"
                f" 准心命中种类={len(self.hits)}")


# ============ T3 · 快照调度（自适应间隔 + 5 个触发器；2026-11-25）============
class SnapshotScheduler:
    """什么时候该问一次「周围长什么样」（设计稿 §5.1）。

    间隔：基准 **25 格** → 这次全空且置信高 **40 格** → 连续两次全空且同地形 **60 格（上限）**。
    立刻回 25 格的 5 个触发器：卡住 2 步 / 地形突变 / 上次先验被证伪 / 到达扇区边界 / 进入新群系或到达参照航点。

    本类只做「该不该问」，**不发模型调用**（接线在 T4/T6）；安全底线（防摔）不随间隔放宽。
    """

    BASE = 25.0
    EMPTY_1 = 40.0
    EMPTY_2 = 60.0
    # 设计稿说的是 5 个触发器，其中第 ⑤ 条「进入新群系 / 到达参照航点」在实现里拆成两条，
    # 因为两者来源不同（一个来自快照字段、一个来自航点到达）。逻辑上加起来还是那 5 件事。
    TRIGGERS = ("卡住", "地形突变", "先验被证伪", "扇区边界", "新群系", "到达航点")

    def __init__(self):
        self.interval = self.BASE
        self.anchor = None        # 上次快照时的位置 (x, z)
        self.odometer = 0.0       # 上次快照之后「实际走了多少格」（绕圈也算）
        self.empty_streak = 0     # 连续「全空」了几次
        self.pending = None       # 待触发的立即原因（触发器压进来的）
        self.shots = 0
        self.history = []         # [(step, 原因, 之后的间隔)]
        self.phase_interval = None  # 阶段专用的固定间隔（None = 用自适应间隔）

    def reset(self, pos=None):
        self.interval = self.BASE
        # pos 允许两种写法：(x, z) 或完整位置 (x, y, z)
        if pos:
            self.anchor = (float(pos[0]), float(pos[2]) if len(pos) > 2 else float(pos[1]))
        else:
            self.anchor = None
        self.odometer = 0.0
        self.empty_streak = 0
        self.pending = None
        self.shots = 0
        self.history = []

    # ---------- 触发器 ----------
    def note_trigger(self, name):
        """外部观察到某个触发条件 → 下一次 due() 立刻放行，并把间隔拉回基准。"""
        if name not in self.TRIGGERS:
            return False
        self.pending = name
        self.interval = self.BASE
        return True

    def note_stuck(self, consecutive=2):
        """卡住 2 步即触发（连坐两次明显没动）。"""
        if consecutive >= 2:
            return self.note_trigger("卡住")
        return False

    # ---------- 判定 ----------
    def add_distance(self, dist):
        """累计「实际走了多少格」。绕圈时直线距离回到 0，但里程一直在涨 —— 所以要用它判间隔。"""
        self.odometer += max(0.0, float(dist))

    def set_phase_interval(self, interval):
        """按阶段临时改间隔（[我] 2026-11-26：W2/高精度寻找期间每 3 格拍一次）。

        None = 恢复自适应间隔（W1 探索用 25 格省调用）。
        """
        self.phase_interval = None if interval is None else float(interval)

    def due(self, pos):
        """该不该现在发快照 → (要不要, 原因)。pos 可给 (x,z) 或 (x,y,z)。"""
        if self.pending:
            return True, self.pending
        if self.anchor is None:
            return True, "开局"
        px, pz = (float(pos[0]), float(pos[2]) if len(pos) > 2 else float(pos[1]))
        straight = math.hypot(px - self.anchor[0], pz - self.anchor[1])
        # 取「直线距离」和「累计里程」里大的那个：绕圈/来回走也算走过路，否则永远不问
        d = max(straight, self.odometer)
        th = self.phase_interval if self.phase_interval is not None else self.interval
        if d >= th:
            return True, f"已走 {d:.0f} 格（≥{th:.0f}）"
        return False, ""

    # ---------- 记一次结果 ----------
    def note_shot(self, pos, step, empty, changed=False):
        """记一次快照的结果并决定下次间隔；返回写日志用的一句话。"""
        self.shots += 1
        before = self.interval
        pz = float(pos[2]) if len(pos) > 2 else float(pos[1])
        self.anchor = (float(pos[0]), pz)
        self.odometer = 0.0
        self.pending = None
        if changed or not empty:
            self.empty_streak = 0
            self.interval = self.BASE
        else:
            self.empty_streak += 1
            self.interval = self.EMPTY_2 if self.empty_streak >= 2 else self.EMPTY_1
        line = (f"[SNAP] step={step} 第 {self.shots} 次快照 "
                f"{'全空' if empty else '有东西'}{'（有变化）' if changed else ''}"
                f" → 下次间隔 {before:.0f}→{self.interval:.0f} 格"
                f"（连续全空 {self.empty_streak} 次）")
        self.history.append((int(step), line, self.interval))
        return line


# ============ T9 · 关系航点（2026-11-25 树阶段重写第 2 批）============
class Waypoints:
    """关系航点（设计稿 §5.5）：解决「树从视野里消失后就找不到」。

    模型回的关系三元组（例：`树 + 坡顶 + 上面`）→ 本地把**参照物**写进面层当地形面，
    并当作航点：走到那个参照物附近就**无条件再问一次快照**（不受 25/40/60 间隔限制）。
    参照物封闭 5 个（坡顶/山脊/谷边/河对岸/台地边缘），防止模型自由发挥。
    """

    ARRIVE_TOL = 3.0        # 距目标点 ≤3 格就算到点

    def __init__(self, world=None):
        self.world = world
        self.items = []

    def add_from_relation(self, parsed, step, origin):
        """把一条关系变成「参照物面 + 航点」。找不到对象对应的面就放弃（返回 None）。"""
        rel = (parsed or {}).get("关系")
        if not isinstance(rel, dict):
            return None
        ref, obj = rel.get("参照"), rel.get("对象")
        if ref not in SNAPSHOT_REFS or not obj:
            return None
        src = None
        for f in (self.world.faces if self.world is not None else []):
            if obj in f["候选"]:
                src = f
                break
        if src is None:
            return None
        # 参照物沿用「对象」那一面的方位与半径带：关系说的就是同一方向上的东西
        r_lo, r_hi = src["半径带"]
        face = self.world.add_face("地形", ref, 6, src["中心方位"], src["张角"],
                                   r_lo, r_hi, step, origin)
        # 目标点 = 原点 + 方向 × 半径带下沿（走到参照物的近边就算到）
        ang = math.radians(face["中心方位"])
        target = (float(origin[0]) - math.sin(ang) * r_lo,
                  float(origin[1]) + math.cos(ang) * r_lo)
        item = {"参照": ref, "对象": obj, "关系": rel.get("关系", ""),
                "面": face, "目标点": target, "已到": False, "步号": int(step)}
        self.items.append(item)
        return item

    def check_arrival(self, px, pz):
        """这一步走到了哪个参照物（返回**刚到**的那几条，已到过的不再返回）。"""
        hit = []
        for it in self.items:
            if it["已到"]:
                continue
            tx, tz = it["目标点"]
            near = math.hypot(float(px) - tx, float(pz) - tz) <= self.ARRIVE_TOL
            inside = self.world is not None and self.world.point_in_face(px, pz, it["面"])
            if near or inside:
                it["已到"] = True
                hit.append(it)
        return hit

    def pending(self):
        return [it for it in self.items if not it["已到"]]

    def summary(self):
        return f"航点{len(self.items)}个（未到 {len(self.pending())}）"


# ============ T7 · 水的三条规则（判定部分；2026-11-25 树阶段重写第 3 批）============
class WaterGuard:
    """水的规则（设计稿 §7）：只做**判定**，「后退 1~2 格 → 换扇区」的动作留给 T4。

    ① 不靠近：水面周围 **2 格**内禁走
    ② 不过：水宽 **≥3 格** → 该扇区**永久放弃**（水宽只能从快照的「规模」档反推）
    ③ 不绕边：撞到水/禁走区 → 记录「要后退 + 换扇区」，绝不沿岸侧移

    水的一切判断**只来自快照字段**（面层「水」类别 / 格层水置信），本地不猜「水坑还是河」。
    到水面的距离用一个近似公式：径向超出量与切向超出量的合成（见 distance_to）。
    """

    NEAR_BUFFER = 2.0     # 规则①：距水面 2 格内禁走
    WIDE_LIMIT = 3.0      # 规则②：宽度 ≥3 格判不可跨越
    RETREAT = 2           # 规则③：撞到后要后退几格（T4 才执行）

    @staticmethod
    def distance_to(px, pz, face):
        """点到这块水「扇形区域」的近似距离（0 = 在水面区域内）。

        径向：超出半径带的部分（r_min − d 或 d − r_max）；
        切向：角差超出张角的部分对应的弧长（d·sin(超角)）。两者取勾股合成。
        """
        ox, oz = face["原点"]
        d = math.hypot(float(px) - ox, float(pz) - oz)
        r_lo, r_hi = face["半径带"]
        radial = 0.0
        if d < r_lo:
            radial = r_lo - d
        elif d > r_hi:
            radial = d - r_hi
        diff = WorldMap.angle_diff(WorldMap.bearing(px, pz, ox, oz), face["中心方位"])
        tang = 0.0
        if diff > face["张角"]:
            tang = d * math.sin(math.radians(diff - face["张角"]))
        return math.hypot(radial, tang)

    @classmethod
    def segment_hits(cls, px, pz, tx, tz, world, step=0.5):
        """从 (px,pz) 走到 (tx,tz) 这条直线，是否进入任何水面的缓冲带。

        [我] 2026-11-25：原来只拿「目标点」一个点判水，一滴水就能废掉整个 30° 扇区；
        改成沿路线采样求交，判的是**这条路穿不穿水**（形状判定），不是"这个方向有没有水"。
        """
        if world is None:
            return None
        length = math.hypot(float(tx) - float(px), float(tz) - float(pz))
        n = max(2, int(length / step) + 1)
        for i in range(n + 1):
            t = i / float(n)
            x = float(px) + (float(tx) - float(px)) * t
            z = float(pz) + (float(tz) - float(pz)) * t
            for f in world.faces:
                if f["类别"] != "水":
                    continue
                if cls.distance_to(x, z, f) <= cls.NEAR_BUFFER:
                    return f
        return None

    @classmethod
    def verdict(cls, px, pz, world):
        """这个点能不能走 → dict(可走 / 原因 / 到水距离 / 是不是宽水)。"""
        if world is None:
            return {"可走": True, "原因": "", "到水距离": None, "宽水": False}
        nearest = None
        for f in world.faces:
            if f["类别"] != "水":
                continue
            d = cls.distance_to(px, pz, f)
            if nearest is None or d < nearest[0]:
                nearest = (d, f)
        if nearest is None:
            return {"可走": True, "原因": "视野内没有记录到水", "到水距离": None, "宽水": False}
        d, face = nearest
        width = face.get("宽度")
        wide = width is not None and width >= cls.WIDE_LIMIT
        if d <= cls.NEAR_BUFFER:
            why = f"离水 {d:.1f} 格（缓冲 {cls.NEAR_BUFFER:.0f} 格内禁走）"
            if wide:
                face["放弃"] = True
                why += f"，且这块水宽约 {width:.0f} 格（≥{cls.WIDE_LIMIT:.0f}）→ 该扇区永久放弃"
            return {"可走": False, "原因": why, "到水距离": d, "宽水": wide}
        return {"可走": True, "原因": f"离水 {d:.1f} 格，外侧", "到水距离": d, "宽水": wide}

    @classmethod
    def bump(cls, px, pz, face=None):
        """撞到水/禁走区：只回报事实，动作（后退 + 换扇区）由 T4 执行。"""
        return {"后退格数": cls.RETREAT, "换扇区": True,
                "原因": "撞到水或禁走区，绝不沿岸侧移",
                "位置": (round(float(px), 2), round(float(pz), 2)),
                "该面": None if face is None else face.get("候选")}

    @staticmethod
    def abandoned(world):
        """已经被判定「永久放弃」的水面。"""
        if world is None:
            return []
        return [f for f in world.faces if f["类别"] == "水" and f.get("放弃")]


# ============ T4 · 动作组执行器（2026-11-25 树阶段重写第 2 批）============
class Skills:
    """动作组（设计稿 §6）：API 只给「组名 + 参数」，本地负责把它走完。

    5 个组（Step_up 与自动跳跃按 [我] 2026-11-25 的决定后置）：
      Turn_to(方位角) / Walk_forward(格数≤12) / Walk_to_point(x,z) / Look_round(4 向×2 档) / Clear_one

    统一外壳：每组都有 前置条件 / 执行方式 / 终止条件 / 成功判据；
    **组内每步自己核对**（走了多远、准心还是不是那格、朝向对不对），一不符立刻中止并回报。
    回报固定字段：组 / 参数 / 结果 / 步数 / 实际走格 / 被挡 / 终点误差。
    参数一律用「格」；1 格 ≈ 4.6 步。
    """

    CELL_STEPS = 4.6        # 平地理论值：1 格 ≈ 4.6 步（设计稿 §6.1）
    # [我] 2026-11-25 实测修正：真机走一段路，60 步只走 6~7 格 → **每格要 8.5~10 步**
    # （转向、绕坡、被挡都算在里面）。所以组内步数上限一律按这个值算，别再按理论值。
    CELL_STEPS_WALK = 8.5
    TURN_STEP = 15.0        # 转向吸附一档 = 15°
    TURN_TOL = 7.0          # 转向到位：角差 ≤7°
    BLOCK_EPS = 0.05        # 单步位移小于它就算「没动」
    BLOCK_STEPS = 3         # 连续 3 步没动 = 被挡
    JUMP_AT = 2             # 连续 2 步没动就先跳（[我] 2026-11-25：走不动就跳）
    JUMP_MAX = 3            # 一组里最多跳几次
    # 复用旧跳跃模块（2026-11-18 实测能上 1 格台阶）：连续 8 步「前进+起跳」，再判 y 净增
    JUMP_STEPS = 8
    Y_GAIN = 1.0
    JUMP_ACTION = [1, 0, 1, 12, 12, 0, 0, 0]
    UP_CLEAR_MAX = 26       # 挖「台阶上方那格」最多打几下
    TO_POINT_TOL = 1.5      # 走点到位：距目标 ≤1.5 格
    TO_POINT_MAX = 60       # 走点步数下限（实际按距离 ×8.5 ×1.3 算，见 start）
    CLEAR_MAX = 26          # 清一格最多 26 步
    CLEAR_GONE = 2          # 准心连续 2 步不再命中 = 方块已消失
    # 4 个方位（0/90/180/270，单位是转头格数）× 2 个俯仰（45° / 75°）= 8 条射线
    SCAN_RAYS = ((0, 45.0), (0, 75.0), (6, 45.0), (6, 75.0),
                 (12, 45.0), (12, 75.0), (18, 45.0), (18, 75.0))

    def __init__(self, world=None):
        self.world = world      # 可选：给 T1 地图，用来做「前置无水」检查
        self.run = None

    def busy(self):
        return self.run is not None

    def _say(self, msg):
        print(f"[SKILL] {msg}", flush=True)

    # ---------- 起步（前置条件在这里卡） ----------
    def start(self, name, observation=None, **params):
        if self.run is not None or observation is None:
            return False
        pos = observation["position"]
        run = {"组": name, "参数": dict(params), "步数": 0,
               "起步": (float(pos[0]), float(pos[2])), "上一位置": (float(pos[0]), float(pos[2])),
               "没动": 0, "被挡": False, "读数": []}
        if name == "Turn_to":
            if "方位" not in params:
                return False
            run["目标方位"] = float(params["方位"]) % 360.0
        elif name == "Walk_forward":
            cells = float(params.get("格数", 0) or 0)
            if cells <= 0:
                return False
            run["格数"] = min(12.0, cells)
            run["步数上限"] = int(run["格数"] * self.CELL_STEPS_WALK * 1.3) + 6
            run["跳"] = 0
            if not self._water_ok(pos[0], pos[2]):
                return False
        elif name == "Chop":
            if "cell" not in params:
                return False
            run["目标"] = tuple(int(v) for v in params["cell"][:3])
            run["P"] = tuple(run["目标"])
            run["C阶段"] = None
            run["面尝试"] = 0
            run["无进展"] = 0
        elif name == "Strafe":
            run["参数"] = dict(params)
            run["方向"] = int(params.get("方向", 1))
            if run["方向"] not in (1, 2):
                return False
            run["步数上限"] = 24
        elif name == "Walk_to_point":
            if "x" not in params or "z" not in params:
                return False
            run["目标点"] = (float(params["x"]), float(params["z"]))
            dist = math.hypot(run["目标点"][0] - float(pos[0]),
                              run["目标点"][1] - float(pos[2]))
            # 按实测步速给步数上限（而不是死写 60）
            run["步数上限"] = max(self.TO_POINT_MAX,
                                int(dist * self.CELL_STEPS_WALK * 1.3) + 10)
            run["跳"] = 0
            if not self._water_ok(run["目标点"][0], run["目标点"][1]):
                return False
        elif name == "Look_round":
            run["序号"] = 0
            run["基准朝向"] = float(observation["orientation"]["yaw"]) % 360.0
            run["步数上限"] = len(self.SCAN_RAYS) * 4
        elif name == "Clear_one":
            hit = observation.get("crosshair_hit") or {}
            cell = (hit.get("traced_block_x"), hit.get("traced_block_y"), hit.get("traced_block_z"))
            if cell[0] is None:
                return False            # 前置：准心必须已经指着要清的那一格
            run["起始格"] = (int(cell[0]), int(cell[1]), int(cell[2]))
            run["步数上限"] = self.CLEAR_MAX
            run["消失计数"] = 0
        else:
            return False
        self.run = run
        return True

    def _water_ok(self, px, pz):
        """前置：这个格能不能走 —— **只认格级证据**（走过了 / 准心确认过水）。

        [我] 定过：扇形只做方向降权、**绝不封路**。之前这里用 `WaterGuard.verdict`（吃扇形），
        结果快照一记水面就把"前进一格"永久拒掉 → NOOP 56%（`world-k8cmk5ee`）。
        """
        if self.world is None:
            return True
        if self.world.water_near(px, pz, 1.2) > 0:
            return False
        cell = self.world.cells.get((int(math.floor(px)), int(math.floor(pz)))) or {}
        return not bool(cell.get("水置信"))

    # ---------- 每步 ----------
    def step(self, observation):
        """返回 (动作, 回报或 None)。回报非空表示这个组结束了。"""
        r = self.run
        if r is None:
            return list(NOOP), None
        r["步数"] += 1
        name = r["组"]
        handler = {"Turn_to": self._turn_to, "Walk_forward": self._walk_forward,
                   "Walk_to_point": self._walk_to_point, "Look_round": self._look_round,
                   "Clear_one": self._clear_one, "Strafe": self._strafe,
                   "Chop": self._chop}[name]
        return handler(observation)

    def _chop(self, observation):
        """**砍树技能**（技能层的一个模块）：给定一个树干格，负责"对准 → 砍 → 上下块 → 砍"。

        [我] 2026-11-26 要求：砍必须是技能模块之一（和走点/转向/平移/清方块并列），
        不许塞回旧阶段机里。
        规则：
          ① 准心命中木头且够得着 → 攻击（**不许再改视角**，否则破坏进度清零）
          ② 没命中 → 对准目标格（转身体/抬头低头）
          ③ 目标格已经碎（不再是木头）→ 换到同列「上方那块」；上方不是木 → 先看「下方那块」
          ④ 连续 40 拍没砍碎任何东西 → 结束（回报：没砍到）
        """
        r = self.run
        pos = observation["position"]
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        dist = hit.get("block_distance")

        # ③ 目标格已碎 → 轮换到同列上方/下方
        if self._is_wood_name(name) and dist is not None and (int(hit["traced_block_x"]),
                                                             int(hit["traced_block_y"]),
                                                             int(hit["traced_block_z"])) == tuple(r["目标"]):
            r["无进展"] = 0
        elif r.get("上一格") is not None:
            tx, ty, tz = r["目标"]
            r["目标"] = (tx, ty + 1, tz)      # 先找上方那块
            r["上一格"] = None
            r["无进展"] = 0

        # ① 命中就砍（姿态完全不动）
        if self._is_wood_name(name) and dist is not None and float(dist) <= REACH:
            act = list(NOOP)
            act[5] = 3
            r["无进展"] = 0
            return act, None

        # ② 对准目标格
        yb, pb = EnvPerception.aim_at(observation, *r["目标"])
        if yb != 0 or pb != 12:
            act = list(NOOP)
            act[3] = pb
            act[4] = 12 + max(-12, min(12, int(yb)))
            r["无进展"] = r.get("无进展", 0) + 1
        else:
            # 角度已经对准但准心不是木头 → 往前挪一步靠近
            act = list(FORWARD)
            r["无进展"] = r.get("无进展", 0) + 1
        if r["无进展"] >= 40:
            return list(NOOP), self._finish("没砍到")
        return act, None

    @staticmethod
    def _is_wood_name(name):
        return name in {"wood", "log", "log2"}

    # ---------- C 模块：砍树（按 docs/设计-树阶段模块结构v2.md 第 6 条）----------
    @staticmethod
    def _aim_bins_to_point(observation, x, y, z):
        """把视角调到指向某个**点**（侧面中心用）：返回 (水平档, 俯仰档)。

        契约与 `aim_at` 一致：返回的是"相对当前朝向还要转几档"，0/12 表示已到位。
        """
        px, py, pz = observation["position"]
        yaw = float(observation["orientation"]["yaw"])
        pit = float(observation["orientation"]["pitch"])
        dx, dz = float(x) - float(px), float(z) - float(pz)
        want = math.degrees(math.atan2(-dx, dz)) % 360.0
        dyaw = (want - yaw + 540.0) % 360.0 - 180.0
        yb = int(round(dyaw / 15.0))
        horiz = math.hypot(dx, dz)
        want_p = math.degrees(math.atan2((float(py) + 1.62) - float(y), max(0.3, horiz)))
        pb = 12 + int(round((want_p - pit) / 15.0))
        return max(-12, min(12, yb)), max(0, min(24, pb))

    @staticmethod
    def face_centers(px, py, pz, bx, by, bz):
        """方块**侧面中心**（朝人的那一面），按到人的距离排序，取最近 2 个。

        方块 (bx,by,bz) 占 x∈[bx,bx+1]、y∈[by,by+1]、z∈[bz,bz+1]；
        四个水平侧面的中心分别在其 +x/-x/+z/-z 面心。人眼在 (px, py+1.62, pz)。
        """
        eye_y = float(py) + 1.62
        cx, cz = float(bx) + 0.5, float(bz) + 0.5
        faces = [(float(bx) + 1.0, float(by) + 0.5, cz),   # +x
                 (float(bx), float(by) + 0.5, cz),         # -x
                 (cx, float(by) + 0.5, float(bz) + 1.0),   # +z
                 (cx, float(by) + 0.5, float(bz))]         # -z
        faces.sort(key=lambda f: (f[0] - float(px)) ** 2 + (f[2] - float(pz)) ** 2)
        out = []
        for fx, fy, fz in faces[:2]:
            out.append((fx, fy, fz))
        return out

    def _chop(self, observation):
        """砍树模块（C）：C1 砍命中块 → C2 下方/上方逐块 → C3 终止。"""
        r = self.run
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        dist = hit.get("block_distance")

        def coords(h):
            return (int(h.get("traced_block_x")), int(h.get("traced_block_y")),
                    int(h.get("traced_block_z")))

        # 准心读数是否就是目标方块
        aimed = (name in WOODS or name in LEAVES) and dist is not None \
            and coords(hit) == tuple(r["目标"])

        # ① 命中目标方块 → 破坏（姿态不动）
        if aimed:
            if name in WOODS:
                act = list(NOOP)
                act[5] = 3
                r["无进展"] = 0
                return act, None
            # 命中的是树叶 → 也打（就是挡路的叶，C2② 的循环）
            act = list(NOOP)
            act[5] = 3
            r["无进展"] = 0
            return act, None

        # ② 瞄准：对目标格的两个侧面中心各尝试一次
        tries = r.get("面尝试", 0)
        faces = self.face_centers(observation["position"][0], observation["position"][1],
                                  observation["position"][2], *r["目标"])
        if tries < len(faces):
            fx, fy, fz = faces[tries]
            yb, pb = self._aim_bins_to_point(observation, fx, fy, fz)
            if yb != 0 or pb != 12:
                act = list(NOOP)
                act[3] = pb
                act[4] = 12 + max(-12, min(12, int(yb)))
                r["面尝试"] = tries + 1
                r["无进展"] = r.get("无进展", 0) + 1
                if r["无进展"] >= 40:
                    return list(NOOP), self._finish("没砍到")
                return act, None
        # ③ 两个面都试过（或角度已到位）但读数不是目标 → 换块
        r["面尝试"] = 0
        px, py, pz = tuple(r["目标"])
        stage = r.get("C阶段")
        if stage is None:
            r["C阶段"] = "下方"
            r["目标"] = (px, py - 1, pz)
        elif stage == "下方":
            r["C阶段"] = "上方"
            r["目标"] = (r.get("P", (px, py + 1, pz))[0],
                         r.get("P", (px, py + 1, pz))[1] + 1, r.get("P", (px, py + 1, pz))[2])
        else:
            return list(NOOP), self._finish("上下链断")
        r["无进展"] = r.get("无进展", 0) + 1
        if r["无进展"] >= 40:
            return list(NOOP), self._finish("没砍到")
        return list(NOOP), None

    def _strafe(self, observation):
        """**纯平移一格**（左 1 / 右 2），朝向完全不变。

        [我] 2026-11-26：之前"左移/右移"用走点组，走点组会先转向目标点 →
        看起来像"右转完又转回去"，还会和 W2 的转向抽搐。
        """
        r = self.run
        pos = observation["position"]
        here = (float(pos[0]), float(pos[2]))
        moved = self._dist(r["上一位置"], here) if r.get("上一位置") else 0.0
        r["上一位置"] = here
        if moved >= 0.85:
            return list(NOOP), self._finish("成功")
        act = list(NOOP)
        act[1] = int(r["参数"].get("方向", 1))
        return act, None

    # ---------- 工具 ----------
    @staticmethod
    def _wrap(deg):
        return (float(deg) + 540.0) % 360.0 - 180.0

    @staticmethod
    def _dist(a, b):
        return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))

    def _turn_bins(self, dyaw):
        return max(-12, min(12, int(round(dyaw / self.TURN_STEP))))

    def _finish(self, result, note=""):
        r = self.run
        self.run = None
        pos_ok = r.get("上一位置")
        walked = self._dist(r["起步"], pos_ok) if pos_ok else 0.0
        return {
            "组": r["组"], "参数": r["参数"], "结果": result, "步数": r["步数"],
            "实际走格": round(walked, 2), "被挡": bool(r["被挡"]),
            "终点误差": round(r.get("终点误差", 0.0), 2),
            "读数": r.get("读数", []), "说明": note,
        }

    # ---------- 各组 ----------
    def _turn_to(self, observation):
        r = self.run
        dyaw = self._wrap(r["目标方位"] - observation["orientation"]["yaw"])
        r["终点误差"] = abs(dyaw)
        if abs(dyaw) <= self.TURN_TOL:
            return list(NOOP), self._finish("成功")
        act = list(NOOP)
        act[4] = 12 + self._turn_bins(dyaw)
        return act, None

    def _two_block_wall(self, observation):
        """沿用旧逻辑的判据：**准心距离 ≤0.8 米且是实体方块 = 贴住 2 格以上的墙**。

        [我] 2026-11-26：这种墙跳不过去（实测 238 段跳跃里 77% 毫无进展），
        所以**不跳、直接转**；只有 >0.8 米的一格台阶才值得跳。
        """
        hit = observation.get("crosshair_hit") or {}
        name, dist = hit.get("block_name"), hit.get("block_distance")
        if dist is None or name is None:
            return False
        return float(dist) <= ATTACHED_D and name not in NO_HIT and name not in PASSABLE

    def _jump_step(self, observation, r):
        """走不动时复用旧跳跃模块的做法：**连续 8 步「前进+起跳」**，再看 y 净增。

        返回 (动作, 状态)：状态 "jumping"=继续跳、"jumped"=上去了、"failed"=没上去、"none"=没在跳。
        （[我] 2026-11-25：之前只跳一步就放弃，所以整局卡在一格台阶前 92% 的步数没位移。）
        """
        st = r.get("跳中")
        if st is None:
            if r["没动"] < self.JUMP_AT or r.get("跳", 0) >= self.JUMP_MAX:
                return None, "none"
            if self._two_block_wall(observation):
                return None, "wall"          # 2 格墙：跳不上去，交给调用方直接换方向
            st = r["跳中"] = {"y0": observation["position"][1], "n": 0}
            r["跳"] = r.get("跳", 0) + 1
        st["n"] += 1
        if st["n"] <= self.JUMP_STEPS:
            return list(self.JUMP_ACTION), "jumping"
        gain = observation["position"][1] - st["y0"]
        r["跳中"] = None
        if gain >= self.Y_GAIN:
            r["没动"] = 0
            return list(FORWARD), "jumped"
        return None, "failed"

    CLEARABLE = ("leaves",)   # [我] 2026-11-26：只挖树叶；别的方块一律不挖（不泛化）
    WATER_NAMES = ("water", "flowing_water")

    def _water_ahead(self, observation):
        """用**每步已有的那条准心读数**顺手判水（不额外花步数）。

        [我] 2026-11-26：既然每步都要读准心判断坡/崖，同一次读数就能看出前方是不是水；
        是水就停下、转 30° 绕开，别一脚踩进去淹死（上一局溺水死了 2 次）。
        """
        hit = observation.get("crosshair_hit") or {}
        # [我] 定过：**能不能迈这一步只看准心那一条射线**（水=停+转30°）；
        # 水面扇形只用于方向降权，**不能用来封路**
        # （2026-11-26 我加过"扇形线段求交"，结果每步都判水 → 低头/回平视来回 5980 步）
        return hit.get("block_name") in self.WATER_NAMES

    def _water_turn(self, observation, r, act):
        """前方疑似是水 → **先低头检查看清**（[我] 早前就要求过：遇水/遇崖先低头看清，不许猜）。

        ① 俯仰还没低下去 → 先低头 45°（这一拍不做别的）
        ② 低头读数：确实是 `water` → 记进格层，停步、转 30° 绕
        ③ 低头读数不是水（冰/雪/草地）→ 恢复平视，继续走（冰能走，只是滑）
        """
        r["避水"] = r.get("避水", 0) + 1
        hit = observation.get("crosshair_hit") or {}
        pitch = float((observation.get("orientation") or {}).get("pitch", 0.0))
        if pitch < 30.0:
            r["查水"] = True
            self.checking_water = True      # 水检查进行中 → 自动回平视让位（否则两段逻辑互抢）
            out = list(NOOP)
            out[3] = EnvPerception.pitch_action(observation, 45.0)
            return out
        r["查水"] = False
        self.checking_water = False
        if hit.get("block_name") in self.WATER_NAMES:
            if self.world is not None and hit.get("traced_block_x") is not None:
                self.world.note_cell(int(hit["traced_block_x"]), int(hit["traced_block_z"]),
                                     observation.get("step") or 0, water=2)
            self._say("低头确认：前方是水 → 记进地图 + 回正视角，交给模型自己绕（本地不转）")
            w2r = getattr(self, "w2", None)
            if isinstance(w2r, dict):
                w2r["wet_note"] = True      # 下一次询问时把"前方是水"当事实告诉模型
            # [我] 2026-11-26 定：**撤掉本地自动转 30°**，只上报事实、由模型决定怎么绕。
            # 这一组就此结束（回正视角），下一次询问把"前方是水"带给模型。
            out = list(NOOP)
            out[3] = EnvPerception.pitch_action(observation, 0.0)
            self.pending_water = out        # 让调用方先回正这一拍，再结束本组
            return None
        out = list(NOOP)
        out[3] = EnvPerception.pitch_action(observation, 0.0)   # 不是水 → 回平视继续走
        return out

    def _clear_above(self, observation, r):
        """跳不上去时：**先瞄一眼确认**，头上/前方那格是不是树叶，是才挖掉。

        [我] 2026-11-26 明确：不许泛化成"见方块就挖"。只处理「树叶把头顶空间压住」这一种：
          候选 = 头顶正上方（脚底+2）→ 前方格上方 → 前方格本身
          只有瞄到的那格**确实是 leaves** 才动手；否则不挖，交给调用方换方向。
        状态：aim / mine / wait / done（挖掉了）/ none（不是这种情况）。
        """
        hit = observation.get("crosshair_hit") or {}
        if r.get("清上方") is None:
            r["清上方"] = False
            pos = observation["position"]
            fx, fz = (hit.get("traced_block_x"), hit.get("traced_block_z"))
            feet = int(math.floor(float(pos[1])))
            cands = []
            if fx is not None:
                cands = [(int(fx), feet + 2, int(fz)),        # 前方格上方（跳跃时头部会撞到这）
                         (int(math.floor(pos[0])), feet + 2, int(math.floor(pos[2]))),  # 头顶正上方
                         (int(fx), feet + 1, int(fz))]        # 前方格本身
            r["清候选"] = cands
            r["清上方"] = True
        cands = r.get("清候选") or []
        if not cands:
            return None, "none"
        cell = cands[0]
        yb, pb = EnvPerception.aim_at(observation, *cell)
        act = list(NOOP)
        if yb != 0 or pb != 12:
            act[3] = max(0, min(24, pb))
            act[4] = 12 + max(-12, min(12, yb))
            return act, "aim"
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        name = hit.get("block_name")
        on_target = cur[0] is not None and (int(cur[0]), int(cur[1]), int(cur[2])) == cell
        if on_target and name in self.CLEARABLE:
            if r.get("清上方打", 0) == 0:
                self._say(f"确认：{cell} 是 {name}（挡在头上）→ 挖掉它")
            r["清上方打"] = r.get("清上方打", 0) + 1
            act[5] = 3
            if r["清上方打"] > self.UP_CLEAR_MAX:
                return None, "done"
            return act, "mine"
        # 瞄到的不是树叶（或没对上）→ 换下一个候选；全部不是就放弃
        cands.pop(0)
        if not cands:
            return None, "none"
        return list(NOOP), "wait"

    def _walk_forward(self, observation):
        r = self.run
        r["上一步走"] = True
        pos = (float(observation["position"][0]), float(observation["position"][2]))
        moved = self._dist(r["上一位置"], pos)
        walked = self._dist(r["起步"], pos)
        r["上一位置"] = pos
        r["没动"] = r["没动"] + 1 if moved < self.BLOCK_EPS else 0
        r["被挡"] = r["没动"] >= self.BLOCK_STEPS
        jump_act, jump_status = self._jump_step(observation, r)
        if jump_status == "jumping":
            return jump_act, None
        if jump_status == "wall":
            r["被挡"] = True
            return list(NOOP), self._finish("中止", "贴住 2 格墙，跳不上去 → 换方向")
        if jump_status == "failed":
            # 跳不上去：先抬头挖掉「台阶上方那格」（树叶），再给一次跳的机会
            a, st = self._clear_above(observation, r)
            if st in ("aim", "mine", "wait"):
                return (a if a is not None else list(NOOP)), None
            r["没动"], r["跳"] = 0, 0
            if not r.get("清后再跳过"):
                r["清后再跳过"] = True
                return list(NOOP), None
            return list(NOOP), self._finish("中止", "清掉上方仍上不去")
        if r["被挡"] and jump_status != "jumped":
            return list(NOOP), self._finish("中止", "连续没动，判定被挡")
        if walked >= 0.8 * r["格数"]:
            return list(NOOP), self._finish("成功")
        if r["步数"] > r["步数上限"]:
            return list(NOOP), self._finish("超时")
        act = list(NOOP)
        act[0] = 1
        if self._water_ahead(observation):          # 同一条准心读数顺手判水
            turned = self._water_turn(observation, r, act)
            if turned is None:
                return list(NOOP), self._finish("中止", "前方是水，绕不开")
            return turned, None
        return act, None

    def _walk_to_point(self, observation):
        r = self.run
        pos = observation["position"]
        here = (float(pos[0]), float(pos[2]))
        moved = self._dist(r["上一位置"], here)
        r["上一位置"] = here
        tx, tz = r["目标点"]
        left = math.hypot(tx - here[0], tz - here[1])
        r["终点误差"] = left
        if left <= self.TO_POINT_TOL:
            return list(NOOP), self._finish("成功")
        # 【水】走点组也必须先查水（[我] 2026-11-26：之前这函数一行水检查都没有，
        #  W1 扇区走路就是这么走进湖里淹死的）。疑似水 → 低头检查；确认是水 → 停步转 30°。
        act_w = list(NOOP)
        if self._water_ahead(observation):
            out_w = self._water_turn(observation, r, act_w)
            if out_w is None:
                # 确认是水 → 先把视角回正这一拍，再结束本组（下一次询问会把"前方是水"给模型）
                pend = getattr(self, "pending_water", None)
                self.pending_water = None
                self.run = None
                if pend is not None:
                    return pend, None
                return list(NOOP), self._finish("中止（水挡路）")
            return out_w, None

        # 只有「上一步确实在走」时没动才算被挡（纯转头那几步本来就不产生位移）
        if r.get("上一步走"):
            r["没动"] = r["没动"] + 1 if moved < self.BLOCK_EPS else 0
        else:
            r["没动"] = 0
        # 走不动 → 复用旧跳跃模块：连续 8 步「前进+起跳」再看 y 净增（**先跳，再判被挡**）
        jump_act, jump_status = self._jump_step(observation, r)
        if jump_status == "jumping":
            return jump_act, None
        if jump_status == "wall":
            r["被挡"] = True
            return list(NOOP), self._finish("中止", "贴住 2 格墙，跳不上去 → 换方向")
        if jump_status == "failed":
            a, st = self._clear_above(observation, r)
            if st in ("aim", "mine", "wait"):
                return (a if a is not None else list(NOOP)), None
            r["没动"], r["跳"] = 0, 0
            if not r.get("清后再跳过"):
                r["清后再跳过"] = True
                return list(NOOP), None
            r["被挡"] = True
            return list(NOOP), self._finish("中止", "清掉上方仍上不去")
        if jump_status == "jumped":
            r["没动"] = 0
        if r["没动"] >= self.BLOCK_STEPS:
            r["被挡"] = True
            return list(NOOP), self._finish("中止", "连续没动，判定被挡")
        if r["步数"] > self.TO_POINT_MAX:
            return list(NOOP), self._finish("超时")
        want = math.degrees(math.atan2(-(tx - here[0]), tz - here[1])) % 360.0
        dyaw = self._wrap(want - observation["orientation"]["yaw"])
        act = list(NOOP)
        bins = self._turn_bins(dyaw)
        r["上一步走"] = abs(dyaw) <= 15.0
        if abs(dyaw) > 15.0:
            act[4] = 12 + max(-2, min(2, bins))     # >45° 先转 90°、15~45° 先转
            return act, None
        act[0] = 1                                   # ≤15° 边走边修
        if abs(dyaw) > self.TURN_TOL:
            act[4] = 12 + max(-1, min(1, bins))
        if self._water_ahead(observation):           # 同一条准心读数顺手判水
            turned = self._water_turn(observation, r, act)
            if turned is None:
                return list(NOOP), self._finish("中止", "前方是水，绕不开")
            return turned, None
        return act, None

    def _look_round(self, observation):
        r = self.run
        cur = observation["orientation"]
        base = r["基准朝向"]
        if r["序号"] >= len(self.SCAN_RAYS):
            # 扫完回正：朝向回基准、俯仰回平视（跟矿道「回平视」同一个习惯）
            dyaw = self._wrap(base - cur["yaw"])
            act = list(NOOP)
            if abs(dyaw) > self.TURN_TOL:
                act[4] = 12 + self._turn_bins(dyaw)
            if abs(cur["pitch"]) > self.TURN_TOL:
                act[3] = 12 + max(-12, min(12, int(round(-cur["pitch"] / self.TURN_STEP))))
            if act[3] != 12 or act[4] != 12:
                return act, None
            return list(NOOP), self._finish("成功")
        dyaw_bins, pitch_deg = self.SCAN_RAYS[r["序号"]]
        # 射线方位是**相对基准朝向**的，所以每步都按「基准 + 偏移」算还差多少
        want_yaw = (base + dyaw_bins * self.TURN_STEP) % 360.0
        dyaw = self._wrap(want_yaw - cur["yaw"])
        want_pitch_bins = int(round((pitch_deg - cur["pitch"]) / self.TURN_STEP))
        act = list(NOOP)
        if abs(dyaw) > self.TURN_TOL:
            act[4] = 12 + self._turn_bins(dyaw)
        if want_pitch_bins != 0:
            act[3] = 12 + max(-12, min(12, want_pitch_bins))
        if act[3] != 12 or act[4] != 12:
            return act, None
        hit = observation.get("crosshair_hit") or {}
        r["读数"].append({
            "方位档": dyaw_bins, "俯仰": pitch_deg,
            "方块": hit.get("block_name"), "距离": hit.get("block_distance"),
            "格": (hit.get("traced_block_x"), hit.get("traced_block_y"),
                   hit.get("traced_block_z")),
        })
        r["序号"] += 1
        return list(NOOP), None

    def _clear_one(self, observation):
        r = self.run
        hit = observation.get("crosshair_hit") or {}
        cell = (hit.get("traced_block_x"), hit.get("traced_block_y"), hit.get("traced_block_z"))
        same = cell[0] is not None and (int(cell[0]), int(cell[1]), int(cell[2])) == r["起始格"]
        if same:
            r["消失计数"] = 0
            act = list(NOOP)
            act[5] = 3                   # 攻击
            if r["步数"] > r["步数上限"]:
                return list(NOOP), self._finish("超时", "打了 26 步还在")
            return act, None
        r["消失计数"] += 1
        if r["消失计数"] >= self.CLEAR_GONE:
            return list(NOOP), self._finish("成功", "准心连续两步不再命中该格")
        if r["步数"] > r["步数上限"]:
            return list(NOOP), self._finish("超时")
        return list(NOOP), None


# ============ T6 · W1 分扇区探索（2026-11-25 树阶段重写第 3 批）============
class Explorer:
    """W1 探索：360° 分扇区，按「探索度低 + 无水 + 无悬崖」选方向；不设步数上限，用半径扩张。

    扇区：均分 **12 个 30°**（数量待 [我] 拍板，改 SECTORS 即可；8 个 45° 也支持）
    探索度：该扇区「走过的格数 / 目标格数」，目标格数 = 20 × (半径档/40)
    选方向打分（10 分制之外的单一口径，方便手算）：
        score = 100×(1−探索度) + 15×(从没选过) − 30×有水 − 45×有悬崖 − 10×选过次数 − 20×是上一次那个
    半径扩张：40 → 60 → 80 格；条件是**所有未放弃扇区**探索度都 ≥0.8（不是按步数）。
    """

    SECTORS = 12
    # 每圈比上一圈远 40 格：视野有效半径约 35~45 格，圈距 <40 会大量重复走同一片。
    # 不设上限：没有树就一圈一圈往外扩（[我] 2026-11-25 定），看到树立刻转 W2。
    RADII = (40.0, 80.0, 120.0, 160.0, 200.0, 240.0)
    CELL_TARGET = 20.0       # 半径 40 格时，一个扇区走过 20 格就算「探过」
    EXPAND_AT = 0.8
    SKIP_MAX = 4             # 同一方向连续失败几次才「暂时跳过」（不是永久放弃）
    CLIFF_NAMES = ("悬崖", "裂谷", "峡谷底")

    def __init__(self, origin=None, world=None):
        self.origin = origin
        self.world = world          # 可选：给 T1 地图，用来按「格层危险置信」扣分
        self.level = 0
        self.last = None
        self.sectors = [{"序号": i, "方位": i * (360.0 / self.SECTORS),
                         "走过": 0.0, "选过": 0, "水": False, "悬崖": False, "放弃": False}
                        for i in range(self.SECTORS)]
        self.skips = {}          # 每个方向连续失败次数（只降权/暂时跳过，不永久放弃）

    # ---------- 方位 ----------
    def sector_of(self, px, pz):
        if self.origin is None:
            return 0
        b = WorldMap.bearing(px, pz, self.origin[0], self.origin[1])
        return int(b // (360.0 / self.SECTORS)) % self.SECTORS

    def target_cells(self):
        return self.CELL_TARGET * (self.RADII[self.level] / 40.0)

    def progress(self, s):
        return min(1.0, s["走过"] / self.target_cells())

    # ---------- 打分与选择 ----------
    def danger_penalty(self, s):
        """这个扇区方向上的「危险格置信」越高，扣分越多（[我] 2026-11-25）。

        只扣分、不永久放弃：本地的危险格只是「那一格不能踩」，不等于整片不能走；
        真要走不动，由组内的「走不动→跳→中止」去兜。
        """
        if self.world is None or self.origin is None:
            return 0.0
        r = self.RADII[self.level] * 0.3
        ang = math.radians(s["方位"])
        px = self.origin[0] - math.sin(ang) * r
        pz = self.origin[1] + math.cos(ang) * r
        return min(40.0, 8.0 * self.world.danger_near(px, pz, 8.0))

    def water_penalty(self, s):
        """这个方向上的「水格」越多，扣分越多（[我] 2026-11-26：水改成格级统计，不用扇形）。

        只影响"选哪个方向"，**不再拿它判"这条路不能走"** —— 能不能迈步由每步的准心读数决定。
        """
        if self.world is None or self.origin is None:
            return 0.0
        r = self.RADII[self.level] * 0.3
        ang = math.radians(s["方位"])
        px = self.origin[0] - math.sin(ang) * r
        pz = self.origin[1] + math.cos(ang) * r
        return min(30.0, 5.0 * self.world.water_near(px, pz, 8.0))

    def score(self, s):
        sc = 100.0 * (1.0 - self.progress(s))
        if s["选过"] == 0:
            sc += 15.0
        if s["水"]:
            sc -= 30.0
        if s["悬崖"]:
            sc -= 45.0
        sc -= 10.0 * s["选过"]
        sc -= self.danger_penalty(s)
        sc -= self.water_penalty(s)
        if self.last is not None and s["序号"] == self.last:
            sc -= 20.0           # 别原地打转
        return sc

    def pick(self):
        """挑一个方向。**永远不返回 None**：全跳过/全放弃都会先重置再挑（绝不原地空转）。"""
        live = [s for s in self.sectors if not s["放弃"]]
        if not live:
            for s in self.sectors:            # 全被放弃了 → 重置，重新再来
                s["放弃"] = False
            self.skips = {}
            live = list(self.sectors)
        fresh = [s for s in live if self.skips.get(s["序号"], 0) < self.SKIP_MAX]
        if not fresh:
            self.skips = {}                   # 全被临时跳过 → 清空跳过标记
            fresh = live
        return max(fresh, key=lambda s: (self.score(s), -s["序号"]))

    def note_soft(self, idx, why=""):
        """某个方向这次不行 → **只记次数、降权**，不永久放弃（[我] 2026-11-26）。

        连续 SKIP_MAX 次不行才「暂时跳过」；扩圈或全跳过时会自动清零。
        """
        n = self.skips.get(idx, 0) + 1
        self.skips[idx] = n
        return {"扇区": idx, "次数": n, "跳过": n >= self.SKIP_MAX, "原因": why}

    def note_choice(self, s):
        s["选过"] += 1
        self.last = s["序号"]

    def note_cells(self, idx, cells):
        """这个扇区又走了多少格；顺带检查要不要半径扩张。"""
        self.sectors[idx]["走过"] += float(cells)
        return self.expand_if_done()

    def note_forbidden(self, idx, why=""):
        self.sectors[idx]["放弃"] = True
        return {"扇区": idx, "放弃": True, "原因": why}

    # ---------- 半径扩张 ----------
    def should_expand(self):
        live = [s for s in self.sectors if not s["放弃"]]
        return bool(live) and all(self.progress(s) >= self.EXPAND_AT for s in live)

    def expand_if_done(self):
        if not self.should_expand():
            return False
        if self.level + 1 >= len(self.RADII):
            return False        # 已到 80 格上限
        self.level += 1
        self.skips = {}            # 扩圈后把"暂时跳过"清零（新一圈重新看）
        return True

    # ---------- 从地图标「水 / 悬崖」 ----------
    def mark_from_world(self, world, step=None):
        """在每个扇区中段取一个采样点，落在水面/悬崖面上就打标记（只认快照字段）。"""
        if world is None or self.origin is None:
            return 0
        n = 0
        r = self.RADII[self.level] * 0.5
        for s in self.sectors:
            ang = math.radians(s["方位"])
            px = self.origin[0] - math.sin(ang) * r
            pz = self.origin[1] + math.cos(ang) * r
            faces = world.faces_at(px, pz, step=step, include_expired=True)
            water = any(f["类别"] == "水" for f in faces)
            cliff = any(f["类别"] == "地形" and any(nm in f["候选"] for nm in self.CLIFF_NAMES)
                        for f in faces)
            if water and not s["水"]:
                s["水"], n = True, n + 1
            if cliff and not s["悬崖"]:
                s["悬崖"], n = True, n + 1
        return n

    def summary(self):
        live = [s for s in self.sectors if not s["放弃"]]
        done = sum(1 for s in live if self.progress(s) >= self.EXPAND_AT)
        return (f"探索：半径档 {self.RADII[self.level]:.0f} 格、扇区 {done}/{len(live)} 探过、"
                f"放弃 {len(self.sectors) - len(live)} 个")


# ============ T11 · W2 直奔（基础版；2026-11-25 树阶段重写第 3 批）============
class Approach:
    """W2 直奔（设计稿 §8.2，只做基础版）：朝目标走，每 3 步本地校正一次方位。

    目标点 = 树的扇形面中心（或参照航点），由调用方给。
    到达判据：走到目标 **3.5 格**以内。
    被挡（连续 N 步没动）：**左右各试一次**侧移绕行；两次都不行 → 回报「回 W1」（细节后补）。
    切换判据（§8.3）：模型说看到树、且**随后几拍的方位仍一致**才允许进 W2（见 can_start）。
    """

    CORRECT_EVERY = 3          # 每 3 步校正一次（设计稿写「每 3~5 步」）
    ARRIVE_TOL = 1.2           # 距离兜底：只有贴到 1.2 格内才算到（主判据是「准心指到树干」）
    TURN_TOL = 7.0
    TURN_STEP = 15.0
    BLOCK_EPS = 0.05
    BLOCK_STEPS = 4            # 连续 4 步没动 = 被挡
    SIDE_TRIES = (1, 2)        # 左右各试一次（1 = 左移、2 = 右移）
    SIDE_STEPS = 4             # 每次侧移走几步
    MAX_STEPS = 500
    PITCH_SWEEP = (0.0, 15.0, 30.0)   # 靠近时每 3 步换一个俯仰档扫视（让准心扫过树干）

    def __init__(self):
        self.run = None

    @staticmethod
    def can_start(bearings, tol=7.0):
        """切换判据：模型说树之后，连续几拍的方位差都在 tol 内才进 W2。"""
        if not bearings or len(bearings) < 2:
            return False
        base = float(bearings[0])
        return all(abs((float(b) - base + 540.0) % 360.0 - 180.0) <= tol for b in bearings[1:])

    def start(self, observation, x, z):
        pos = observation["position"]
        self.run = {"目标": (float(x), float(z)), "步数": 0, "校正": 0,
                    "上一位置": (float(pos[0]), float(pos[2])), "没动": 0,
                    "侧移序号": None, "侧移剩": 0, "试过": [], "结果": None}
        return True

    def busy(self):
        return self.run is not None

    def _dist(self, a, b):
        return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))

    def _finish(self, result, note=""):
        r = self.run
        self.run = None
        return {"组": "W2_Approach", "结果": result, "步数": r["步数"], "校正次数": r["校正"],
                "试过侧移": list(r["试过"]), "终点误差": round(r.get("终点误差", 0.0), 2),
                "说明": note}

    def step(self, observation):
        r = self.run
        if r is None:
            return list(NOOP), None
        r["步数"] += 1
        pos = observation["position"]
        here = (float(pos[0]), float(pos[2]))
        moved = self._dist(r["上一位置"], here)
        r["上一位置"] = here
        tx, tz = r["目标"]
        left = math.hypot(tx - here[0], tz - here[1])
        r["终点误差"] = left
        # [我] 2026-11-26：**结束条件改成「准心指到树干」**，不是"走到附近"。
        # 只要准心命中木头（wood/log/log2）就算到位，剩下的交给砍树逻辑。
        hit_now = observation.get("crosshair_hit") or {}
        if hit_now.get("block_name") in WOODS:
            return list(NOOP), self._finish("到达", "准心已指到树干")
        if left <= self.ARRIVE_TOL:
            return list(NOOP), self._finish("到达")
        if r["步数"] > self.MAX_STEPS:
            return list(NOOP), self._finish("超时")

        # ---- 侧移绕行中 ----
        if r["侧移剩"] > 0:
            r["侧移剩"] -= 1
            act = list(NOOP)
            act[1] = r["侧移序号"]
            return act, None

        # ---- 被挡判定（只在确实在迈腿时才累计）----
        if r.get("上一步走"):
            r["没动"] = r["没动"] + 1 if moved < self.BLOCK_EPS else 0
        else:
            r["没动"] = 0
        if r["没动"] >= self.BLOCK_STEPS:
            if len(r["试过"]) >= len(self.SIDE_TRIES):
                return list(NOOP), self._finish("回W1", "左右各试一次仍被挡")
            side = self.SIDE_TRIES[len(r["试过"])]
            r["试过"].append("左" if side == 1 else "右")
            r["侧移序号"], r["侧移剩"], r["没动"] = side, self.SIDE_STEPS, 0
            act = list(NOOP)
            act[1] = side
            return act, None

        want = math.degrees(math.atan2(-(tx - here[0]), tz - here[1])) % 360.0
        dyaw = (want - observation["orientation"]["yaw"] + 540.0) % 360.0 - 180.0
        act = list(NOOP)
        bins = max(-12, min(12, int(round(dyaw / self.TURN_STEP))))
        # 靠近时**每 3 步换一个俯仰档扫一下**（0° / 15° / 30°），让准心迟早扫到树干。
        # [我] 2026-11-26：目标点只是"方位"，不是"落脚点"；结束靠"准心指到木头"。
        sweep = self.PITCH_SWEEP[(r["步数"] // self.CORRECT_EVERY) % len(self.PITCH_SWEEP)]
        pb_sweep = EnvPerception.pitch_action(observation, sweep)
        if pb_sweep != 12:
            act[3] = pb_sweep
        if abs(dyaw) > 15.0:
            r["上一步走"] = False
            act[4] = 12 + max(-2, min(2, bins))     # 先转再走
            return act, None
        act[0] = 1
        r["上一步走"] = True
        r["校正"] += 1 if r["步数"] % self.CORRECT_EVERY == 0 else 0    # 每 3 步记一次校正
        if abs(dyaw) > self.TURN_TOL:
            act[4] = 12 + max(-1, min(1, bins))     # 小偏差边走边修
        return act, None


# ============ T12 · 树阶段总装（把零件串起来；开关 TREE_V2 默认关）============
class TreeAttendant:
    """树阶段总装：快照 → 地图 → 航点 → 扇区探索 → W2 直奔。

    只接管「空手 → 走到树 3.5 格内」这一段；**走到树旁就 finished=True**，
    把控制权交回旧的 S0/S1（砍树、捡拾沿用已验证的代码，不动它）。
    水/悬崖/防摔仍由本地守：水的判定在技能层前置里，悬崖在每步 FallGuard 里。
    """

    SEG_WALK = 12.0        # 每段走 12 格（≈55 步，落在动作组 60 步上限内），连走到本圈半径
    TURN_TOL = 7.0         # 视角到位判据（度）
    # 靠近后的「高精度寻找」参数（[我] 2026-11-26 定：走几步扫一次）
    SCAN_DIRS = (0, 1, 2, 3, 4, 5, 6, 7)      # 8 个方向（每次 45°）
    SCAN_PITCHES = (-15.0, 0.0, 15.0, 30.0, 45.0)   # 5 个俯仰档（脚前~头顶都扫）
    SCAN_TOL = 7.0                            # 对准判据
    SCAN_ROUNDS = 5                           # 最多扫几轮
    WALK_STEPS_PER_ROUND = 18                 # 轮与轮之间走多少步（≈4 格）
    W2_SNAP = 3.0                             # W2/高精度寻找期间：**每 3 格拍一次快照**
    W2_ASK_MAX_PER_TREE = 12                  # 每棵树最多问几次
    W2_ASK_BUDGET = 250                       # 整局 W2 调用硬上限（官方 300，留余量）
    CALL_BUDGET = 250                         # **整局总调用硬上限**（快照 + W2 询问，官方 300）
    # 动作组（[我] 2026-11-26）：模型选的是「一个完整动作」，本地执行到底再问下一次
    #   0 前进一格 / 1 左移一格 / 2 右移一格 / 3 前进+跳（上一格台阶）
    #   4 左转 30° / 5 右转 30° / 6 左转 90° / 7 右转 90°
    W2_GROUPS = {0: "前进一格", 1: "左移一格", 2: "右移一格", 3: "前进+跳",
                 4: "左转30°", 5: "右转30°", 6: "左转90°", 7: "右转90°",
                 8: "左转15°", 9: "右转15°",
                 10: "抬头15°", 11: "低头15°", 12: "回平视",
                 13: "破坏挡准心的树叶"}       # 仅在瞄准阶段、准心命中 leaves 时允许（v2 B5）
    W2_MOVE_GROUPS = (0, 1, 2, 3)             # 会移动的组：需要判「落到的那一格」安不安全
    W2_PITCH_GROUPS = (10, 11)                # 俯仰组：用完自动回平视
    NEAR_MID_MAX = 14.0                       # 距离档**中点** ≤ 这个值才算"模型说很近"
    # （实测档位会被收缩/融合成 (5.88,13.72) 这类值，用中点判才不会误判成"还不够近"）

    def __init__(self, ask, set_phase=None, chop=None):
        self.ask = ask                     # ask(prompt, image) -> 文本
        self.set_phase = set_phase         # 通知 Agent 的旧阶段机切阶段（交接砍树时用）
        self.chop = chop                   # **直接调用砍树模块**（不依赖阶段机分派）
        self.chop_owned = False            # 当前是否由砍树模块（S2/S3/CLEAR/PICK）掌控
        self.world = WorldMap()
        self.sch = SnapshotScheduler()
        self.wps = Waypoints(self.world)
        self.ex = Explorer(None, self.world)
        self.sk = Skills(self.world)
        self.act_sk = Skills(self.world)   # W2 专用执行器（执行模型选的动作组，与 W1 互不干扰）
        self.ask_total = 0                 # W2 一共问了几次模型（硬上限 W2_ASK_BUDGET）
        self.ap = Approach()
        self.finished = False              # True = 原木够了，整段树阶段结束
        self.handoff = False               # True = 现在交给旧逻辑砍这棵树
        self.logs_at_handoff = 0           # 交出去时的原木数（用来判「砍完了」）
        self.handoff_steps = 0
        self.target = None                 # 树的面
        self.yaw_track = []                # 最近几拍「树」的方位（给 can_start 用）
        self.confirm_stage = None          # 看到树后的「走 5 步再复核」流程
        self.force_snapshot = False        # 强制立刻拍一次（复核用，不受间隔限制）
        self.guard_prev_y = None
        self.blocked_pitch = 0             # 连续被判「前方是悬崖」的拍数（≤3）
        self.w1_sector = None              # 当前正在走的扇区（None = 还没选）
        self.w1_lock = None                # 锁定的扇区（选定后就一路走完这一圈，不再每拍重选）
        self.w1_accum = 0.0                # 这个扇区本圈已走了多少格
        self.w1_fails = 0                  # 这个扇区连续几次没走动
        self.prev_xz = None                # 上一步位置（算累计里程，给快照间隔用）
        self.cliff_scan = 0                # 悬崖处已转了几拍（8 拍 = 一圈）
        self.cliff_cooldown = 0            # 找路冷却：冷却期内不再拦前进，让 W1 真走
        self.water_fails = {}              # 每个扇区「这条路线穿水」的次数
        self.aim_tree = False              # 到附近后「高精度寻找树干」的阶段
        self.approach_trunk = False        # 锁到树干后「走到它旁边」的阶段
        self.trunk = None                  # 锁到的树干格坐标
        self.target_band = None            # 目标树面在最新快照里的距离档（判定"很近"用）
        self._near_push_unused = 0        # 旧"沿方位前推"约定已删除（v2 第 5 条 B3）
        self.w2 = None                     # W2（API 选动作）的滚动状态
        self.target_yaw = None             # 目标树的方位（W2 交给 API 用）
        self.aim_tries = 0
        self.scan_rounds = 0
        self.scan_i = 0
        self.scan_base = 0.0
        self.walk_left = 0
        self.last_look_down = -100     # 上次「低头复核」的步号（限频用）
        self.init_base = None          # 建初图的起始朝向
        self.init_i = 0                # 建初图已扫几拍
        self.init_readings = []        # 建初图的 16 条读数（要随快照发给 API）
        self.init_x = None             # 建初图时的位置（建树面用）
        self.init_z = None
        self.init_done = False         # 建初图是否已完成
        self._last_block_name = None   # 上一拍准心命中的方块名（突变触发器用）
        self._block_chg = 0            # 连续突变的次数
        self._stuck_steps = 0          # 连续没位移的步数（卡住触发器用）
        self._tree_claimed = False     # 上一份快照是否说"有树"（先验证伪用）
        self._last_biome = None        # 上一次快照报的当前群系（群系变化触发器用）
        self.step_no = 0                   # 记步号（写地图用）
        self.shots = 0
        self.log = []

    def _say(self, line):
        self.log.append(line)
        print(f"[TREE] {line}", flush=True)

    # ---------- 开销观察：这一步要不要问快照 ----------
    @staticmethod
    def _face_dist(px, pz, bx, bz):
        """人到「方块表面」的水平距离（[我] 2026-11-26 明确：不算到中心）。

        方块在 (bx,bz) 占 x∈[bx,bx+1]、z∈[bz,bz+1]，中心是 +0.5。
        所以先算到中心的差，再减去 0.5（走到方块外缘），小于 0 取 0。
        """
        dx = abs(float(px) - (float(bx) + 0.5)) - 0.5
        dz = abs(float(pz) - (float(bz) + 0.5)) - 0.5
        return math.hypot(max(0.0, dx), max(0.0, dz))

    def _seed_tree_from_init(self):
        """建初图里**已经看到树干** → 直接建「树面」并切 W2，不要再去 W1 扇区探索 40 格。
        （[我] 2026-11-26：开局明明一堆树，就该直接进 W2 靠近。）
        """
        for rd in self.init_readings:
            if rd.get("方块") in WOODS and rd.get("距离") is not None:
                d = float(rd["距离"])
                band = "近" if d <= 12 else ("中" if d <= 28 else "远")
                lo, hi = WorldMap.BAND_RANGE[band]
                face = self.world.add_face(
                    "障碍", "树", 8, float(rd["方向"]) % 360.0, 10.0, lo, hi,
                    self.step_no, (float(self.init_x or 0.0), float(self.init_z or 0.0)))
                self._tree_claimed = True
                self._say(f"建初图已看到树干（{rd['方向']:.0f}° {d:.1f}m）→ 建树面，直接进 W2 靠近")
                near = self._nearest_tree((float(self.init_x or 0.0), 0.0, float(self.init_z or 0.0)))
                if near is not None:
                    self._say("已锁定最近的树 → W2")
                else:
                    # 兜底：直接拿这个树面的方位当目标，**照样进 W2**（地图更新在 W2 里继续做）
                    self.target = (float(self.init_x or 0.0) + math.sin(math.radians(float(rd["方向"]))) * d,
                                   float(self.init_z or 0.0) + math.cos(math.radians(float(rd["方向"]))) * d)
                    self.target_yaw = float(rd["方向"]) % 360.0
                    self.target_band = (lo, hi)
                    self._say(f"建初图的树面直接当目标（{self.target_yaw:.0f}°）→ 进 W2（地图在 W2 里继续更新）")
                return face
        return None

    def _border_question(self):
        """设计稿 §5.2：**问当前群系**（格层字段之一）+ 交界槽位（交界以后再说）"""
        return ("\n\n【额外必答两项】\n"
                '1. 当前群系：填 `"群系": "森林|平原|雪原|山地|沙漠|沼泽|海洋…"`（只能填一个）；\n'
                '2. 群系交界：填 `"交界": {"是": false}` 或 '
                '`"交界": {"是": true, "群系": ["A","B"], "方位": 角度}`。\n')

    def _init_scan_step(self, observation):
        """**建初图**（设计稿 §3 第②步）：本地 8 向 × 2 俯仰扫一圈近场（约 16 步）。

        读数**全部记下来**，随后随快照一起发给 API（[我] 2026-11-26：读数必须传给 API）。
        返回 (动作, 是否扫完)。
        """
        if self.init_base is None:
            self.init_base = float(observation["orientation"]["yaw"])
            self.init_i = 0
            self.init_x = float(observation["position"][0])      # 建初图时的位置（建树面用）
            self.init_z = float(observation["position"][2])
        d = self.init_i % 8
        pitch = (0.0, 45.0)[self.init_i // 8]
        want = (self.init_base + d * 45.0) % 360.0
        dyaw = (want - observation["orientation"]["yaw"] + 540.0) % 360.0 - 180.0
        pb = EnvPerception.pitch_action(observation, pitch)
        act = list(NOOP)
        if abs(dyaw) > 8:
            act[4] = 12 + max(-3, min(3, int(round(dyaw / 15.0)) or (1 if dyaw > 0 else -1)))
            return act, False
        if pb != 12:
            act[3] = pb
            return act, False
        hit = observation.get("crosshair_hit") or {}
        self.init_readings.append({
            "方向": round(want, 0), "俯仰": pitch,
            "方块": hit.get("block_name") or "打空",
            "距离": None if hit.get("block_distance") is None else round(float(hit["block_distance"]), 2),
            "格": (hit.get("traced_block_x"), hit.get("traced_block_y"), hit.get("traced_block_z")),
        })
        self.init_i += 1
        return act, self.init_i >= 16

    def _init_digest(self):
        """建初图的 16 条读数 → **只给"坐标 + 方向"**（v2 第 4 条 A0）。

        方块语义交给"按方向要字段"那一步（感知调用）去回答，这里不预判。
        """
        if not self.init_readings:
            return ""
        rows = []
        for r in self.init_readings:
            g = r.get("格") or (None, None, None)
            if g[0] is None:
                rows.append(f"{r['方向']:.0f}°/俯{r['俯仰']:.0f}°: 无命中")
            else:
                rows.append(f"{r['方向']:.0f}°/俯{r['俯仰']:.0f}°: 格({int(g[0])},{int(g[1])},{int(g[2])})")
        return ("\n\n【开局建初图：本地 8 向 × 2 俯仰扫到的坐标与方向（绝对方位）】\n"
                + "；".join(rows) + "\n")

    def _map_digest(self):
        """把本地已积累的地图信息压成一段，**每次快照都随 prompt 一起发给 API**
        （[我] 2026-11-26：快照不只是"再看一眼画面"，还要带上本地已知的图）。

        方位全部用**绝对方位**（客观世界朝向）；需要相对时才由调用方减去当前朝向。
        """
        cells = self.world.cells
        water = sum(1 for c in cells.values() if c.get("水置信"))
        danger = sum(1 for c in cells.values() if int(c.get("危险置信") or 0) >= 2)
        walls = sum(1 for c in cells.values() if c.get("mark") == "二格墙")
        trees = []
        for f in self.world.faces:
            if f["类别"] == "障碍" and "树" in f["候选"]:
                trees.append(f"{f['中心方位']:.0f}°(带 {f['半径带'][0]:.0f}~{f['半径带'][1]:.0f}"
                             f"，第{f.get('同向次数', 1)}次)")
        trees = trees[:6]
        return (
            "\n\n【本地已积累的地图（绝对方位；0°=+z 正南，90°=+x 正东）】\n"
            f"已探格子 {len(cells)} 个：水 {water}、危险/悬崖 {danger}、两格墙 {walls}\n"
            f"已确认的树面（绝对方位/半径带/确认次数）：{'；'.join(trees) if trees else '暂无'}\n"
        )

    def _snapshot(self, observation):
        # 【总调用预算】快照 + W2 询问合计到 CALL_BUDGET 就不再拍快照（沿用旧图）
        # （[我] 2026-11-26：上一局 356 次超限，就是因为只限了 W2、没限快照）
        if self.shots + self.ask_total >= self.CALL_BUDGET:
            if not getattr(self, "_budget_warned", False):
                self._budget_warned = True
                self._say(f"调用已达预算 {self.CALL_BUDGET}（快照 {self.shots} + 询问 "
                          f"{self.ask_total}）→ 停止快照，只用本地图")
            # 【必须推进调度器】否则 anchor 一直是 None → 每拍都判"开局"要拍快照，
            # 白白占住预算、日志刷屏（[我] 2026-11-26：out68 里 75 次快照全是"开局"）
            pp = observation["position"]
            self.sch.anchor = (float(pp[0]), float(pp[2]))
            self.sch.odometer = 0.0
            self.sch.pending = None
            return
        pos = observation["position"]
        image = observation.get("image_jpeg_base64") or ""
        # [我] 2026-11-26：**每次快照都把本地地图一起给 API**
        text = self.ask(SNAPSHOT_PROMPT + self._init_digest() + self._map_digest()
                        + self._border_question(), image)
        self.shots += 1
        parsed = parse_snapshot(text)
        # 【当前群系】写进格层（格子的属性之一）；群系变了 → 触发一次快照（设计稿 §5.1 第⑤条）
        mb = re.search(r'"群系"\s*:\s*"([^"]{1,20})"', str(text))
        if mb:
            biome_now = mb.group(1).strip()
            self.world.note_cell(int(math.floor(float(pos[0]))),
                                 int(math.floor(float(pos[2]))),
                                 observation.get("step") or self.step_no,
                                 biome=biome_now)
            if self._last_biome and biome_now != self._last_biome:
                self.sch.pending = f"进新群系（{self._last_biome} → {biome_now}）"
            self._last_biome = biome_now
        # 【群系交界】设计稿 §5.2 的第 1 个独立槽位：模型回「交界=是」→ 在面层打「交界带」标记
        if "交界" in str(text) and "是" in str(text):
            yaw_now = float(observation["orientation"]["yaw"])
            self.world.add_face("地形", "交界带", 6, yaw_now, 35.0, 5.0, 60.0,
                                observation.get("step") or self.step_no,
                                (float(pos[0]), float(pos[2])), border=True)
            self._say("快照说这里有群系交界 → 面层已打「交界带」标记")
        if parsed is None:
            self.sch.note_shot(pos, observation.get("step"), empty=True)   # 解析失败：沿用旧图
            self._say(f"快照解析失败，沿用旧地图（{self.world.summary()}）")
            return
        faces = snapshot_faces(parsed, observation["orientation"]["yaw"],
                               observation.get("step") or 0, (pos[0], pos[2]))
        for f in faces:
            self.world.add_face(f["类别"], f["名字"], f["权重"], f["中心方位"], f["张角"],
                                f["半径带"][0], f["半径带"][1], f["步号"], f["原点"],
                                border=f.get("交界", False), width=f.get("宽度"))
        empty = not parsed["看到"]
        self.sch.note_shot(pos, observation.get("step"), empty=empty,
                           changed=bool(parsed.get("交界")))
        self._say(self.sch.history[-1][1] if self.sch.history else "快照完成")
        item = self.wps.add_from_relation(parsed, observation.get("step") or 0, (pos[0], pos[1]))
        if item is not None:
            self._say(f"关系航点：{item['参照']}（目标点 {item['目标点'][0]:.0f},"
                      f"{item['目标点'][1]:.0f}）")
        self.ex.mark_from_world(self.world, step=observation.get("step"))
        self._look_for_tree(parsed, observation)

    def _nearest_tree(self, pos):
        """在已确认的树面里挑**离我最近的那一棵**（[我] 2026-11-26 明确）。

        每张树面用「原点 + 中心方位 × 半径带中点」估一个落点，取距离最小的。
        """
        best = None
        for f in self.world.faces:
            if f["类别"] != "障碍" or "树" not in f["候选"]:
                continue
            if f.get("同向次数", 0) < 2:
                continue
            ang = math.radians(f["中心方位"])
            mid = (f["半径带"][0] + f["半径带"][1]) / 2.0
            px = f["原点"][0] - math.sin(ang) * mid
            pz = f["原点"][1] + math.cos(ang) * mid
            d = math.hypot(px - float(pos[0]), pz - float(pos[2]))
            # 【精度红线】[我] 2026-11-26：8 格内才算事实，**禁止用 8 格外的数据判"能不能去"**。
            # 所以只在目标 ≤8 格时才用地图风险做过滤；远处一律不否（避免"避开真树"）。
            if d <= 8.0:
                mx = (float(pos[0]) + px) / 2.0
                mz = (float(pos[2]) + pz) / 2.0
                risk = self.world.water_near(mx, mz, 3.0) + 2 * self.world.danger_near(mx, mz, 3.0)
                if risk >= 6:
                    continue
            if best is None or d < best[0]:
                best = (d, px, pz, f)
        return best

    def _look_for_tree(self, parsed, observation):
        """看到树 → 写进面层（0.6 新 / 0.4 旧 融合抖动）；同一棵树被**两次**确认后才去直奔。

        [我] 2026-11-25 实战教训：模型给的方位每拍差 14~17.5°（水平档位本身就是 17.5° 一档），
        拿原始读数比「≤7°」永远不成立 → 会一直"再走 5 步看一次"。所以判据改用**面层同向次数**。
        """
        for item in parsed.get("看到", []):
            if item["名字"] != "树":
                continue
            pos = observation["position"]
            yaw = (observation["orientation"]["yaw"] % 360.0
                   + item["水平"] * SNAPSHOT_FOV_HALF) % 360.0
            band = item["远近"]
            r_lo, r_hi = WorldMap.BAND[band]
            self.yaw_track = (self.yaw_track + [yaw])[-5:]
            face = self.world.add_face("障碍", "树", item["权重"] or 6, yaw,
                                       WorldMap.SPAN[item["规模"]], r_lo, r_hi,
                                       self.step_no, (pos[0], pos[2]))
            self._tree_claimed = True      # 给「先验被证伪」触发器用
            self._say(f"看到树：方位 {yaw:.0f}°、{band}（约 {(r_lo + r_hi) / 2:.0f} 格）"
                      f"｜树面第 {face['同向次数']} 次、置信 {face['置信']}")
            if face["同向次数"] >= 2:
                near = self._nearest_tree(pos)
                if near is None:
                    near = (0.0, face["原点"][0], face["原点"][1], face)
                d_near, nx, nz, nf = near
                self.target = (nx, nz)
                self.target_yaw = nf["中心方位"]
                self.target_band = tuple(nf["半径带"])
                self.w2 = None                     # 换树 → 节流计数清零，重新开始问
                self.veto_count = 0
                self.confirm_stage = None
                self._say(f"树面确认 {face['同向次数']} 次 → 取**最近的一棵**："
                          f"约 {d_near:.0f} 格，距离档 {nf['半径带']}，"
                          f"目标点 ({nx:.0f},{nz:.0f})")
            elif self.confirm_stage is None:
                self.confirm_stage = "TURN"      # 第一次看到：先转过去、走 5 格、再看一眼
            return

    def _cliff_step(self, observation, pos):
        """本地悬崖：只把「准心命中的那一格」记成危险格（带置信），然后转 45° 找能走的方向。

        [我] 2026-11-25 定：
          · 本地读数只证明**那一格**不能踩 → 只标格，不画区域（区域级判断交给 API 快照的面层）
          · 转一圈（8 × 45°）都找不到能走的方向 → 该方向降权、冷却 20 拍，**交给 W1 真去走**
        """
        g = FallGuard.check(observation, self.guard_prev_y)
        cell = g.get("格")
        if cell and cell[0] is not None:
            self.world.note_cell(int(cell[0]), int(cell[2]), self.step_no,
                                 danger=1, mark="危险")
            self.world.note_cell(int(cell[0]), int(cell[2]), self.step_no)
            if self.cliff_scan == 0:
                self._say(f"悬崖：把格子 {cell} 记成危险（置信+1，只标格不画区域）")
        self.cliff_scan += 1
        if self.cliff_scan >= 8:
            self.cliff_scan = 0
            self.cliff_cooldown = 20
            self._say("转一圈都是崖 → 这方向降权、冷却 20 拍，交给 W1 自己走")
            self.target = None
            if self.w1_sector is not None:
                self.ex.note_soft(self.w1_sector, "一圈都是悬崖")
                self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
            return list(NOOP)
        act = list(NOOP)
        act[4] = 12 + 3                    # 右转 45°，下一拍再测
        return act

    # ---------- 主循环 ----------
    @staticmethod
    def _log_count(observation):
        n = 0
        for row in (observation.get("inventory") or []):
            if row.get("item_id") in ("log", "log2"):
                n += int(row.get("quantity", 0) or 0)
        return n

    def _resume(self, observation):
        """砍完一棵 → 回到新链路继续找下一棵（以当前位置为新探索圆心）。

        [我] 2026-11-25：**不追掉落物** —— 掉落点可能在水里或崖下，硬追会溺水/掉崖；
        这片森林树很密，多砍一棵更划算（路过往返时仍会自动拾取）。
        """
        pos = observation["position"]
        logs = self._log_count(observation)
        # [我] 2026-11-26：这棵树还有没有木头，交给旧逻辑的 S3 自己循环判断
        # （它会"砍完一块 → 检查下方 → 再找上方"），这里不抢控制权。
        self.handoff = False
        self.chop_owned = False        # 砍树模块交还控制权（回平视等又归新链路管）
        self.finished = False
        self.target = None
        self.confirm_stage = None
        self.aim_tree = False
        self.approach_trunk = False
        self.trunk = None
        self.target_band = None
        self.near_push = 0      # 已废弃（v2 删除"沿方位前推"），保留变量避免旧引用
        self.target_yaw = None
        self.w2 = None
        self.sch.set_phase_interval(self.W2_SNAP)   # 就地扫视找木头 → 每 3 格一拍快照
        self.ap = Approach()
        self.w1_sector, self.w1_accum, self.w1_lock, self.w1_fails = None, 0.0, None, 0
        self.ex = Explorer((pos[0], pos[2]), self.world)
        self.sch.reset(None)               # anchor=None → 下一步立刻拍一次
        # [我] 2026-11-26：**不再就地扫视**（截图已经交给模型，让它在画面里找树）；
        # 砍完一格直接交回 W2，靠"准心命中 log 立刻接管"这一条兜底。
        self.aim_tree = False
        self.aim_tries = 0
        self.scan_i = 0
        self.scan_rounds = 0
        self.walk_left = 0
        self.scan_base = observation["orientation"]["yaw"]
        # 日志要按**真实原因**写，不许一律写"砍完一棵"（[我] 2026-11-26：上局 20 次全是超时）
        if logs > getattr(self, "logs_at_handoff", 0):
            self._say(f"砍到了（原木 {logs}/{NEED_LOGS}）→ 交回 W2 继续找")
        else:
            self._say(f"交接{self.handoff_steps}拍没砍到任何木头（原木仍 {logs}/{NEED_LOGS}）"
                      f"→ 收回控制权，回 W2 换目标")

    def _w2_map_text(self, observation, r=5):
        """把 W1 攒的**附近格子地图**按「上=前」摆好，整块交给模型自己看（[我] 2026-11-26 要求）。

        11×11 格，行列相对**当前朝向**：最上面那行是正前方，中间是 "@"（你）。
        字符：`.` 没探过 / `o` 走过且安全 / `w` 水 / `#` 危险格（坠落风险≥2） / `@` 你
        """
        pos = observation["position"]
        yaw = math.radians(float(observation["orientation"]["yaw"]))
        px, pz = float(pos[0]), float(pos[2])
        fx, fz = -math.sin(yaw), math.cos(yaw)      # 前
        rx, rz = -math.cos(yaw), -math.sin(yaw)     # 右（yaw 增大 = 右转）
        rows = []
        for fwd in range(r, -r - 1, -1):
            line = []
            for side in range(-r, r + 1):
                qx = px + fx * fwd + rx * side
                qz = pz + fz * fwd + rz * side
                cx, cz = int(math.floor(qx)), int(math.floor(qz))
                ch = "."
                cell = self.world.cells.get((cx, cz)) or {}
                if cell.get("水置信"):
                    ch = "w"
                elif cell.get("mark") == "二格墙":
                    ch = "X"
                elif int(cell.get("危险置信") or 0) >= 2:
                    ch = "#"
                elif cell.get("走过"):
                    ch = "o"
                if fwd == 0 and side == 0:
                    ch = "@"
                line.append(ch)
            rows.append("".join(line))
        return "\n".join(rows)

    def _w2_scan_dirs(self, observation):
        """按 8 个方向查地图风险（水 / 危险格），给模型「哪边能走」（[我] 2026-11-26 要求）。

        只在问模型的那一拍算，不额外花步数；每个方向探 2/4/6 格。
        """
        pos = observation["position"]
        yaw = float(observation["orientation"]["yaw"])
        px, pz = float(pos[0]), float(pos[2])
        safe, risky = [], []
        for k in range(8):
            deg = (k * 45) % 360
            ang = math.radians(yaw + k * 45.0)
            bad = None
            for d in (2.0, 4.0, 6.0):
                qx = px - math.sin(ang) * d
                qz = pz + math.cos(ang) * d
                if self.world.water_near(qx, qz, 1.5):
                    bad = f"水({d:.0f}格)"
                    break
                if self.world.danger_near(qx, qz, 1.5) >= 2:
                    bad = f"险({d:.0f}格)"
                    break
            if bad:
                risky.append(f"{deg}°{bad}")
            else:
                safe.append(f"{deg}°")
        return safe, risky

    def _w2_risk_line(self, observation):
        """把 W1 攒下来的风险信息**按方向**报给 W2 的模型（不是只报数量）。"""
        safe, risky = self._w2_scan_dirs(observation)
        if not risky:
            return "8 个方向都还没发现水/悬崖（地图信息少，按画面走）"
        return (f"相对当前朝向，**能走** {', '.join(safe) if safe else '无'}；"
                f"**有风险** {', '.join(risky)}")

    def _w2_veto(self, act, observation):
        """本地兜底：模型仍选了「有风险方向」的动作 → 改成朝**最近的干净方向**走。

        不再机械转 90°；而且把「哪边说能走」一并记住，下一拍喂回模型（让它自己换路线）。
        """
        if act is None:
            return act, False
        idx = next((k for k, v in self.W2_ACTIONS.items() if v == act), None)
        if idx not in (0, 1, 2, 4):          # 前进 / 左移 / 右移 / 前进+跳 才审
            return act, False
        safe, risky = self._w2_scan_dirs(observation)
        hit = observation.get("crosshair_hit") or {}
        pos = observation["position"]
        water_ahead = hit.get("block_name") in Skills.WATER_NAMES
        danger_ahead = self.world.danger_near(float(pos[0]), float(pos[2]), 2.5) >= 2
        # 前方这一格本身是水/危险 才否决；地图上"别处有风险"不影响这一步
        if not (water_ahead or danger_ahead):
            return act, False
        yaw = float(observation["orientation"]["yaw"])
        best = None
        for s in safe:
            deg = float(str(s).split("°")[0])
            delta = (deg - yaw + 540.0) % 360.0 - 180.0
            if best is None or abs(delta) < abs(best):
                best = delta
        if best is None:
            best = 90.0
        self.w2 = self.w2 or {}
        self.w2["veto_note"] = (
            f"上一步你想往前方走，但前方是{'水' if water_ahead else '悬崖/危险格'}，已被否决；"
            f"地图显示能走的方向有 {', '.join(safe) if safe else '（暂无）'}，请换个方向")
        self.veto_count = getattr(self, "veto_count", 0) + 1
        if self.veto_count <= 5 or self.veto_count % 50 == 0:
            self._say(f"W2 否决「前进」：前方是{'水' if water_ahead else '悬崖/危险格'}"
                      f" → 改朝最近的干净方向（{best:+.0f}°），第 {self.veto_count} 次")
        turn = list(NOOP)
        bins = max(-3, min(3, int(round(best / 15.0))) or (1 if best > 0 else -1))
        turn[4] = 12 + bins
        return turn, True

    def _w2_veto(self, act, observation):
        """本地可否决 API 的动作（W1 的风险信息用在 W2 上）。

        规则：模型想「前进/前跳/侧移」但前方就是水或高置信危险格 → 否决这次动作，
                改成转向（挑远离风险的一侧），并把否决理由留到下一次 prompt。
        返回 (最终动作, 是否被否决)。
        """
        if act is None:
            return act, False
        idx = next((k for k, v in self.W2_ACTIONS.items() if v == act), None)
        if idx not in (0, 1, 2, 4):          # 前进 / 左移 / 右移 / 前进+跳 才审
            return act, False
        hit = observation.get("crosshair_hit") or {}
        pos = observation["position"]
        water_ahead = hit.get("block_name") in Skills.WATER_NAMES
        danger_ahead = self.world.danger_near(float(pos[0]), float(pos[2]), 3.0) >= 2
        if not (water_ahead or danger_ahead):
            return act, False
        why = "水" if water_ahead else "悬崖/危险格"
        self.w2 = self.w2 or {}
        self.w2["veto_note"] = f"上一步你想往前走，但本地地图显示前面是{why}，已被否决"
        self.veto_count = getattr(self, "veto_count", 0) + 1
        if self.veto_count <= 5 or self.veto_count % 50 == 0:
            self._say(f"W2 否决「前进」：前方是{why}（第 {self.veto_count} 次）")
        turn = list(NOOP)
        turn[4] = 12 + 3 if water_ahead else 12 - 3    # 水往右绕、危险往左绕
        return turn, True

    def _w2_api(self, observation):
        """W2「靠近树」交回 API（[我] 2026-11-26 明确：靠近树本来就该由模型选动作）。

        本地只上报事实：方位差、距离档、准心方块与距离、上一步位移 + 11×11 本地地图；
        模型选的是**一个完整动作组**（前进一格 / 左移一格 / 右移一格 / 前进+跳 / 转 30°/转 90°），
        本地把这个动作组执行到底（可能 8~20 步）再问下一次 —— 不是每 2 步问一次。
        """
        r = self.w2 or {"n": 0, "exec": None, "moved": 0.0, "last_pos": None,
                        "asks": 0, "veto_note": None, "need_level": False}
        self.w2 = r
        pos = observation["position"]
        if r["last_pos"] is not None:
            r["moved"] = abs(pos[0] - r["last_pos"][0]) + abs(pos[2] - r["last_pos"][1])
        r["last_pos"] = (pos[0], pos[2])
        # ① 正在执行上一回选的动作组 → 继续把它走完（走完才问下一次）
        ex = self.act_sk
        ex.w2 = r          # 让技能层（水检查）能把"前方是水"这条事实写回 W2 状态
        # 「贴脸的两格高墙」是**本地判定的不可走格**：标进地图（X），并在 prompt 里告知模型
        if self.sk._two_block_wall(observation):
            hit0 = observation.get("crosshair_hit") or {}
            fx, fz = hit0.get("traced_block_x"), hit0.get("traced_block_z")
            if fx is not None:
                self.world.note_cell(int(fx), int(fz), observation.get("step") or 0,
                                     danger=3, mark="二格墙")
                r["wall_note"] = f"前方 ({int(fx)},{int(fz)}) 是两格高、跳不过去（已在地图上标 X）"
        if ex.busy():
            act, rep = ex.step(observation)
            if rep is None:
                return act
            r["last_rep"] = f"{r.get('group', '?')}→{rep['结果']}"
            # 记录"上两次决策 + 实际结果"，下一次询问时一并给模型（v2 第 5 条 B1）
            hist = r.get("hist") or []
            hist.append(f"{r.get('group', '?')} → {rep['结果']}"
                        f"（走 {rep.get('实际走格', 0):.1f} 格）")
            r["hist"] = hist[-2:]
            r["group"] = None
            if rep["结果"] in ("中止", "超时"):
                r["stuck_groups"] = r.get("stuck_groups", 0) + 1
        r["n"] += 1
        if r.get("need_level") and not ex.busy():
            r["need_level"] = False           # 抬头/低头用完了 → 自动回平视
            r["group"] = "回平视(自动)"
            return self._w2_pitch_act(observation, 0.0)
        if r.get("asks", 0) >= self.W2_ASK_MAX_PER_TREE \
                or (self.shots + self.ask_total) >= self.CALL_BUDGET:
            # 预算用尽 → 本地兜底：直奔目标方位
            return self._w2_fallback(observation)
        # 【A 方案：不停顿】上一组刚走完 → 先**接着续做同一组**（继续走一格），
        # 把"问模型"挪到组起步之后再问，机器人不会站着等
        # （[我] 2026-11-26 选 A：问模型期间按上一组继续走）
        if r.get("group") is None and r.get("last_idx") is not None \
                and not ex.busy() and not getattr(self, "_w2_ask_pending", False) \
                and r.get("last_rep", "").endswith("成功"):
            if self._w2_start_group(int(r["last_idx"]), observation, r):
                self._w2_ask_pending = True
                act, rep = self.act_sk.step(observation)
                return act
        self._w2_ask_pending = False
        r["asks"] = r.get("asks", 0) + 1
        self.ask_total = getattr(self, "ask_total", 0) + 1
        yaw = observation["orientation"]["yaw"]
        # [我] 2026-11-26：还没锁定树时也要交给 API（找树归 API），此时没有目标方位
        if self.target_yaw is None:
            delta = 0.0
        else:
            delta = (self.target_yaw - yaw + 540.0) % 360.0 - 180.0
        band = self.target_band or (0.0, 99.0)
        hit = observation.get("crosshair_hit") or {}
        self._w2_hit = hit
        name = hit.get("block_name") or "打空"
        dist = hit.get("block_distance")
        fine_now = ((hit.get("block_name") in WOODS)
                    or (((self.target_band or (99.0, 99.0))[0]
                         + (self.target_band or (99.0, 99.0))[1]) / 2.0 <= self.NEAR_MID_MAX)
                    or (self.trunk is not None))
        prompt = (
            "你在 Minecraft 里（下面是**你当前的第一人称画面截图**）。只输出一个 JSON，不要解释。\n"
            "**你的任务：看画面，自己找出最近的一棵树的树干，朝它走过去**，"
            "直到树干在画面里占得足够大、准心能对上它。不要挖方块。\n"
            "**先判断树干在画面哪一侧**（left 左 / center 中 / right 右），再决定动作："
            "**树在画面边缘（左/右）→ 先转 15~30 度让树移到画面中间，再前进**（不要看着边缘就往前冲）；"
            "树在正前方 → 前进。动作组可以连续组合使用（例如先转 30° 再前进一格）。\n"
            # 【事实：你在哪、朝哪】模型能看坐标才能自己判断怎么绕（[我] 2026-11-26 指出）
            f"你当前位置 x={float(pos[0]):.1f} y={float(pos[1]):.1f} z={float(pos[2]):.1f}，"
            f"朝向 {float(observation['orientation'].get('yaw', 0.0)):.0f}°，"
            f"俯仰 {float(observation['orientation'].get('pitch', 0.0)):.0f}°；\n"
            f"准心命中 {name}" + (f" @ {float(dist):.2f} 米" if dist is not None else "") + "；\n"
            + ("**注意：正前方这一格是水**（本地低头确认过，已记在地图上）—— 请你自己决定怎么绕开。\n"
               if r.get("wet_note") else "")
            + f"上一步位移 {r['moved']:.2f} 格。\n"
            + (f"**上一回合你选了「{r.get('last_group') or '（无）'}」，实际结果："
               f"{r.get('last_rep') or '（无）'}**\n" if r.get("last_group") else "")
            + (f"注意：{r.get('edit_note')}\n" if r.get("edit_note") else "")
            + (f"{self._w2_fine_note()}\n")
            + ("**你在哪一档**：\n"
               "  · 远/中档 → 用「调整视角 + 移动动作」靠近树（多前进/侧移，必要时转向），反复看截图。\n"
               "  · 近档   → **站定**，只用转向/抬头低头把准心瞄准树干 log；"
               "瞄准过程中若准心被树叶挡住，才允许用 13 号破坏该树叶。\n"
               "  · 抬头/低头（10/11）只有在画面地形是**上坡/下坡**时才用；其它情况保持平视。\n")
            + (("**你上两次的决策与结果**：\n" + "".join(
                f"  · {h}\n" for h in (r.get("hist") or []))) if r.get("hist") else "")
            + ("**注意：每个动作组会在接下来 8~20 步内持续执行**（前进一格 ≈ 8 步、跳一次 ≈ 8 步、"
               "转 30° ≈ 2 步）。所以请给**方向性**指令，不要用微调代替前进。\n")
            + ("**注意：你思考/回复的这一秒里，机器人会按上一组动作继续走 1 格**（不会站着等）。"
               "所以请把指令当「下一步还要走」来给，不要指望它停在原地。\n")
            + ("本地地图（W1 探索攒的，**最上面一行是正前方**，@ 是你在的位置；"
               "`.` 没探过 / `o` 走过且安全 / `w` 水 / `#` 坠落风险 / "
               "`X` 两格高跳不过去（本地判定，别往那儿走））：\n")
            + f"{self._w2_map_text(observation)}\n"
            + (f"注意：{r.get('veto_note')}。\n" if r.get("veto_note") else "")
            + (f"注意：{r.get('wall_note')}。\n" if r.get("wall_note") else "")
            + "可选动作组 id（只有移动和看，没有挖）。**每个 id 的实际效果**：\n"
            "0 前进一格：沿你现在的朝向**走 1 格**（位置会变，视角不变，约 8 步）\n"
            "1 左移一格 / 2 右移一格：**平移 1 格**，朝向不变（位置变、视角不变）\n"
            "3 前进+跳一格：跳过**一格高**的台阶（两格高的墙跳不过去，别浪费）\n"
            "4 左转30 / 5 右转30 / 6 左转90 / 7 右转90：**原地转身**（位置完全不变！只改朝向）\n"
            "8 左转15 / 9 右转15：原地微调朝向 15 度（位置不变）\n"
            "10 抬头15 / 11 低头15：**只改视角上下**（位置和朝向都不变）\n"
            "12 回平视：把视角恢复到水平\n"
            "**注意：4~12 都不会让你移动**。想靠近树必须用 0/1/2/3。\n"
            "地图怎么读：11 行 11 列，**每格就是 1 格的方块**；`@` 是你自己（第 6 行第 6 列）；"
            "最上面一行 = 你正前方 5 格处，最下面一行 = 身后 5 格，最左一列 = 左手边 5 格，"
            "最右一列 = 右手边 5 格。`.` 是没探过的地方。\n"
            '只输出 JSON，例如 {"id": 0}')
        text = ""
        try:
            # 【重要】必须把当前帧截图交给模型，否则它看不到树、只能猜（[我] 2026-11-26 指出漏了）
            text = self.ask(prompt, observation.get("image_jpeg_base64") or "") or ""
        except Exception as exc:
            self._say(f"W2 问模型失败 {type(exc).__name__}: {exc} → 先前进")
        m = re.search(r'"id"\s*:\s*(\d+)', str(text))
        idx = int(m.group(1)) if m else 0
        if idx not in self.W2_GROUPS:
            idx = 0
        # [我] 2026-11-26：**不再把微调改成前进** —— 只在 prompt 里告诉模型"到近再微调"。
        band0 = self.target_band or (99.0, 99.0)
        hit_now = (observation.get("crosshair_hit") or {}).get("block_name")
        fine = (hit_now in WOODS) or ((band0[0] + band0[1]) / 2.0 <= self.NEAR_MID_MAX) \
            or (self.trunk is not None)
        # [我] 2026-11-26 指出：不要硬把转向改前进（那会造成"转→改前进→被挡→再转"的旋转）。
        # 只把"转不移动"这条事实告诉模型，动作由它自己组合。
        self._say(f"[W2P] 方位差{delta:+.0f}° 档{band0[0]:.0f}-{band0[1]:.0f} "
                  f"{'可微调' if fine else '还没到近'} 准心={name} "
                  f"上一组={r.get('last_group') or '-'}/{r.get('last_rep') or '-'} "
                  f"→ 模型选 {idx}({self.W2_GROUPS.get(idx, '?')})")
        r["last_idx"] = idx
        r.pop("veto_note", None)
        # ② 模型选了一个动作组 → 本地把它执行到底
        (safe, risky) = self._w2_scan_dirs(observation)
        yaw = float(observation["orientation"]["yaw"])
        px, pz = float(pos[0]), float(pos[2])
        # 俯仰类：直接一步到位；抬头/低头之后**自动回平视**（[我] 2026-11-26 要求）
        if idx in (10, 11, 12):
            if idx == 10:
                deg = max(-60.0, float(observation["orientation"]["pitch"]) - 15.0)
            elif idx == 11:
                deg = min(60.0, float(observation["orientation"]["pitch"]) + 15.0)
            else:
                deg = 0.0
            r["need_level"] = idx in self.W2_PITCH_GROUPS
            r["group"] = self.W2_GROUPS[idx]
            return self._w2_pitch_act(observation, deg)
        if idx in self.W2_MOVE_GROUPS:
            # 判「这一步会落到哪一格」安不安全（不是看脚下那一格）
            fx, fz = -math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
            rx, rz = -math.cos(math.radians(yaw)), -math.sin(math.radians(yaw))
            if idx == 1:
                tx, tz = px - rx, pz - rz
            elif idx == 2:
                tx, tz = px + rx, pz + rz
            else:
                tx, tz = px + fx, pz + fz
            cell = self.world.cells.get((int(math.floor(tx)), int(math.floor(tz)))) or {}
            # 水只认「格级」证据（走过/准心确认过的那一格）。
            # 扇形（wet_face）只用于方向降权，**不参与封路**（[我] 的规矩；用了会每步判水）
            land_wet = bool(cell.get("水置信")) or \
                self.world.water_near(tx, tz, 1.2) > 0
            land_danger = int(cell.get("危险置信") or 0) >= 2 or \
                self.world.danger_near(tx, tz, 1.2) >= 2
            if land_wet or land_danger:
                self.veto_count = getattr(self, "veto_count", 0) + 1
                best, best_abs = 90.0, 999.0
                for s in safe:
                    deg = float(str(s).split("°")[0])
                    d2 = (deg - yaw + 540.0) % 360.0 - 180.0
                    if abs(d2) < best_abs:
                        best, best_abs = d2, abs(d2)
                why = "水" if land_wet else "悬崖/坠落风险"
                r["veto_note"] = (f"上一回想「{self.W2_GROUPS[idx]}」，但落点 ({tx:.0f},{tz:.0f}) "
                                  f"是{why}，已被否决；地图上能走的方向有 "
                                  f"{', '.join(safe) if safe else '（暂无）'}")
                self._say(f"W2 否决「{self.W2_GROUPS[idx]}」：落点是{why} → 改朝最近的干净方向"
                          f"（{best:+.0f}°），第 {self.veto_count} 次")
                if self.veto_count >= 3:
                    self._say(f"同一棵树连续被否决 {self.veto_count} 次 → 放弃它，回 W1")
                    self.veto_count = 0
                    self.target = self.target_yaw = self.target_band = None
                    self.aim_tree = self.approach_trunk = False
                    self.trunk = None
                    self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
                    self.sch.set_phase_interval(None)
                    return list(NOOP)
                idx = 9 if best > 0 else 8          # 右转 15° / 左转 15°（细调绕行）
        started = self._w2_start_group(idx, observation, r)
        if not started:
            # 执行器可能卡在"忙"状态 → 强制清空，并本地前进一拍，绝不返回 NOOP 空转
            self.act_sk.run = None
            r["noop_streak"] = r.get("noop_streak", 0) + 1
            if r["noop_streak"] <= 3 or r["noop_streak"] % 100 == 0:
                hh = observation.get("crosshair_hit") or {}
                self._say(f"W2 动作组启动失败（第 {r['noop_streak']} 次，"
                          f"动作={self.W2_GROUPS.get(idx, '?')}，"
                          f"准心={hh.get('block_name') or '打空'}，"
                          f"脚下是水?={not self._water_ok(float(pos[0]), float(pos[2]))}）"
                          f"→ 清空执行器，本地先前进")
            if r["noop_streak"] > 40:
                self._say("W2 连续启动失败 40 次 → 放弃这棵树，回 W1")
                r["noop_streak"] = 0
                self.target = self.target_yaw = self.target_band = None
                self.aim_tree = self.approach_trunk = False
                self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
                self.sch.set_phase_interval(None)
            act = list(NOOP)
            act[0] = 1
            return act
        act, rep = self.act_sk.step(observation)
        if rep is not None:
            r["last_rep"] = f"{self.W2_GROUPS[idx]}→{rep['结果']}"
            r["group"] = None
        return act

    def _w2_fine_note(self):
        """精细调控（15°/俯仰）的门槛说明：**树干已经在画面里足够大**才允许（[我] 2026-11-26）。

        本地没有"画面占比"这个量，用"准心命中树干且距离 ≤3.5 米"近似（树干占画面约 30%+）。
        """
        hit = getattr(self, "_w2_hit", None) or {}
        name = hit.get("block_name")
        dist = hit.get("block_distance")
        near_trunk = (name in WOODS) and dist is not None and float(dist) <= 3.5
        if near_trunk:
            return "树干已经在画面里很大了 → 现在可以用 8~12 微调准心（抬头/低头/15° 细调）。"
        return ("树干在画面里还小 → **先走过去**（0/1/2/3），别用 8~12 微调；"
                "等你走到树干占画面明显变大、准心能对上它时再微调。")

    def _w2_start_group(self, idx, observation, r):
        """把模型选的动作组交给动作执行器（[我] 2026-11-26：一组到底再问下一次）。"""
        pos = observation["position"]
        yaw = float(observation["orientation"]["yaw"])
        px, pz = float(pos[0]), float(pos[2])
        right = (-math.cos(math.radians(yaw)), -math.sin(math.radians(yaw)))
        if idx == 0:
            ok = self.act_sk.start("Walk_forward", observation, 格数=1)
        elif idx == 13:
            # 【13 号：破坏挡准心的树叶】只有瞄准阶段、准心命中 leaves 时才允许（v2 第 5 条 B5）
            h13 = observation.get("crosshair_hit") or {}
            if h13.get("block_name") not in LEAVES or h13.get("traced_block_x") is None:
                return False
            cell13 = (int(h13["traced_block_x"]), int(h13["traced_block_y"]),
                      int(h13["traced_block_z"]))
            self._say("模型选 13 号：破坏挡准心的树叶")
            ok = self.act_sk.start("Clear_one", observation, cell=cell13)
        elif idx == 1:
            ok = self.act_sk.start("Strafe", observation, 方向=1)     # 纯左移，不改朝向
        elif idx == 2:
            ok = self.act_sk.start("Strafe", observation, 方向=2)     # 纯右移，不改朝向
        elif idx == 3:
            ok = self.act_sk.start("Walk_forward", observation, 格数=1.2)   # 内部会跳
        elif idx == 4:
            ok = self.act_sk.start("Turn_to", observation, 方位=(yaw - 30.0) % 360.0)
        elif idx == 5:
            ok = self.act_sk.start("Turn_to", observation, 方位=(yaw + 30.0) % 360.0)
        elif idx == 6:
            ok = self.act_sk.start("Turn_to", observation, 方位=(yaw - 90.0) % 360.0)
        elif idx == 7:
            ok = self.act_sk.start("Turn_to", observation, 方位=(yaw + 90.0) % 360.0)
        elif idx == 8:
            ok = self.act_sk.start("Turn_to", observation, 方位=(yaw - 15.0) % 360.0)
        else:
            ok = self.act_sk.start("Turn_to", observation, 方位=(yaw + 15.0) % 360.0)
        r["group"] = self.W2_GROUPS[idx]
        r["last_group"] = self.W2_GROUPS[idx]
        return bool(ok)

    def _w2_pitch_act(self, observation, deg):
        """把俯仰调到绝对角度 deg（正=低头），一个动作搞定。"""
        act = list(NOOP)
        act[3] = EnvPerception.pitch_action(observation, deg)
        return act

    def _w2_fallback(self, observation):
        """调用用尽/预算满了 → 本地兜底：朝目标方位直走（不再问模型）。"""
        if not self.act_sk.busy():
            self.act_sk.start("Walk_forward", observation, 格数=1)
        act, rep = self.act_sk.step(observation)
        return act

    def step(self, observation):
        if self.finished:
            return None
        logs = self._log_count(observation)
        if logs >= NEED_LOGS:
            self.finished = True
            self._say(f"原木 {logs}/{NEED_LOGS} 已够 → 树阶段结束，交回旧逻辑做木制合成")
            return None
        if self.handoff:
            if logs > self.logs_at_handoff \
                    or self.handoff_steps > getattr(self, "handoff_cap", 240):
                if self.handoff_steps > 8:
                    self._say(f"砍树结束（步 {self.handoff_steps}，原木 {logs}/{NEED_LOGS}）→ 回 W2/A")
                # C4：复位平视与目标
                self._pitch_restore = True
                self.chop_owned = False
                self.handoff = False
                self.sk.run = None
                self._resume(observation)
            else:
                self.handoff_steps += 1
                # C 模块（技能层 Chop）：没启动就启动，然后每拍推进
                if not self.sk.busy():
                    cell_c = self.trunk or self.target
                    if not cell_c or None in tuple(cell_c)[:3]:
                        # 没有有效目标格 → 不许启动（之前传 None 进去直接把 agent 崩掉）
                        self.handoff = False
                        self.chop_owned = False
                        self.trunk = None
                        self._say("砍树没有有效目标格 → 放弃这棵树，回 A")
                        return [1, 0, 0, 12, 12, 0, 0, 0]
                    if not self.sk.start("Chop", observation, cell=cell_c):
                        self.handoff = False
                        self.chop_owned = False
                        self._say("砍树模块启动失败 → 放弃这棵树，回 A")
                        self.target = self.trunk = None
                        return [1, 0, 0, 12, 12, 0, 0, 0]
                act_c, rep_c = self.sk.step(observation)
                if rep_c is not None:
                    self._say(f"砍树模块结束：{rep_c['结果']}（原木 {logs}/{NEED_LOGS}）")
                    self._pitch_restore = True
                    self.chop_owned = False
                    self.handoff = False
                    self._resume(observation)
                return act_c
        # 【快照 5 个「立刻回 25 格」触发器】设计稿 §5.1（[我] 2026-11-26 要求补全）
        pos = observation["position"]
        self.step_no = observation.get("step") or self.step_no
        self.world.now = self.step_no          # 给「200 步保质期」用
        hit_t = observation.get("crosshair_hit") or {}
        name_t = hit_t.get("block_name") or "打空"
        # 【冷却】触发器必须限频：**每隔 ≥3 格才允许再触发一次，同一原因 ≥20 步才重复**
        # （[我] 2026-11-26：不加冷却时"卡住 2 步"每两拍触发一次，快照冲到 720 次）
        cool_ok = self.sch.odometer >= 3.0
        cool = getattr(self, "_trig_cool", {})
        self._trig_cool = cool

        def _fire(reason):
            if not cool_ok or self.sch.pending:
                return
            if self.step_no - cool.get(reason, -999) < 20:
                return
            cool[reason] = self.step_no
            self.sch.pending = reason

        # ① 卡住 2 步：**锁存**——卡住只触发一次，脱困（重新走动）后才解锁
        #    （[我] 2026-11-26：不允许每两拍重复触发）
        if self.prev_xz is not None:
            moved_t = abs(pos[0] - self.prev_xz[0]) + abs(pos[2] - self.prev_xz[1])
            self._stuck_steps = getattr(self, "_stuck_steps", 0) + 1 if moved_t < 0.1 else 0
        if getattr(self, "_stuck_steps", 0) >= 2:
            if not getattr(self, "_stuck_fired", False):
                self._stuck_fired = True
                _fire("卡住 2 步")
        else:
            self._stuck_fired = False      # 走动起来了 → 解锁
        # ② 地形/方块突变（准心方块名连续两拍都变）
        if self._last_block_name and name_t != self._last_block_name:
            self._block_chg = getattr(self, "_block_chg", 0) + 1
            if self._block_chg >= 2:
                _fire("地形/方块突变")
                self._block_chg = 0
        else:
            self._block_chg = 0
        self._last_block_name = name_t
        # ③ 先验被证伪：上回报了树，但走了 12 格还没有目标
        if self.target is None and self._tree_claimed and self.sch.odometer > 12.0:
            self._tree_claimed = False
            _fire("先验被证伪（说好的树没找到）")
        # ⑤ 进新群系（群系是格层属性，快照回答后比对；不再用"地板高度跳变"这种代理判据）
        self.guard_prev_y = float(pos[1])
        self.prev_xz = (float(pos[0]), float(pos[2]))          # 给「200 步保质期」用
        # 【建初图】开局先本地 8 向 × 2 俯仰扫一圈（约 16 步），读数随快照传给 API
        if not self.init_done:
            act, done = self._init_scan_step(observation)
            if done:
                self.init_done = True
                self._seed_tree_from_init()
                self.sch.pending = "建初图完成（16 条读数已就绪）"
                self._say(f"建初图完成：{len(self.init_readings)} 条读数 → 下一步随快照发给 API")
            return act
        # 【自动回平视】模型/检查把视角压低了就必须抬起来，否则每次截图全是脚下
        # （[我] 2026-11-26：截图信息大部分是脚下 = 看不到树）。挖树交接期间不干预（S3 要仰头瞄上方块）
        pitch_now = float((observation.get("orientation") or {}).get("pitch", 0.0))
        # 砍树模块（S2/S3/CLEAR/PICK）自己管视角 —— 这里绝不干预（[我] 2026-11-26）
        chop_owns = getattr(self, "chop_owned", False) or self.handoff \
            or bool(getattr(self, "below_cell", None)) \
            or bool(getattr(self.sk, "checking_water", False))
        # 【快照报过水 → 主动低头防水】带冷却：查过一次要等 40 拍才再查，
        # 否则每拍都"有水→低头"刷屏（v2 实测：日志被这句刷满、什么都不干）
        if not chop_owns and not getattr(self, "_water_watch", False) \
                and (self.step_no - getattr(self, "_water_watch_at", -999)) > 40:
            try:
                near_water = self.world.water_near(float(pos[0]), float(pos[2]), 8.0) > 0
            except Exception:
                near_water = False
            if near_water:
                self._water_watch = True
                self._water_watch_at = self.step_no
                self._say("附近地图上有水 → 低头查一次（40 拍内不再重复）")
        if getattr(self, "_water_watch", False) and not chop_owns:
            self._water_watch = False
            sk = self.sk
            if sk is not None and not sk.busy():
                sk.start("Look_down_water", observation) if hasattr(sk, "start") else None
            out_w = list(NOOP)
            out_w[3] = EnvPerception.pitch_action(observation, 45.0)
            return out_w

        # 【平视判定 —— 唯一一处】（docs/设计-树阶段模块结构v2.md 第 8 条）
        #  · C 掌控中 / 正在低头检查 → 不干预
        #  · W2 判"近"（瞄准阶段）      → 不约束（模型自由抬头低头瞄准）
        #  · W2 远/中                    → 一律平视（模型报上坡/下坡时才允许俯仰，那句写进 prompt）
        #  · 模型报"看不到树"            → 自动回平视（复位）
        band_now = self.target_band or (0.0, 99.0)
        near_now = (band_now[0] + band_now[1]) / 2.0 <= self.NEAR_MID_MAX
        if abs(pitch_now) > 7.0 and not chop_owns and not near_now:
            act_p = list(NOOP)
            act_p[3] = EnvPerception.pitch_action(observation, 0.0)
            return act_p

        # 【最高优先级：准心在树干上】任何其他分支（树叶、W2、W1）都不许抢。
        # （[我] 2026-11-26：以前"树叶分支"抢到控制权后，命中树干就再也不生效 →
        #  出现"指着树干却去挖树叶"，所以把这条提到最前面）
        hit_top = observation.get("crosshair_hit") or {}
        if (not self.handoff) and hit_top.get("block_name") in WOODS:
            cell = (hit_top.get("traced_block_x"), hit_top.get("traced_block_y"),
                    hit_top.get("traced_block_z"))
            self.trunk = (int(cell[0]), int(cell[1]), int(cell[2]))
            if not self.approach_trunk:
                self.approach_trunk = True
                self.chop_owned = False        # 树干优先：把"清树叶"那条路让出来
                self._say(f"准心已指到树干 {self.trunk}（{hit_top.get('block_name')}）"
                          f"→ 立刻贴近去砍（最高优先级）")
            # 已经指到树干 → **立刻交接给砍树模块**（[我] 2026-11-26：这种情况就该交接，
            # 不需要先走到 2.2 格；砍树模块自己会走近/对准/砍）
            self.approach_trunk = False
            self.handoff = True
            self.chop_owned = True
            self.handoff_cap = 60
            self.logs_at_handoff = self._log_count(observation)
            self.handoff_steps = 0
            # v2：**不再切旧阶段机**（切了就会走旧 s3 的攻击路径；实测 2917 次 set_phase）
            # 直接进 handoff，由下面的 handoff 分支启动技能层 Chop
            self._say(f"准心在树干上（{float(hit_top.get('block_distance') or 0):.1f} 格）"
                      f"→ 启动砍树技能 Chop")
            return None

        # 【命中木头 → 走近再砍（不用模型）】
        # 不隔空砍：先接管"贴近到 2.2 格"，再由砍树模块出手（[我] 2026-11-26：要走过去）

        # 【树叶挡路】准心是 leaves：
        #   · **如果已经知道树干在哪** → 先把准心/身体对准树干（不许先去挖树叶）
        #   · 只有在完全不知道树干位置时，才交给砍树模块清树叶
        # （[我] 2026-11-26 明确：画面里同时有树干和树叶时，应该移动准心对准树干，不是挖树叶）
        if (not self.chop_owned) and not self.handoff \
                and hit_top.get("block_name") in ("leaves", "leaves2") \
                and float(hit_top.get("block_distance") or 99) < 3.0:
            if self.trunk is not None:
                ybt, pbt = EnvPerception.aim_at(observation, *self.trunk)
                if ybt != 0 or pbt != 12:
                    self._say("准心在树叶上，但已知树干位置 → 先把准心对准树干（不挖树叶）")
                    act_aim = list(NOOP)
                    act_aim[3] = pbt
                    act_aim[4] = 12 + max(-12, min(12, int(ybt)))
                    return act_aim
            self.chop_owned = True
            self.handoff = True
            self.handoff_cap = 60
            self.logs_at_handoff = self._log_count(observation)
            self.handoff_steps = 0
            # v2：不切旧阶段机（切了就走旧 s3）；由 handoff 分支启动 Chop
            self._say("准心被树叶挡住（<3 米）→ 启动砍树技能处理")
            return None

        # （旧"命中即接管贴近"分支已删除：v2 里命中树干走上面的最高优先级分支）
        # 累计里程（绕圈也算），快照间隔按「实际走了多少格」判，不按直线距离
        if self.prev_xz is not None:
            self.sch.add_distance(math.hypot(pos[0] - self.prev_xz[0],
                                             pos[2] - self.prev_xz[1]))
        self.prev_xz = (pos[0], pos[2])
        if not self.ex.origin:
            self.sch.reset(None)            # anchor=None → 第一次必定触发「开局」快照
            self.ex.origin = (pos[0], pos[2])
            self._say(f"起手：位置 ({pos[0]:.1f},{pos[2]:.1f})、朝向 "
                      f"{observation['orientation']['yaw']:.0f}°")

        # 1) 防摔底线：每步都查（不随快照间隔放宽）
        g = FallGuard.check(observation, self.guard_prev_y)
        if g["踩空事故"]:
            self._say(f"踩空！这一步掉了 {g['掉落格数']:.1f} 格")
        self.guard_prev_y = pos[1]
        # 打空只报警：**限频**低头复核（[我] 2026-11-26：不限频会和"扫描时回 0°"打架，
        # 实测在两步之间来回横跳 5600 多步）。
        if g["需复核"]:
            pitch = observation["orientation"]["pitch"]
            if (self.step_no - self.last_look_down > 20) and abs(pitch - 45.0) > self.TURN_TOL:
                self.last_look_down = self.step_no
                act = list(NOOP)
                act[3] = 12 + max(-12, min(12, int(round((45.0 - pitch) / 15.0))))
                return act
        if self.cliff_cooldown > 0:
            self.cliff_cooldown -= 1
        if not g["可走"] and self.cliff_cooldown == 0:
            return self._cliff_step(observation, pos)
        self.blocked_pitch = 0

        # 2) 快照（自适应间隔 + 触发器；「复核树方位」可以强制插一拍）
        fire, why = self.sch.due((pos[0], pos[2]))
        if self.force_snapshot:
            fire, why = True, "复核树方位"
            self.force_snapshot = False
        if fire:
            # 拍快照必须**平视**：低头拍的图看不到树（[我] 2026-11-26：实测低头 15° 占 84.7%，
            # 截图全是脚下 → 模型永远找不到树）。先抬平，下一拍再拍。
            if abs(float((observation.get("orientation") or {}).get("pitch", 0.0))) > 7.0:
                act_lv = list(NOOP)
                act_lv[3] = EnvPerception.pitch_action(observation, 0.0)
                self._say("快照前先回平视（低头拍不到树）")
                return act_lv
            self._say(f"触发快照（{why}）")
            self._snapshot(observation)

        # 3) 看到树之后：先「走 5 步再看一眼」，方位仍一致才进 W2（设计稿 §8.3）
        if self.confirm_stage == "TURN":
            if not self.sk.busy():
                if not self.sk.start("Turn_to", observation, 方位=self.yaw_track[-1]):
                    self.confirm_stage = None      # 启动失败就别卡着（否则永久 NOOP）
                    return list(NOOP)
            act, rep = self.sk.step(observation)
            if rep is not None:
                self._say(f"确认①转向完成（{rep['结果']}）→ 前进 5 格")
                self.confirm_stage = "WALK"
            return act
        if self.confirm_stage == "WALK":
            if not self.sk.busy():
                if not self.sk.start("Walk_forward", observation, 格数=5):
                    # [我] 2026-11-26 实测：这里启动失败后仍调 step() → 永久 NOOP 5700 步
                    self._say("确认②起步失败 → 跳过复核，直接进 W2")
                    self.confirm_stage = None
                    return list(NOOP)
            act, rep = self.sk.step(observation)
            if rep is not None:
                self._say(f"确认②走了 {rep['实际走格']} 格（{rep['结果']}）→ 复核一拍")
                self.confirm_stage = None
                self.force_snapshot = True
            return act

        # 3.5) 靠近后**高精度寻找**：走 3 格 → 扫一圈（8 向 × 2 俯仰档）→ 再走…
        # [我] 2026-11-26：准心射线只有 10 米，必须靠"走近再扫"才能指到树干。
        if self.aim_tree:
            hit = observation.get("crosshair_hit") or {}
            if hit.get("block_name") in WOODS:
                cell = (hit.get("traced_block_x"), hit.get("traced_block_y"),
                        hit.get("traced_block_z"))
                # [我] 2026-11-26：锁到树干后先**走到它旁边**（≤1.5 格）再砍 ——
                # 这样掉落物就落在脚边、自动入包，不需要"捡"。
                self.trunk = (int(cell[0]), int(cell[1]), int(cell[2]))
                self.aim_tree = False
                self.approach_trunk = True
                self._say(f"锁到树干 {self.trunk} → 先走到它旁边再砍（掉落物顺手入包）")
                return list(NOOP)
            act = list(NOOP)
            # ① 先走够这一轮的路（3 格 ≈ 14 步）：**朝向必须先对准「快照给的树方位」**，
            #    不许扫完一圈就顺着当时的朝向乱走（[我] 2026-11-26 明确要求）。
            if self.walk_left > 0:
                pos = observation["position"]
                if self.target is not None:
                    tx, tz = self.target
                    want = math.degrees(math.atan2(-(tx - pos[0]), tz - pos[2])) % 360.0
                    dyaw = (want - observation["orientation"]["yaw"] + 540.0) % 360.0 - 180.0
                    if abs(dyaw) > 15.0:
                        act[4] = 12 + max(-2, min(2, int(round(dyaw / 15.0))))
                        self.aim_tries += 1
                        return act                  # 先转过去，这一拍不迈腿
                    if abs(dyaw) > self.SCAN_TOL:
                        act[4] = 12 + max(-1, min(1, int(round(dyaw / 15.0))))
                self.walk_left -= 1
                act[0] = 1
                self.aim_tries += 1
                return act
            # ② 轻量补看：**只扫 3 个方向 × 水平 1 档**（3 拍），不再原地转一整圈
            #    （[我] 2026-11-26：截图已经交给模型，本地不需要 8×5=40 拍的扫视）
            d = self.scan_i % 3
            pitch = 0.0
            want_yaw = (self.scan_base + (-30.0, 0.0, 30.0)[d]) % 360.0
            dyaw = (want_yaw - observation["orientation"]["yaw"] + 540.0) % 360.0 - 180.0
            pb = EnvPerception.pitch_action(observation, pitch)
            if abs(dyaw) > self.SCAN_TOL or pb != 12:
                if abs(dyaw) > self.SCAN_TOL:
                    act[4] = 12 + max(-2, min(2, int(round(dyaw / 15.0)) or (1 if dyaw > 0 else -1)))
                if pb != 12:
                    act[3] = pb
                self.aim_tries += 1
                return act
            self.scan_i += 1
            self.aim_tries += 1
            if self.aim_tries > 60:
                self._say("补看 60 拍仍没看到木头 → 放弃这棵，回 W1")
                self.aim_tree, self.aim_tries = False, 0
                self.target = None
                self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
                return list(NOOP)
            if self.scan_i >= 3:
                self.scan_i = 0
                self.scan_rounds += 1
                if self.scan_rounds >= 3:
                    self._say(f"补看 {self.scan_rounds} 轮仍没木头 → 放弃这棵，回 W1")
                    self.aim_tree, self.aim_tries = False, 0
                    self.target = None
                    self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
                    return list(NOOP)
                self._say(f"第 {self.scan_rounds} 轮补看没木头 → 再往前走 4 格")
                self.walk_left = self.WALK_STEPS_PER_ROUND
            return act

        # 3.6) 已锁定树干 → 走到它旁边（≤1.5 格）再交给砍树逻辑
        if self.approach_trunk and self.trunk is not None:
            pos = observation["position"]
            tx, tz = self.trunk[0] + 0.5, self.trunk[2] + 0.5
            # 用「到树干表面」的距离（不是到方块中心）—— [我] 2026-11-26 明确
            dist = self._face_dist(pos[0], pos[2], self.trunk[0], self.trunk[2])
            if dist <= 2.2:
                # 【交接前必须让准心真的对上树干】否则旧逻辑进 S3 后看到的不是木头，
                # 会一路 NOOP（[我] 2026-11-26：实测 20 次交接 × 240 拍 ≈ 4800 拍全白烧，
                # 平台还把这些 NOOP 记成非法动作 3877 个）
                hit_h = observation.get("crosshair_hit") or {}
                if hit_h.get("block_name") not in WOODS:
                    self._aim_before_handoff = getattr(self, "_aim_before_handoff", 0) + 1
                    yb3, pb3 = EnvPerception.aim_at(observation, *self.trunk)
                    if (yb3 != 0 or pb3 != 12) and self._aim_before_handoff <= 6:
                        self._say("交接前先对准树干（准心还没在木头上）")
                        act_aim = list(NOOP)
                        act_aim[3] = pb3
                        act_aim[4] = 12 + max(-12, min(12, int(yb3)))
                        return act_aim
                    # 试几次还不对 → 直接交给砍树模块（它会自己继续对/或退回 S0），不再卡在这
                    self._say(f"对准尝试 {self._aim_before_handoff} 次仍不在木头 → 仍交给砍树模块")
                self._aim_before_handoff = 0
                self._say(f"已站到树干旁（{dist:.1f} 格）→ 启动砍树技能 Chop")
                self.approach_trunk = False
                self.handoff = True
                self.logs_at_handoff = self._log_count(observation)
                self.handoff_steps = 0
                self.chop_owned = True
                # v2：不切旧阶段机（切了就走旧 s3），由 handoff 分支启动 Chop；trunk 保留给 Chop 用
                return None
            if not self.sk.busy():
                if not self.sk.start("Walk_to_point", observation, x=tx, z=tz):
                    # 启动失败必须换方向/放弃这棵，否则「启动→失败→NOOP」死循环
                    # （[我] 2026-11-26 实测：这里空转 5700 步）
                    self._say(f"走向树干的起步被拒（目标 {tx:.0f},{tz:.0f}）→ 放弃这棵，回 W1")
                    self.approach_trunk = False
                    self.trunk = None
                    self.target = None
                    self.sch.set_phase_interval(None)
                    self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
                    return list(NOOP)
                return list(NOOP)
            act, rep = self.sk.step(observation)
            if rep is not None:
                self._say(f"贴近树干这一步结束：{rep['结果']}（{rep['实际走格']} 格，"
                          f"误差 {rep['终点误差']}）")
                self.approach_trunk = False
                self.trunk = None
                self.target = None
                self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
                return list(NOOP)
            return act

        # 4) W2 直奔进行中
        # 【旧 W2（点到点 Approach）已停用】v2 第 10 条：W2 只保留 API 动作组那一套。
        # Approach 不再被任何地方 start()，这里保留分支仅为兼容旧自检，实际不会进入。
        if False and self.ap.busy():
            act, rep = self.ap.step(observation)
            if rep is not None:
                self._say(f"W2 结束：{rep['结果']}（{rep['步数']} 步，误差 {rep['终点误差']}）")
                if rep["结果"] == "到达":
                    # [我] 2026-11-26：**只有快照说"很近"了，才启用本地扫视找 log**；
                    # 否则继续沿方位靠近（每 3 格一拍快照），免得离树十几格就白扫。
                    band = self.target_band or (0.0, 99.0)
                    mid = (band[0] + band[1]) / 2.0
                    if mid > self.NEAR_MID_MAX:
                        # 还不够近 → 让 W2 继续靠近（不做本地"沿方位前推"那套约定，
                        # [我] 2026-11-28 明确：没有这个约定，由模型看截图决定动作）
                        self.sch.pending = "到达但还不够近（请模型重新确认远近并继续靠近）"
                        self.aim_tree = False
                        self.handoff = False
                        return list(NOOP)
                    self.near_push = 0
                    self.aim_tree = True
                    self.aim_tries = 0
                    self.scan_rounds = 0
                    self.scan_i = 0
                    self.walk_left = 0
                    self.scan_base = observation["orientation"]["yaw"]
                    self._say(f"已到树附近（原木 {self._log_count(observation)}/{NEED_LOGS}）"
                              f"→ 高精度寻找：走 3 格扫一轮，准心指到木头才砍")
                    return list(NOOP)
                # 被挡/超时 → 把这棵树放弃（危险格已在路上记过），回 W1 换方向
                if self.target is not None:
                    self._say(f"W2 走不通（{rep['结果']}）→ 放弃这棵树，回 W1")
                self.target = None
                if self.w1_sector is not None:
                    self.ex.note_soft(self.w1_sector, "W2 走不通")
                self.sch.set_phase_interval(None)   # 回 W1 → 恢复省调用间隔
                self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
            else:
                return act

        # 4) W2 靠近树：**交给 API 选动作**（[我] 2026-11-26：靠近树本来就是 API 的活儿）
        if self.target is not None and self.target_yaw is not None:
            self.sch.set_phase_interval(self.W2_SNAP)   # 靠近期间：每 3 格拍一次快照
            # [我] 2026-11-26：靠近全部交给模型（截图 + 动作组），本地不再切扫视
            return self._w2_api(observation)

        # 4.5) 没锁定树 → 继续走 W1（W1 自己用快照 API 发现树，发现后才进 W2）

        # 5) 否则 W1：选一个扇区，朝那个方向**分段走**到本圈半径（40 / 80 / 120 …）
        #    注意：选定后要**锁定**这个扇区一路走完，不能每拍重选（否则累计永远清零）
        sel = self.w1_lock if self.w1_lock is not None else self.ex.pick()
        if sel is None:      # pick() 现在保证不会返回 None，这里只留防御
            self._say("没有可走方向（异常）→ 清空锁定重来")
            self.w1_lock = None
            return list(NOOP)
        self.w1_lock = sel
        if self.w1_sector != sel["序号"]:
            self.w1_sector, self.w1_accum, self.w1_fails = sel["序号"], 0.0, 0
        radius = self.ex.RADII[self.ex.level]
        left = radius - self.w1_accum
        if left <= 2.0:
            # 剩下不到 2 格：不再下发"走 1 格"的小段（走点组的到达容差 1.5 格会把 1 格目标
            # 直接判成"到了"，于是 0.0 格成功 → 永远补不上最后一点 → 死循环）。
            self.ex.note_cells(sel["序号"], max(0.0, left))
            self.w1_accum = radius
            left = 0.0
        if left <= 0.0:
            # 这个方向已经走到本圈半径 → 记进探索度，换下一个方向
            self.ex.note_cells(sel["序号"], self.w1_accum)
            self._say(f"扇区 {sel['序号']} 已走到 {self.w1_accum:.0f} 格（本圈 {radius:.0f} 格）"
                      f" → 换方向｜{self.ex.summary()}")
            if self.ex.expand_if_done():
                self._say(f"所有扇区都探完 → 半径扩到 {self.ex.RADII[self.ex.level]:.0f} 格")
            self.w1_sector, self.w1_accum, self.w1_fails, self.w1_lock = None, 0.0, 0, None
            return list(NOOP)
        ang = math.radians(sel["方位"])
        # 本段只走 12 格（≈55 步，落在动作组 60 步上限内），到点再续下一段
        seg = min(12.0, left)
        tx = float(pos[0]) - math.sin(ang) * seg
        tz = float(pos[2]) + math.cos(ang) * seg
        if self.ex.expand_if_done():
            self._say(f"所有扇区探完 → 半径扩到 {self.ex.RADII[self.ex.level]:.0f} 格")
        # 水/悬崖一律只降权，不再用"扇形判禁行"（[我] 2026-11-26：水改格级）
        if not self.sk.busy():
            if self.w1_fails == 0 or self.w1_accum > 0:
                self.ex.note_choice(sel)
            started = self.sk.start("Walk_to_point", observation, x=tx, z=tz)
            if not started:
                # [我] 2026-11-26 实测 bug：启动失败（目标点在水缓冲里）时必须换方向，
                # 否则会「启动→失败→NOOP」无限空转（world-0x4flua3 从步 480 空转到 6000）。
                self._say(f"扇区 {sel['序号']} 起步失败（目标点在水里/被拒）→ 换方向")
                self.ex.note_soft(sel["序号"], "起步失败")
                self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
                return list(NOOP)
            self._say(f"W1：扇区 {sel['序号']}（{sel['方位']:.0f}°）第 "
                      f"{int(self.w1_accum // 12) + 1} 段 → 再走 {seg:.0f} 格"
                      f"（本圈已走 {self.w1_accum:.0f}/{radius:.0f}）")
            return list(NOOP)
        act, rep = self.sk.step(observation)
        if rep is not None:
            idx = sel["序号"]
            walked = float(rep["实际走格"])
            self.w1_accum += walked
            self.ex.note_cells(idx, walked)
            self._say(f"扇区 {idx} 第 {int(self.w1_accum // 12) + 1} 段结束：{rep['结果']}"
                      f"（{walked:.1f} 格，本圈累计 {self.w1_accum:.0f}/{radius:.0f} 格）")
            if rep["结果"] != "成功" and walked < 2.0:
                # 这一小段几乎没走动：换方向，别在一个死角里反复撞
                self.w1_fails += 1
                self._say(f"扇区 {idx} 这一小段没走动（{rep['说明'] or rep['结果']}）"
                          f"→ 换下一个方向（第 {self.w1_fails} 次）")
                self.w1_sector, self.w1_accum, self.w1_lock = None, 0.0, None
            return list(NOOP)
        return act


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
        self.route = RouteLog()     # T10：路线点 / 走过格 / 扇区覆盖（0 额外步数）
        # T12：树阶段重写流水线（开关 TREE_V2 默认关；关掉时这里为 None，行为与旧版一致）
        self.tree_v2 = TreeAttendant(self._ask_snapshot, set_phase=self._tree_set_phase) \
            if TREE_V2 else None
        # 【新的独立树阶段】tree_stage.TreeStage：A/B/C 三模块，零旧变量
        self.tree_v3 = None
        if TREE_V3:
            try:
                import os as _os
                import sys as _sys2
                _here = _os.path.dirname(_os.path.abspath(__file__))
                if _here not in _sys2.path:
                    _sys2.path.insert(0, _here)      # 保证自检/独立运行也能找到同目录模块
                import tree_stage
                self.tree_v3 = tree_stage.TreeStage(
                    ask=self._ask_snapshot,
                    log_count=lambda o: sum(int(i.get("quantity", 0))
                                            for i in (o.get("inventory") or [])
                                            if i.get("item_id") in ("log", "log2")),
                    say=lambda m: print(f"[TREE3] {m}", flush=True))
                print("[TREE3] 独立树阶段已就绪（A/B/C）", flush=True)
            except Exception as exc:
                import traceback
                traceback.print_exc()
                print(f"[TREE3] 初始化失败：{exc}", flush=True)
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
        self.esc_left = 0           # 脱困动作还要执行几步
        self.esc_action = None      # 模型选中的脱困动作
        self.esc_id = None          # 模型选中的动作 id（日志用）
        self.esc_asks = 0           # 本局已问过几次脱困
        self.esc_start = None       # 本次脱困动作执行前的状态
        self.esc_last = None        # 上一次脱困动作的结果（喂回模型）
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
        self.below_cell = None      # 破坏一块木头后要检查的「下方那块」坐标
        self.chop_last = None       # 上一次记过的被砍格（避免重复触发下方检查）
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
        # ---- v3.0 合成状态 ----
        self.craft_target = None    # 当前要合成的物品名
        self.craft_wait = 0         # 合成/放置后的冷却步数
        self.craft_tries = 0        # 同一目标连续尝试次数
        self.placed_table = False   # 是否已有可用的工作台
        # [我] 2026-11-18：石镐按「累计获得过几把」算，不按「此刻手上几把」算。
        # 规划只承诺累计 2 把（含开局预设）；磨坏一把不等于需要再补一把。
        self.picks_peak = 0         # 石镐数量见过的最大值 = 累计获得数
        # [我] 2026-11-25 定：到目标层之后靠挖矿道攒圆石，攒够「一次合完」才退出矿道补合成
        self.tun_craft_exit = 0     # 已为补合成退出矿道几次（防「放不下台子→反复退出」卡死）
        self.tun_craft_off = False  # 退出过太多次仍没补上 → 关掉插队，继续挖矿
        self.tun_craft_cob = 0      # 上次退出时的圆石数（判断有没有真的补上）
        # ---- ⑦ 矿脉收尾（整局级，不能被「隧道重启」清掉）----
        self.vein_last_ore = None   # 最后打掉的那块矿（收尾时熔炉的目标格）
        self.vein_open = set()      # [我] 2026-12-03：已知是空的格（挖过/已通），选矿点时跳过
        self.vein_known = []        # [我] 2026-12-03：扫到但够不着的矿（只记坐标，等挖到同一层再挖）
        self.vein_cap_failed = False  # 收尾放熔炉失败过一次就不再反复重试
        self.furnace_ready = False  # 熔炉已放好 → 不再挖矿（等熔炼模块接手）
        self.smelt_skip_preplace = False  # 例外收尾（地板矿）时才跳过"熔炼前预放工作台"
        # ---- ⑧ 熔炼收尾（整局级）----
        self.furnace_pos = None     # 已放置熔炉的方块坐标（熔炼的视野锚点）
        self.smelt_stage = None     # None / AIM / BURN / VERIFY / BREAK / TABLE / PICK / DONE
        self.smelt_ok = 0           # 已确认入包的铁锭数
        self.smelt_try = 0          # 对准/重试计数
        self.smelt_pending = False  # 已发一次熔炼动作，下一步核对
        self.table_at = None        # 熔炉原位（放工作台的目标格）
        self.torch_stage = None     # 火把支线：None / CRAFT / VERIFY / PLACE / EQUIP
        self.pair_cycle_done = False  # PAIR 是否刚跑完一整轮（人还在两格中央）
        self.tables_made = 0        # 已合成过几张工作台（用于备第二张）
        self.place_pending = False  # 已发放置动作，下一步核对是否真的放下去
        self.tables_before = 0      # 放置前背包里工作台的数量
        self.place_fail = 0         # 放置失败次数
        self.place_strafe = 0       # 放置失败后要平移的剩余步数（把身体挪开腾出格子）
        self.dig_face = 0           # 交替挖矿：0=原朝向，1=反朝向（A/B 两列互换）
        self.dig_base_h = None      # 交替挖矿的基准朝向
        self.dig_move_try = 0       # MOVE 阶段"没落下去"的重试次数
        self.alt_last_y = None      # 交替挖矿：上一步的 y（用于判断是否已落地）
        self.alt_stable = 0         # 交替挖矿：y 连续不变的步数
        self.alt_wait = 0           # 交替挖矿：等落地的剩余步数上限
        self.dig_turn_sign = 1      # 交替挖矿：本轮转向 ±90° 的方向
        self.turned_round = False   # 交替挖矿：本轮是否已转过
        self.widened = False        # 是否已在地下挖开侧壁（两格宽）
        self.wide_stage = "aim"     # WIDEN 子状态：aim / mine
        self.wide_target = None     # WIDEN 目标格
        self.wood_cool_until = 0    # 这步之前不锁定树干（防止 S0↔S2 空转）
        self.pick_logs0 = 0         # 进入 PICK 时的原木数量（用于判断是否捡到）
        self.place_probe = 0        # 放置前微调位置的尝试次数
        # ---- 下挖（DIG）----
        self.dig_steps = 0          # DIG 已消耗步数
        self.dig_probe = 0          # DIG 是否打印过首帧
        self.dig_failed = False     # 本次挖矿是否已停手（若干步后允许重试，不再一局永久放弃）
        self.dig_fail_at = None     # 停手时的步号
        self.dig_retries = 0        # 挖矿已重试轮数
        self.iron_done = False      # 是否已降到目标深度（⑤）
        self.iron_ready = False     # 是否站在目标深度、等待水平矿道（⑥）
        self.iron_wait_n = 0        # 目标深度等待计数（只为打日志）
        # ---- 水平矿道（TUNNEL，⑥）----
        self.tun_stage = None       # None / LEVEL / AIM_A / MINE_A / AIM_B / MINE_B / FLOOR / ADVANCE / TURN
        self.tun_block = None       # 当前要挖的「上格」A
        self.tun_axis = None        # 前进轴：0 = x，1 = z
        self.tun_sign = 0           # 前进方向：+1 / -1
        self.tun_mine = 0           # 当前方块已攻击步数
        self.tun_done_blocks = 0    # 已掘进格数
        self.tun_no_ore = 0         # 连续无矿格数
        self.tun_dead = set()       # 已作废的 (轴, 方向)
        self.tun_turns = 0          # 换向次数
        self.tun_steps = 0          # 矿道累计步数
        self.tun_entry = None       # 走进新格前的坐标（判轴用）
        self.tun_scan = []          # 待顺手看一眼的格子（左壁/右壁/地板）
        self.tun_scan_i = 0         # 扫壁子步骤 0~3
        self.tun_scan_seen = []     # 扫到的 (方块名, 坐标)
        self.tun_ore_try = 0        # 对准侧壁铁矿已尝试步数
        self.tun_center_try = 0     # 居中已尝试步数
        self.tun_clear = None       # 挡在矿道里、需要先挖掉的方块
        self.tun_clear_n = 0        # 本格已清过几次挡路块
        self.tun_ore = None         # 扫描发现的铁矿坐标
        # ---- 水平矿道 v2（按 [我] 2026-11-12 口径重写）----
        self.tun_v2_stage = None    # LEVEL / SCAN / ORE_AIM / ORE_MINE / AIM_U / MINE_U /
                                    # AIM_L / MINE_L / FLOOR / CENTER / ADVANCE / CLEAR /
                                    # BRANCH / RETREAT
        self.tun_hdir = (0, 1)      # 当前掘进方向（单位向量，只有一个非零）
        self.tun_base_yaw = 0.0     # 扫描用的基准朝向
        self.tun_path = []          # 走过的格子（回退用）
        self.tun_seen = []          # 本轮 8 向读数
        self.tun_branch_i = 0       # 分支循环走到第几步
        self.tun_retreat_round = 0  # 回退循环已进行几轮
        self.tun_lower = None       # 当前「下格」坐标
        self.tun_target = None      # 已固定下来的目标格（列坐标），防止目标随人移动
        self.stall = 0              # 看门狗：连续「动作+位置都没变」的步数
        self.stall_act = None
        self.stall_pos = None
        self.craft_none = 0         # 配方推不出来时的短等次数（不无限等）
        self.dig_y0 = None          # 上一层的 y，用于判断「挖了有没有真的下去」
        self.dig_march = 0          # 结算阶段还需前进几步
        self.dig_stage = "CHECK"    # CHECK / READ / MINE / SETTLE
        self.dig_target = None      # 当前目标格 (bx,by,bz)
        self.dig_target_name = None # 目标格方块名（判断是否非实体，如草丛）
        # ---- PAIR（第三种下矿法：两格交界下挖）----
        self.pair_stage = "ALIGN"   # ALIGN / LOOK / MINE / CHECK / AIM_SIDE /
                                    # MINE_SIDE / CHECK_SIDE / RESET / DROP
        self.pair_align = 0         # 对齐已平移步数
        self.pair_align_rounds = 0  # 对齐已重来的轮数（超限就再一轮，绝不硬挖）
        self.pair_side = 1          # 保留字段：邻列朝向由 pair_other_col() 按几何反算，不用它
        self.pair_mine = 0          # 当前方块已攻击步数
        self.pair_wait = 0          # 待落地观察步数
        self.pair_last_y = None     # 待落地前的 y
        self.pair_pitch_deg = 90    # 保留字段（旧 SIDE_SWEEP 用，现行主路径不再用它扫）
        self.pair_retry = 0         # 「两格都空了却没下落」的累计次数
        self.pair_layer_y = None    # 本层开挖前的 y（判断是否真的下降了一层）
        self.pair_slot_y = None     # 本列正在挖的那一层的 y
        self.pair_target2 = None    # 第二格坐标（由第一格 + 跨列几何算出，不靠转 90° 扫）
        self.pair_block = None      # 当前正在挖的那一格（可能是第二格，也可能是它上面的挡路块）
        self.pair_blockers = 0      # 本层已清掉的挡路块数量
        # ---- 工作台事务（井里放 → 合成 → 拆 → 复位）----
        self.tbl_stage = None       # None / ALIGN / FACE / AIM / PLACE / VERIFY / BREAK / RESTORE
        self.tbl_axis = 0           # 交界所在的轴：0=x，1=z
        self.tbl_a = None           # 人站的那一格（列坐标）
        self.tbl_b = None           # 放工作台的那一格（列坐标，紧邻 a）
        self.tbl_floor_y = None     # b 格下方地面块的 y
        self.tbl_home = None        # 原位 (px, pz) —— 复位用
        self.tbl_home_yaw = None    # 原朝向
        self.tbl_tries = 0          # 放置尝试次数
        self.tbl_mine = 0           # 为放工作台先挖空 b 格的动作步数
        self.tbl_side = -1          # 邻格先取 a-1；放不下时翻成 a+1 再试
        self.tbl_break = 0          # 拆工作台已攻击步数
        self.tbl_restore = 0        # 复位平移已走步数
        self.tbl_stuck = 0          # 站不到 a 格中心时残差连续不变的次数
        self.tbl_last_gap = None    # 上一步的站位残差
        self.tbl_fail = 0           # 事务失败次数（对齐失败 / 放置无效）
        self.table_gave_up = False  # 事务连续失败后不再尝试（防止无限重试）
        self.table_pos = None       # 已放置工作台的方块坐标（合成前要对准它）
        self.table_aim_extra = 0    # 「台子在熔炉正下方」时额外低头的次数（最多 3）
        self.tbl_ground = None      # 放置时被对准的那一格（工作台在它正上方）
        self.need_teardown = False  # 工作台放在井里，合成完必须拆掉（否则堵住下挖）
        # ---- 工作台事务「矿道模式」：台子放到正后方那一格（[我] 2026-12-03 批准）----
        self.tt_stage = None        # None / FACE / AIM / PLACE / VERIFY / RESTORE
        self.tt_cell = None         # 正后方那一格的地板格 (x, y, z)
        self.tt_table = None        # 工作台落点 = 地板格正上方一格
        self.tt_yaw0 = None         # 进事务前的朝向（拆完转回去继续挖）
        self.tt_tries = 0           # 瞄准 / 放置重试次数
        self.tt_break = 0           # 拆台已攻击步数
        self.tt_before = 0          # 放置前的台子数量（成功判据：少了 1 张）
        self.pair_base_yaw = None   # 基准朝向（轴线按它定义，每层摆回它）
        self.pair_target = None     # 当前目标格（一律取自准心 traced_block）
        self.perc = EnvPerception()   # 独立感知模块：只给事实，不做决策
        self.spawn = None
        self.done = False

    # ---------- 主循环：环境每步调用一次 ----------
    def act(self, observation):
        """对外入口：原样返回这一拍算出来的动作。

        **[我] 2026-12-01：删掉"什么都不做就改成前进"的兜底。**
        那段是[AI]自己加的（文档里没有[我]批准过），和各阶段的设计相反：
        各阶段返回"什么都不做"都有明确原因（等待核前方格、等待背包变化、等待感知），
        一改成前进会 ① 盲目撞墙（run112：一格台阶前 54 拍）；
        ② 放工作台后推着人走开，重试时位置全漂（run115）。
        """
        return self._act_impl(observation)

    def _act_impl(self, observation):
        self.step += 1
        # 累计获得口径：石镐数量取历史最大值（磨坏减少不影响它）
        try:
            _sp = sum(int(it.get("quantity", 0)) for it in (observation.get("inventory") or [])
                      if it.get("item_id") == "stone_pickaxe")
        except (TypeError, ValueError):
            _sp = 0
        if _sp > self.picks_peak:
            self.picks_peak = _sp
            self.tun_craft_exit = 0      # 真的补上了 → 补合成计数归零
        pos = observation["position"]
        # [我] 2026-12-05：**静默空转心跳** —— 每 200 步打一次"当前阶段/子状态"（只打印，
        #   不产生动作），用来定位"位置不动、又一行日志都没有"的死循环。
        self._hb = int(getattr(self, "_hb", 0)) + 1
        if self._hb % 200 == 0:
            try:
                print(f"[HB] step={self.step} phase={getattr(self, 'phase', '?')} "
                      f"tun2={getattr(self, 'tun_v2_stage', None)} "
                      f"tbl={getattr(self, 'tbl_stage', None)} "
                      f"vein={'Y' if getattr(self, 'vein', None) is not None else 'N'} "
                      f"pos=({float(pos[0]):.2f},{float(pos[1]):.2f},{float(pos[2]):.2f})",
                      flush=True)
            except Exception as _e:      # 心跳绝不能把主循环带崩
                print(f"[HB] (打印失败 {_e!r})", flush=True)
        self.pos_hist.append((pos[0], pos[2]))
        if len(self.pos_hist) > 8:
            self.pos_hist.pop(0)
        # T10 · 路线日志（每步只读 position，不产生动作、不占环境步）
        for _route_line in self.route.tick(observation, self.step):
            print(_route_line, flush=True)
        if self.spawn is None:
            self.spawn = (pos[0], pos[2])

        if self.done:
            return list(NOOP)

        # 【新的独立树阶段 TREE_V3】完全接管树阶段：A/B/C 三模块，不碰旧状态机
        # [我] 2026-11-29 定：这段**必须放在看门狗之前** ——
        #   不然"连续 40 步没动"时老机器会抢走那一拍、强制转向，绕过树阶段。
        # 本拍抛异常 → 直接结束树阶段交回后面流程，不许空转到步数耗尽。
        if self.tree_v3 is not None and not getattr(self.tree_v3, "finished", False):
            try:
                _a3 = self.tree_v3.step(observation)
            except Exception:
                import traceback
                traceback.print_exc()
                self._t3_errors = getattr(self, "_t3_errors", 0) + 1
                print(f"[TREE3] 本拍异常（累计 {self._t3_errors} 次）→ 树阶段直接结束，交回后续流程",
                      flush=True)
                _a3 = None
            if _a3 is not None:
                return _a3
            # 返回 None = 树阶段结束（正常完成：原木够了；或上面因异常结束）
            self.tree_v3.finished = True
            print("[TREE3] 树阶段结束 → 交回后续合成流程", flush=True)

        # ---- 看门狗：防「静默黑洞」 ----
        # 症状（seed 42 实测）：准心指着木头、对准量算出来是 0，某个阶段就一直发 NOOP，
        # 位置不动、日志一行不打，剩下 3292 步全废。这里用「动作与位置都没变」做通用检测：
        # 一旦连续 STALL_MAX 步没变化，就打印现场（阶段 / 准心 / 坐标）并强制回 S0 重决策。
        prev_act = observation.get("last_action")
        prev_list = prev_act.get("action") if isinstance(prev_act, dict) else prev_act
        # 正在攻击方块时不算空转：砍一格木头本来就要 60 步左右，位置不动是正常的，
        # 而且「方块还剩多少」在观测里看不到 —— 这种情况交给 S3 自己的攻击上限管。
        attacking = (isinstance(prev_list, list) and len(prev_list) == 8
                     and prev_list[5] == 3)
        self.prev_act_list = prev_list   # [我] 2026-12-05：给 blocked() 判「上一拍在不在走路」用
        pos_key = (round(pos[0], 1), round(pos[1], 1), round(pos[2], 1))
        if attacking or self.phase == "IRON":
            # 攻击方块时位置本来就不动；IRON 是「已到目标深度、等水平矿道」的占位阶段，
            # 两者都不算空转（否则看门狗会把它从 IRON 踢回 S0 去砍树）。
            self.stall = 0
        elif prev_act is not None and prev_act == self.stall_act and pos_key == self.stall_pos:
            self.stall += 1
        else:
            self.stall = 0
        self.stall_act, self.stall_pos = prev_act, pos_key
        if self.stall >= STALL_MAX:
            hit_dbg = observation.get("crosshair_hit") or {}
            print(f"[WATCHDOG] step={self.step} 连续 {STALL_MAX} 步动作与位置都没变 → "
                  f"阶段={self.phase} 动作={prev_act} 准心={hit_dbg.get('block_name')}"
                  f"@{hit_dbg.get('block_distance')} pos=({pos_key[0]},{pos_key[1]},{pos_key[2]})"
                  f" → 强制回 S0", flush=True)
            self.stall = 0
            self.phase, self.focus, self.walk = "S0", 0, 0
            self.wood_cool_until = 0
            self.attack, self.reaim = 0, 0
            return list(self.turn(2))
        # （TREE_V3 的接管段已上移到看门狗之前：[我] 2026-11-29）

        # T12 · 树阶段重写流水线（开关关 = None，这一整块跳过，行为与旧版完全一致）
        if self.tree_v2 is not None and not self.tree_v2.finished:
            # [我] 2026-11-25 定：砍倒就走，**不追掉落物**（掉落点可能在水里/崖下，硬追会溺水）。
            # 旧逻辑砍完会进 PICK 去捡；这里一看到 PICK 就把控制权收回来，继续找下一棵。
            if self.tree_v2.handoff and self.phase == "PICK":
                self.tree_v2._resume(observation)
                self.phase = "S0"
            tree_act = self.tree_v2.step(observation)
            if tree_act is not None:
                # [我] 2026-11-26：NOOP 兜底 —— 新链路连续 3 拍不给动作就强制前进一拍，
                # 绝不允许"站着不动"（本局最长空等 69 拍）
                if tree_act == list(NOOP):
                    self._tree_noop = getattr(self, "_tree_noop", 0) + 1
                    if self._tree_noop >= 3:
                        self._tree_noop = 0
                        return [1, 0, 0, 12, 12, 0, 0, 0]
                else:
                    self._tree_noop = 0
                return tree_act
            if not self.tree_v2.finished and not self.tree_v2.handoff:
                # 防御：新链路既没结束也没交接，却把控制权交出来了 —— 一定会空转，
                # 日志留痕方便定位（[我] 2026-11-26：这种"静默交出"害了三局）
                self.tree_v2.yields = getattr(self.tree_v2, "yields", 0) + 1
                if self.tree_v2.yields <= 3 or self.tree_v2.yields % 200 == 0:
                    print(f"[TREE] ⚠ 静默交出控制权 第 {self.tree_v2.yields} 次"
                          f"（原木 {self._log_count(observation)}/{NEED_LOGS}、"
                          f"aim={self.tree_v2.aim_tree} approach={self.tree_v2.approach_trunk} "
                          f"confirm={self.tree_v2.confirm_stage} ap={self.tree_v2.ap.busy()} "
                          f"sk={self.tree_v2.sk.busy()} phase={self.phase}）", flush=True)
            # 走到树 3.5 格内 → 交回旧逻辑砍树；砍完（PICK）会立刻被收回

        # v3.3：迷你规划层。挖矿类阶段自己管自己的退出，其余阶段每步都由背包重新决定。
        if self.phase not in ("DIG", "PAIR", "TABLE", "IRON", "TUNNEL", "SMELT"):
            auto = self.auto_phase(observation)
            if auto is not None and auto != self.phase:
                print(f"[NAV] step={self.step} 规划 → {auto}", flush=True)
                self.phase = auto
                if auto in ("DIG", "PAIR"):
                    self.dig_steps, self.dig_probe = 0, 0
                    # 离开地面去挖矿：地面那张工作台已够不到，改用背包里那张备用的
                    self.placed_table = False

        hit = observation.get("crosshair_hit") or {}
        if hit.get("block_name") in WOODS or hit.get("block_name") in LEAVES:
            self.ever_hit = True
        # 准心命中过工作台 → 以后合成前就能用坐标精确对准它（最可靠的坐标来源）
        if hit.get("block_name") == "crafting_table":
            self.table_pos = (hit.get("traced_block_x"), hit.get("traced_block_y"),
                              hit.get("traced_block_z"))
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
        if active and self.is_wood(observation) and self.step >= self.wood_cool_until:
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
        # 受阻处理：一格台阶就跳，两格墙看情况挖台阶或转身。
        # 注意：只有在「已经够得着挖」的时候才让位于挖掘；
        # 否则准心虽然指着树、人却卡在坡下走不动，脱困永远不触发（实测 S0↔S2 死循环）。
        if (self.phase in WALK_PHASES and self.blocked()
                and not (self.is_wood(observation)
                         and (hit.get("block_distance") or 99) <= REACH)):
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
                   "STAIR": self.stair, "BACK": self.back_off, "CRAFT": self.craft,
                   "DIG": self.dig_alt, "WIDEN": self.widen,
                   "PAIR": self.dig_pair, "TABLE": self.table_task,
                   "TUNNEL": self.tunnel_v2, "IRON": self.iron_wait,
                   "SMELT": self.smelt_task,
                   "ESCAPE": self.escape_ask}[self.phase]
        # 硬约束：任何阶段内部异常都不能打死整局（框架不接 act 的异常）。
        # 出错就记下来、退回 S0、发 NOOP 继续跑。
        try:
            return handler(observation)
        except Exception as exc:                      # noqa: BLE001
            print(f"[NAV] step={self.step} 阶段 {self.phase} 异常 "
                  f"{type(exc).__name__}: {exc}", flush=True)
            self.phase, self.focus = "S0", 0
            return list(NOOP)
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

        # v4.1：只信模型给的方位，转过去往前走（不做三角定位/距离粗估）
        self.last_beam = self.bearing_of(observation, info, yaw_at)
        self.tree_wp, self.wp_left = None, 0.0
        self.pitch_target = 0
        print(f"[NAV] step={self.step} 方位 {self.last_beam:.0f}° → 转向靠近", flush=True)
        bins = self.beam_bins(observation)
        return self.turn(bins) if bins else self.walk_action(observation)

    def _tree_chop(self, observation):
        """交接后**直接调用砍树模块 s3**（不经过阶段机分派）。"""
        try:
            return self.s3(observation)
        except Exception:
            import traceback
            traceback.print_exc()
            return [1, 0, 0, 12, 12, 0, 0, 0]

    def _tree_set_phase(self, name, trunk=None):
        """新链路通知旧阶段机切阶段（交接砍树时切到 S3）。

        **同时把「目标格」交给旧逻辑**：砍树模块的 `yaw_bins/pitch_bins` 读的是
        `self.target`，新链路存在 `self.trunk`，不交过去它就崩
        （[我] 2026-11-26：TypeError: 'NoneType' object is not subscriptable，102 次交接全废）。
        """
        self.phase = name
        self.attack, self.reaim, self.walk = 0, 0, 0
        if trunk is not None:
            self.target = (int(trunk[0]), int(trunk[1]), int(trunk[2]))
        print(f"[TREE] 阶段机切到 {name}（目标格 {self.target}）", flush=True)

    def _ask_snapshot(self, prompt, image):
        """T12：树阶段的快照调用（计入全局调用次数；失败就当没看见，沿用旧图）。

        [我] 2026-12-03 批准：**每次都把服务端用量打进日志**，供研究"感知这一问
        到底需要多少思考"。只打印，不参与任何判断。
        """
        self.calls += 1
        try:
            text = self.client.chat(prompt, images=[image] if image else ())
        except Exception as exc:
            print(f"[TREE] step={self.step} 快照调用失败 {type(exc).__name__}: {exc}", flush=True)
            self._log_usage("失败")
            return ""
        self._log_usage("成功")
        return text

    def _log_usage(self, tag):
        """把上一次模型调用的用量拆开打出来：提示词 / 产出 / 其中思考 / 结束原因。"""
        resp = getattr(self.client, "last_response", None) or {}
        usage = resp.get("usage") or {}
        details = usage.get("completion_tokens_details") or {}
        print(f"[TREE] step={self.step} 用量[{tag}] "
              f"提示词={usage.get('prompt_tokens', '-')} "
              f"产出={usage.get('completion_tokens', '-')} "
              f"其中思考={details.get('reasoning_tokens', '-')} "
              f"合计={usage.get('total_tokens', '-')} "
              f"结束原因={resp.get('finish_reason', '-')}", flush=True)

    def beam_bins(self, observation):
        """由「上一次模型回答的绝对方位」算出要转几格（正=右转）。

        v4.1 树阶段的全部寻路就靠这一个数：模型说树在哪个方位，转过去、往前走，
        不再做三角定位 / 环视 / 三档扫描 / 外推 / 后退重捕那套严格判据。
        """
        if self.last_beam is None:
            return 0
        yaw = observation["orientation"]["yaw"]
        delta = (self.last_beam - yaw + 540) % 360 - 180
        return max(-12, min(12, int(round(delta / 15))))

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
            # v3.0：模型调用本身也要兜底。网络抖动 / HTTP 5xx / 空正文 / 截断
            # 都会抛 ModelResponseError，而框架不替我们接 —— 一崩就是整局 0 分。
            try:
                text = self.client.chat(
                    DISCOVER_PROMPT + "\n当前状态：" + json.dumps(state, ensure_ascii=False),
                    images=[image] if image else ())
            except Exception as exc:
                print(f"[NAV] step={self.step} 模型调用失败 {type(exc).__name__}: {exc}", flush=True)
                text = ""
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
                self.tree_wp = None
                self.pitch_target = 0
                print(f"[NAV] step={self.step} 方位 {beam:.0f}° 下次复核 {self.reask_gap} 步",
                      flush=True)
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

        # v4.1：朝模型给的方位走；大角度先转，小角度边走边修
        bins = self.beam_bins(observation)
        if abs(bins) >= 2:
            return self.turn(bins)
        act = self.walk_action(observation)
        act[4] = 12 + max(-1, min(1, bins))
        return act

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
                self.walk = 0
                self.focus = FOCUS_LOCK           # 专注：挖断之前不理会其他触发
                print(f"[NAV] step={self.step} S2 → S3 dist={hit['block_distance']:.2f}", flush=True)
                return self.s3(observation)

        # v3.1：超时必须在最前面。原来这段「走 60 步就回 S0」写在瞄准分支之后，
        # 只要 bins 一直非 0 就永远走不到，于是会无限前进且不打日志
        # （实测 seed 42 最后 200+ 步全是 [1,0,0,...]）。
        self.walk += 1
        if self.walk >= S2_MAX:
            self.walk, self.phase = 0, "S0"
            # 冷却 40 步内不再锁这棵树，否则会 S0↔S2 空转（实测 dist=3.94 反复锁）
            self.wood_cool_until = self.step + 40
            print(f"[NAV] step={self.step} S2 {S2_MAX} 步仍未够到 → 回 S0（冷却 40 步）", flush=True)
            return list(NOOP)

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

        return list(FORWARD)

    # ---------- S3 挖 ----------
    def s3(self, observation):
        # v3.0：拿到第 1 个原木不算完。够 NEED_LOGS 才去做合成，否则回去找下一棵。
        if self.log_count(observation) >= NEED_LOGS:
            self.phase = "CRAFT"
            print(f"[NAV] step={self.step} 原木够了（{self.log_count(observation)}）→ 转合成",
                  flush=True)
            return list(NOOP)
        # 不够就【继续砍同一棵树】，绝对不要跳回 S0：
        # 此时准心还指着树干，回 S0 会被 act() 立刻 LOCK→S2→S3 弹回来，
        # 形成「S0↔S3」每步两行的死循环。
        # 实测代价：seed 42 烧掉 1500 步中的 1320 步、seed 44 在 2/3 原木处烧掉剩余全部步数。
        # 一棵树本来就有 4~6 块原木，砍完它比去找下一棵更省步。

        hit = observation.get("crosshair_hit") or {}

        # 【回平视】任何"低头检查"（下方那块 / 水位检查）做完都必须回 0°，不允许一直低头走路
        # （[我] 2026-11-26：走路不能一直低头；挖树时上下高频扭动就是这里缺互斥）
        if getattr(self, "_pitch_restore", False):
            self._pitch_restore = False
            if abs(float(observation["orientation"].get("pitch", 0.0))) > 2.0:
                act0 = list(NOOP)
                act0[3] = EnvPerception.pitch_action(observation, 0.0)
                return act0
        # 【下方一块检查】破坏一块木头后，先看它「下方那一块」是不是木头：
        #   是 → 先挖掉它；不是 → 不管，直接去找上方那块。
        if self.below_cell is not None:
            yb, pb = EnvPerception.aim_at(observation, *self.below_cell)
            need_turn = (yb != 0 or pb != 12)
            # 【关键】如果已经"对准"了，就不再发"什么都不做"：
            # 之前这里 return self.aim(0,12) → 等于 NOOP，卡死在树干前 40 拍
            # （[我] 2026-11-26：WATCHDOG 报"连续 40 步动作与位置都没变"，阶段=S3）
            if need_turn:
                return self.aim(yb, pb)
            if self.is_wood(observation) and hit.get("block_distance", 99) < REACH:
                self.attack += 1
                self.reaim = 0
                self.below_cell = None            # 检查结束：正在砍
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[NAV] step={self.step} 下方那块不是木头 → 去找上方那块", flush=True)
            self.below_cell = None
            self._pitch_restore = True      # 检查完 → 下一拍先回平视，别再上下扭

        # 刚砍掉一块（锁定格已不是木头）→ 记下它下方那格，下一拍先检查它
        if self.target is not None and not self.is_wood(observation):
            tx, ty, tz = self.target
            if self.chop_last != self.target:
                self.chop_last = self.target
                self.below_cell = (tx, ty - 1, tz)

        if hit.get("block_name") in LEAVES and hit.get("block_distance", 99) < 3.0:
            self.phase, self.clear_step = "CLEAR", 0
            self.focus = FOCUS_LOCK
            print(f"[NAV] step={self.step} 树干被树叶挡住 → 清树叶", flush=True)
            return self.clear(observation)

        if self.is_wood(observation) and hit["block_distance"] < REACH:
            self.target = (hit["traced_block_x"], hit["traced_block_y"], hit["traced_block_z"])
            self.attack += 1
            self.reaim = 0
            # 【关键】准心已经命中 log 之后，**不许再改朝向/俯仰**：
            # MC 里目标一变破坏进度就清零，永远砍不碎（[我] 2026-11-26 指出）
            return [0, 0, 0, 12, 12, 3, 0, 0]

        # 准心滑开（刚砍掉一块时必然发生）：**先重新瞄准"同一棵树上方的下一块"**，
        # 而不是立刻 wander（[我] 2026-11-26：挖掉第一块没进入砍树模块就是这个分支没做好）
        if self.attack > 0 and self.reaim < 20:
            self.reaim += 1
            if self.target is not None:
                tx, ty, tz = self.target
                yb2, pb2 = EnvPerception.aim_at(observation, tx, ty + 1, tz)
                if yb2 != 0 or pb2 != 12:
                    return self.aim(yb2, pb2)
            # （原"已经对准→必须砍"改动已随之还原，旧 s3 保持封存原样）
            return self.aim(self.yaw_bins(observation), self.pitch_bins(observation))

        # 看得到木头但够不到（攻击中距离漂出 3.5 米）→ 先走近，不能原地空瞄
        if self.is_wood(observation):
            bins, pbins = self.yaw_bins(observation), self.pitch_bins(observation)
            if bins or pbins != 12:
                return self.aim(bins, pbins)
            # v3.1：这里原来直接 return FORWARD，被地形卡住就永远前进且不打日志
            self.walk += 1
            if self.walk >= S3_MAX:
                self.walk, self.phase = 0, "S0"
                print(f"[NAV] step={self.step} S3 够不到树干且走不动 → 回 S0", flush=True)
                return list(NOOP)
            return list(FORWARD)

        # （此处原有"不许一进来就放弃／对准后再砍"两处改动，已随旧代码封存而还原：
        #   旧 s3 保持原样，新的树阶段走 tree_stage.py 的 C 模块，不再依赖本函数）
        if (hit.get("block_name") not in WOODS) or self.attack >= 90:
            self.phase, self.pick_wait = "PICK", 0
            self.pick_logs0 = self.log_count(observation)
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
        正常走一步约 0.216 米，6 步窗口约 1.3 米，正常走路不会误判。

        [我] 2026-12-05 定：**只数「在走路」的拍**。
        上一拍要是有前/后/左右移动，位移不动才是"卡住"的证据；
        上一拍是转向、低头核对、破叶、等背包变化 —— 本来就不该有位移，不能算卡住。
        依据 tr21（world-vr9xromk）：步 4054/4089 两次"卡住"时人正在做核对/转向，
        准心读到的是 1.84 米外的 grass_block，根本不是挡路墙。
        """
        a = getattr(self, "prev_act_list", None)
        walking = (isinstance(a, list) and len(a) == 8
                   and (a[0] in (1, 2) or a[1] in (1, 2)))
        if not walking:
            self.stuck = 0
            return False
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
        # 卡住 → 整段交给 API 选动作（本地不再自己猜「右转 30°」）
        self.phase, self.esc_left = "ESCAPE", 0
        self.prev_phase = "S1"
        print(f"[NAV] step={self.step} 卡住（{name}"
              f"{'' if dist is None else ' %sm' % round(dist, 2)}）→ 交给 API 脱困", flush=True)
        return self.escape_ask(observation)

    def record_escape_result(self, observation):
        """一次脱困动作执行完，算出「有没有用」，供下一次问模型时带上。

        给模型的是**事实**（走了多远、方块还在不在），不是结论，
        让它自己决定下一次换不换思路。
        """
        start = self.esc_start or {}
        p0 = start.get("pos")
        pos = observation["position"]
        hit = observation.get("crosshair_hit") or {}
        moved_h = None
        moved_y = None
        if p0:
            moved_h = round(math.hypot(pos[0] - p0[0], pos[2] - p0[2]), 2)
            moved_y = round(pos[1] - p0[1], 2)
        blk = hit.get("block_name")
        d = hit.get("block_distance")
        before = start.get("block")
        gone = (before not in (None, "none_in_range", "none", "air")
                and blk != before)
        self.esc_last = {
            "id": self.esc_id,
            "moved": moved_h,
            "moved_y": moved_y,
            "block_before": before,
            "block_now": blk,
            "block_gone": bool(gone),
            "dist_now": None if d is None else round(float(d), 2),
        }
        print(f"[NAV] step={self.step} 脱困结果 id={self.esc_id} 水平位移={moved_h} "
              f"垂直={moved_y} 方块 {before}→{blk}（消失={gone}）", flush=True)

    def escape_ask(self, observation):
        """脱困：本地只报「卡住了」，动作由模型从固定表里选。

        用户 2026-11-11 决定：脱困这一整段先交给 API，不本地猜。
        模型选一个 id，本地连做 ESCAPE_STEPS 步，然后交回 S1 继续找树。
        """
        # 还有剩下的步数 → 继续执行已选动作
        if self.esc_left > 0 and self.esc_action is not None:
            self.esc_left -= 1
            if self.esc_left == 0:
                self.record_escape_result(observation)   # 算「这次动作到底有没有用」
                self.phase = "S1"
                self.push = 0
                self.stuck = 0
            return list(self.esc_action)

        # 预算用完 / 问太多次 → 退化为本地右转 30°（保证不会卡死整局）
        if self.calls >= self.max_calls or self.esc_asks >= ESCAPE_MAX_ASKS:
            print(f"[NAV] step={self.step} 脱困问不了（calls={self.calls} "
                  f"asks={self.esc_asks}）→ 本地右转 30°", flush=True)
            self.phase, self.esc_left = "S1", 0
            return self.turn(2)

        self.esc_asks += 1
        self.calls += 1
        image = observation.get("image_jpeg_base64") or ""
        hit = observation.get("crosshair_hit") or {}
        state = {"crosshair": hit.get("block_name"),
                 "distance": None if hit.get("block_distance") is None
                 else round(float(hit["block_distance"]), 2),
                 "pitch": observation["orientation"]["pitch"],
                 "pos": [round(v, 2) for v in observation["position"]]}
        # 把「上一次脱困动作 + 它的结果」喂给模型：否则它会反复选同一个无效动作
        # （实测连问 5 次都选 id=9 挖方块，准心读数从 2.6 漂到 5.3 米，白烧 130 步）
        extra = ""
        if self.esc_last is not None:
            extra = ("\n上一次脱困结果：" + json.dumps(self.esc_last, ensure_ascii=False)
                     + "\n如果上一次的动作几乎没让你移动（moved 很小）、或者方块还在（block_gone 为 false），"
                       "就不要再选同一个 id，换一个思路。")
        try:
            text = self.client.chat(
                ESCAPE_PROMPT + extra + "\n当前状态：" + json.dumps(state, ensure_ascii=False),
                images=[image] if image else ())
        except Exception as exc:
            print(f"[NAV] step={self.step} 脱困模型调用失败 {type(exc).__name__}: {exc}",
                  flush=True)
            text = ""

        pick = None
        try:
            raw = (text or "").strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                raw = raw[4:] if raw.lower().startswith("json") else raw
            data = json.loads(raw)
            pick = int(data.get("id"))
        except (ValueError, TypeError, AttributeError):
            print(f"[NAV] step={self.step} 脱困坏输出 {(text or '')[:40]!r}", flush=True)

        if pick not in ESCAPE_ACTIONS:
            pick = 2                        # 兜底：左移一步（侧向脱离）
        self.esc_id = pick
        self.esc_action = list(ESCAPE_ACTIONS[pick])
        # 记下动作前的状态，执行完才能算出「这次到底有没有用」
        self.esc_start = {
            "pos": list(observation["position"]),
            "block": hit.get("block_name"),
            "dist": hit.get("block_distance"),
            "n": self.esc_asks,
        }
        # 挖方块要给足步数：草/泥土徒手约 15~20 tick，8 步挖不掉，
        # 挖不掉就会被重新判成「又卡住了」，白问一轮 API（实测连问 5 次同一个 9）
        steps = ESCAPE_MINE_STEPS if pick == 9 else ESCAPE_STEPS
        self.esc_left = steps - 1
        self.escapes = 0
        print(f"[NAV] step={self.step} 脱困 动作id={pick} {self.esc_action} "
              f"连做 {steps} 步", flush=True)
        return list(self.esc_action)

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
        """v3.0：加两道闸 —— 捡到就走，捡不到也有总步数上限。

        原来是「追着 self.target 走，直到距离 ≤1.2m 才计时」，一旦够不到
        就会无限游走（seed 44 实测在 PICK 里烧掉 900+ 步且一行日志都没有）。
        """
        self.pick_wait += 1

        # ① 已经捡到东西 → 回 S0（若准心还在树干上，act() 会重新 LOCK 继续砍）
        if self.log_count(observation) > self.pick_logs0:
            print(f"[NAV] step={self.step} 拾取成功，原木 {self.log_count(observation)} 个", flush=True)
            self.phase, self.walk, self.pick_wait, self.target = "S0", 0, 0, None
            return list(NOOP)

        # ② 总步数上限：捡不到就换目标，别原地耗死
        if self.pick_wait > PICK_MAX:
            print(f"[NAV] step={self.step} PICK {PICK_MAX} 步未捡到 → 回 S0", flush=True)
            self.phase, self.walk, self.pick_wait = "S0", 0, 0
            return list(NOOP)

        if not self.target:
            self.phase, self.walk, self.pick_wait = "S0", 0, 0
            return list(NOOP)

        tx, _, tz = self.target
        px, _, pz = observation["position"]
        dist = math.hypot(tx + 0.5 - px, tz + 0.5 - pz)
        if dist <= 1.2:
            return list(NOOP)                      # 站到掉落点附近，原地等拾取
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

    # ---------- v3.0 背包与木制合成 ----------
    def inv_counts(self, observation):
        """背包按物品计数。observation['inventory'] 是 [{slot,item_id,quantity,equipped,...}]。"""
        counts = {}
        for row in observation.get("inventory") or []:
            name = row.get("item_id")
            if not name:
                continue
            counts[name] = counts.get(name, 0) + int(row.get("quantity") or 1)
        return counts

    def log_count(self, observation):
        counts = self.inv_counts(observation)
        return counts.get("log", 0) + counts.get("log2", 0)

    def slot_of(self, observation, name):
        for row in observation.get("inventory") or []:
            if row.get("item_id") == name:
                return row.get("slot")
        return None

    def equipped_name(self, observation):
        for row in observation.get("inventory") or []:
            if row.get("equipped"):
                return row.get("item_id")
        return None

    def pickaxe_slot(self, observation):
        """可装备的镐：石优先于木。铁镐只要求「合成出来」，不要求装备。"""
        rows = observation.get("inventory") or []
        for name in ("stone_pickaxe", "wooden_pickaxe"):
            for row in rows:
                if row.get("item_id") == name:
                    return row.get("slot"), name
        return None, None

    def craft_done(self, observation):
        """v3.3：终局目标改为铁镐。木镐/石镐/熔炉只是中间站，不再当作「完成」。"""
        return self.inv_counts(observation).get("iron_pickaxe", 0) >= 1

    def has_furnace(self, observation):
        """熔炉算「有」的条件：背包里有一张，**或者已经放进世界里**（收口放好的那张）。

        [我] 2026-12-03：原来只看背包 —— 熔炉放进矿格后背包就变 0，
        于是规划层一直认为「还缺熔炉」，反复要补合成、反复把台子搬进矿道
        （world-mjnt9xsx 就是这么把台子搬丢、最后合不出铁镐的）。
        """
        if self.inv_counts(observation).get("furnace", 0) >= 1:
            return True
        return bool(self.furnace_ready) or self.furnace_pos is not None

    def cobble_need(self, observation):
        """还差多少圆石。**分两批**（[我] 2026-12-03 定）：

        第一批 = 第 1 把石镐 + 熔炉（3 + 8 = 11 块）——攒够就在井里当场做，
                  有了石镐挖石头快一倍多，熔炉也早点到位；
        第二批 = 剩下的石镐（第 2~7 把，每把 3 块）——按累计获得算，磨坏的不再补，
                  井里或矿道里够料就补。

        为什么要分批：以前一次性要 29 块（21+8），而 PAIR 挖到 y=52 只攒到约 15 块，
        于是先把石镐合掉、熔炉一块不剩 → 熔炉做不出来。
        """
        inv = self.inv_counts(observation)
        picks = inv.get("stone_pickaxe", 0)
        peak = max(self.picks_peak, picks)      # 累计获得口径（磨坏不减）
        furnace = 1 if self.has_furnace(observation) else 0
        # ---- 第一批：第 1 把石镐 + 熔炉 ----
        if peak < 1 or furnace < 1:
            need = 0
            if peak < 1:
                need += STONE_NEED
            if furnace < 1:
                need += FURNACE_NEED
            return need
        # ---- 第二批：剩下的石镐 ----
        rest = STONE_PICKS_WANTED - peak
        if picks < 1:
            rest = max(rest, 1)                 # 一把都不剩 → 至少补一把
        return STONE_NEED * max(rest, 0)

    def best_pickaxe(self, observation):
        """背包里最好的镐 (slot, name)；没有则 (None, None)。"""
        best = (None, None)
        for row in observation.get("inventory") or []:
            name = row.get("item_id")
            if name in PICK_RANK:
                if best[1] is None or PICK_RANK[name] > PICK_RANK[best[1]]:
                    best = (row.get("slot"), name)
        return best

    def ensure_pickaxe(self, observation):
        """手里不是最好的镐就换（石 > 木）。返回要发的装备动作，或 None（不用换）。

        2026-11-12：原来只在「手上没有任何镐」时才装备，导致合出石镐后
        还一直拿木镐挖（挖石头慢 3 倍）。
        """
        slot, name = self.best_pickaxe(observation)
        if name is None:
            return None
        have = self.equipped_name(observation)
        if have in PICK_RANK and PICK_RANK[have] >= PICK_RANK[name]:
            return None
        print(f"[DIG] step={self.step} 换镐 {have} → {name} slot={slot}", flush=True)
        return [0, 0, 0, 12, 12, 5, 0, slot]

    # ================= ⑥ 水平矿道 v2（按 [我] 2026-11-12 口径）=================
    # 每到一个新格：①8 向读数找矿（转视角 = 核验该相对位置的方块）→ ②挖面前上格+下格
    # → ③按坐标核验地板 → ④居中走进去。
    # 地板核验失败时按【分支循环】换向；分支走完进【回退循环】：沿来路退 3 格再试。
    TUN_SCAN_SEQ = (
        (0, 0),      # 0 正 · 平    （前方平视 = 头格那层）
        (-6, 0),     # 1 左 · 平    （左转 90°）
        (-6, 60),    # 2 左 · 下方  （左转 90° 低头 60°：不挖掉平层也看得见下层）
        (6, 0),      # 3 右 · 平    （从左侧一步转到右侧，180°）
        (6, 60),     # 4 右 · 下方  （右转 90° 低头 60°）
        (0, 0),      # 5 正 · 平    （回正；读数与 0 位重复）
        (0, 60),     # 6 正 · 下方  （前方低头 60°：前方那格的下一层）
        # [我] 2026-11-18：**头上（抬头 90°）不做**，只保留脚下。
        (0, 90),     # 7 脚下       （低头 90°：自己脚下那一格 = 矿业最可能紧贴的那层）
        (0, 0),      # 8 回平视     （复位用）
    )
    # 真正要看的方块：正平 / 正下 / 左平 / 左下 / 右平 / 右下 / 脚下。
    # 「脚下」这格在矿脉优先级里属"次优先"（先挖其它方向，都没有才动它）。
    TUN_SCAN_LOW = (7,)     # 上面序列里「脚下」的序号（换表时要跟着改）
    # 为什么低头是 60° 而不是 45°：眼睛在脚底上方 1.62 格、正对邻列出面距离 0.5 格，
    # 45° 射线到达邻列时仍在「平」那层（实测 steps.jsonl 步 4537：站格中心、低头 45°
    # 打到的是左邻平层），只有把平层先挖掉才看得见下层。压到 60° 后射线进入邻列时已经
    # 降到脚底层，不挖平层也能直接读到「左下 / 右下」；站位偏心 ±0.43 格内都成立。
    TUN_BRANCH = (6, -6, -12, 6, -6, -12)   # 分支循环的方向序列（±15° 档位，**相对"固定的掘进方向"算**）：
                                        # （[我] 2026-12-05 定）
                                        #   +90 右 → −90 左 → ±180 来路（回退）→ 再来一轮
                                        #   这样一次右一次左交替，不会连续右转两次；
                                        #   而且每次都从原掘进方向起算，不会累计漂移，
                                        #   总体前进方向仍保持"原方向 / 横向前后"。

    def _tun_yaw_of(self, heading):
        dx, dz = heading
        if dx == 1:
            return 270.0
        if dx == -1:
            return 90.0
        return 0.0 if dz == 1 else 180.0

    def _tun_heading_of(self, yaw_deg):
        y = math.radians(yaw_deg)
        fx, fz = -math.sin(y), math.cos(y)
        if abs(fx) >= abs(fz):
            return (1 if fx > 0 else -1, 0)
        return (0, 1 if fz > 0 else -1)

    def _tun_front3(self, observation):
        """当前朝向下：前方「头格」「脚格」「地板格」。

        人脚在 y=py 时身体占 py 与 py+1 两层，地板是 py-1：
          head = floor(py)+1   ← 先挖它（现在错挖成 floor(py)，等于把脚那层当地板）
          feet = floor(py)     ← 再挖它
          floor = floor(py)-1  ← 留着当路，核验它必须还在
        """
        px, py, pz = observation["position"]
        dx, dz = self.tun_hdir
        fx = int(math.floor(px)) + dx
        fz = int(math.floor(pz)) + dz
        fy = int(math.floor(py))
        return (fx, fy + 1, fz), (fx, fy, fz), (fx, fy - 1, fz)

    def _tun_face(self, observation, yaw_target, pitch_target=0.0):
        """把朝向摆到指定 yaw/pitch；已到位返回 None。

        [我] 2026-12-05：**摆朝向自己做硬上限** —— 同一个目标方向连续摆 20 拍还没到位，
        就当"摆不到、按到位处理"放行（下游靠准心读数自己判断），
        绝不允许一直转圈、还一行日志都不打（那正是"静默空转"的形态）。
        """
        cur = observation["orientation"]
        dyaw = (yaw_target - cur["yaw"] + 540) % 360 - 180
        yb = 0 if abs(dyaw) <= 8 else max(-12, min(12, int(round(dyaw / 15))))
        pb = max(0, min(24, 12 + int(round((pitch_target - cur["pitch"]) / 15))))
        _key = (int(round(yaw_target)) % 360, int(round(pitch_target)))
        if _key == getattr(self, "_tun_face_key", None):
            self._tun_face_n = int(getattr(self, "_tun_face_n", 0)) + 1
        else:
            self._tun_face_key, self._tun_face_n = _key, 0
        if self._tun_face_n > 20:
            # [我] 2026-12-05 定：**摆不到就走近一点再瞄** —— 转不过去多半是目标太远/偏在
            #   侧前方，硬转没用；先朝当前朝向迈一小步靠近，再重新摆（最多两次），
            #   还不行才按到位放行。
            self._tun_face_key, self._tun_face_n = None, 0
            self._tun_face_fwd = int(getattr(self, "_tun_face_fwd", 0)) + 1
            if self._tun_face_fwd <= 2:
                print(f"[TUN2] step={self.step} 朝向摆了 20 拍还没到位"
                      f"（目标 {yaw_target:.0f}°/俯仰 {pitch_target:.0f}°，现 {cur['yaw']:.0f}°"
                      f"/{cur['pitch']:.0f}°）→ 先走近一步再瞄"
                      f"（第 {self._tun_face_fwd}/2 次）", flush=True)
                return list(FORWARD)
            print(f"[TUN2] step={self.step} 走近两次还是摆不到"
                  f"（目标 {yaw_target:.0f}°/俯仰 {pitch_target:.0f}°）→ 按到位放行",
                  flush=True)
            self._tun_face_fwd = 0
            return None
        if yb == 0 and pb == 12:
            self._tun_face_key, self._tun_face_n = None, 0
            return None
        return self.aim(yb, pb)

    def _tun_center_move(self, observation, cx, cz, lateral_only=False):
        """朝目标列中心挪；已居中返回 None。cx/cz 是目标列中心坐标。

        [我] 2026-12-03 批准：要修的轴**跟朝向平行**时必须前后挪，不能横移 ——
        横移永远是"左右"，改不了朝向前后那个轴，于是每步原地晃 0.06 格、永不收敛
        （world-yg75y6sn 步 4613~24000：动作 [0,1]/[0,2] 交替 1.9 万步）。

        [我] 2026-12-03 批准（`lateral_only`，只给矿道前进前那一次传 True）：
        矿道里"前后"是「前进」阶段自己的事，居中只管**横轴**（垂直掘进方向那条轴）。
        依据 world-0y2vfb1l（seed 46）步 23980~23999：人 (163.30, 51, 60.227)、yaw=−270
        （正对 −X）、格中心 z=60.5 → 横轴差 0.273；身体半宽 0.30，探进 z=59 那格 0.073
        格，被那格石壁挡住。旧居中把目标设成「下一格中心」，前后差 0.8 永远超门槛 →
        12 拍全用来撞前墙（准心平视早已打到 4.30 米外的 (158,52,60)，前方两格都是空的），
        横轴 0.273 一次都没修 → 卡死 9700 步。
        """
        px, _, pz = observation["position"]
        yaw = math.radians(observation["orientation"]["yaw"])
        fx, fz = -math.sin(yaw), math.cos(yaw)
        faxis = 0 if abs(fx) >= abs(fz) else 1
        for axis, target, cur in ((0, cx, px), (1, cz, pz)):
            if target is None:
                continue
            gap = cur - target
            # 门槛带一点容差：301.65−301.50 / −18.62−(−18.50) 这类数在浮点里是
            # 0.1200000000000001 > 0.12，会把"已经居中"误判成"还要挪"→ 原地抖。
            if abs(gap) > 0.12 + 1e-9:
                if axis == faxis:
                    if lateral_only:
                        continue        # 前后轴交给「前进」阶段，这里只修横轴
                    return self.pair_forward(observation, gap, axis)
                return self.pair_strafe(observation, axis, gap)
        return None

    # ---- 矿道内「3x3 补合成」判据（[我] 2026-11-25 定）----
    # 到目标层以后圆石不再专门去挖，而是挖矿道时顺手攒；
    # 只有攒够「把剩下的一次合完」才退出矿道去放台子，避免每 3 块就拆装一次工作台。
    def tun_craft_due(self, observation):
        if self.tun_craft_off:
            return False
        # [我] 2026-12-03 批准：插队补合成必须**先真的挖出去过一格**。
        # 刚交接、tun_path 还是空的时候，身后全是没挖开的岩层，台子没有落点
        # （world-yg75y6sn 步 2238：圆石刚好攒到 7，进矿道 4 步就插队 →
        #  候选只有"按朝向猜的身后一格"→ 瞄不到 → 连试 3 次把补合成永久关掉）。
        # 路线为空 → 这次不补，继续挖；等身后有走过的格再说。
        if not (self.tun_path or []):
            return False
        inv = self.inv_counts(observation)
        cob = int(inv.get("cobblestone", 0) or 0)
        picks = int(inv.get("stone_pickaxe", 0) or 0)
        # [我] 2026-12-03：熔炉放进世界后背包是 0，判「还要不要补合成」必须认「已放好」
        furnace = 1 if self.has_furnace(observation) else 0
        if self.picks_peak >= STONE_PICKS_WANTED and furnace >= 1:
            return False                      # 3x3 已经没得做了
        # ① 安全阀：手上一把镐都没有 → 立刻退出补（哪怕只够合一把）
        if picks < 1 and cob >= STONE_NEED:
            return True
        # ② 批量门槛：一次合完「还差的镐 + 熔炉」所需的圆石
        rest = STONE_NEED * max(0, STONE_PICKS_WANTED - self.picks_peak)
        if furnace < 1:
            rest += FURNACE_NEED
        return rest > 0 and cob >= rest

    def tunnel_v2(self, observation):
        hit = observation.get("crosshair_hit") or {}
        name, dist = hit.get("block_name"), hit.get("block_distance")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        if cur[0] is not None:
            cur = (int(cur[0]), int(cur[1]), int(cur[2]))
        px, py, pz = observation["position"]

        # ---- 初始化 ----
        if self.tun_v2_stage is None:
            # 刚进矿道：PAIR 已经把人放在两格交界上了，不需要先扫描、也不需要重新对齐，
            # 直接把面前这两格挖开（第一格才用 aim_at 定位）。扫描从"走进去之后"开始。
            self.tun_v2_stage = "AIM_U"
            self.tun_hdir = (TUN_FORCE_HDIR
                             or self._tun_heading_of(observation["orientation"]["yaw"]))
            if TUN_FORCE_HDIR:
                print(f"[TUN2] 临时开关生效：强制掘进方向 {TUN_FORCE_HDIR}（验证下游用）",
                      flush=True)
            self.tun_path = []
            self.tun_scan_i = 0
            self.tun_seen = []
            self.tun_branch_i = 0
            self.tun_retreat_round = 0
            self.tun_steps = 0
            self.tun_mine = 0
            self.tun_ore = None
            self.tun_base_yaw = observation["orientation"]["yaw"]
            self.tun_block, self.tun_lower = None, None
            self.tun_center_try, self.tun_clear_n = 0, 0
            self.tun_adv_stuck, self.tun_adv_pos = 0, None   # 前进卡住自愈用（方案 A）
            self.tun_adv_clears = 0
            self.tun_block_gone = 0                          # 「准心不再命中」连续计数
            self.tun_swap = False                            # 清沙土时是否已换出杂物
            self.tun_clear, self.tun_entry = None, None
            self.tun_first_block = True
            self._vein_init()          # 矿脉阶段（⑦）状态清零
            print(f"[TUN2] step={self.step} 开始 y={py:.2f} 方向={self.tun_hdir} "
                  f"手持={self.equipped_name(observation)}", flush=True)

        self.tun_steps += 1
        if self.tun_steps > TUN_MAX_STEPS:
            print(f"[TUN2] step={self.step} 步数上限 {TUN_MAX_STEPS} → 停手", flush=True)
            self.tun_v2_stage = None
            self.mark_dig_failed()
            return list(NOOP)
        act = self.ensure_pickaxe(observation)
        if act is not None and not self.tun_swap:
            # tun_swap=True 表示「正在拿杂物清沙砾」——这时不能把镐换回来，
            # 否则会和 SWAP_OUT 来回打架（每步换一次手）。
            return act

        # ---- 矿脉阶段进行中 → 交给它，不走矿道流程 ----
        if self.vein is not None:
            return self.vein_step(observation)

        # [我] 2026-12-05 定：补合成/放台子那类事务打断之后，**从被打断的那一步接回去**
        #   （以前一律压成 LEVEL 从头重扫，"头格已挖开、脚格还没挖"这种半路状态就被当成
        #     "头格没对上"，f10/world-99wej4gy 步 3786 起原地转了两万步）
        _resume = getattr(self, "tun_resume_stage", None)
        if _resume:
            _sv = getattr(self, "tun_saved", None) or {}
            _px0, _pz0 = _sv.get("pos", (px, pz))
            _d0 = math.hypot(float(_px0) - float(px), float(_pz0) - float(pz))
            if _d0 > 0.7 and int(getattr(self, "tun_back_n", 0)) < 30:
                self.tun_back_n = int(getattr(self, "tun_back_n", 0)) + 1
                act = self._walk_to_xz(observation, float(_px0), float(_pz0))
                if act is not None:
                    return act
            self.tun_back_n = 0
            self.tun_resume_stage = None
            self.tun_saved = None
            self.tun_v2_stage = _resume
            self.tun_target = _sv.get("target", None)
            self.tun_block = _sv.get("block", None)
            self.tun_lower = _sv.get("lower", None)
            self.tun_mine = int(_sv.get("mine", 0) or 0)
            print(f"[TUN2] step={self.step} 事务结束 → 回到原位 ({float(px):.2f},"
                  f"{float(pz):.2f}) 接回被打断的那一步（{_resume}，目标格 "
                  f"{self.tun_target}）", flush=True)

        # ⑨ 火把支线（[我] 2026-11-17 定）：矿道里一挖到煤，就插一段
        #   合成 1 次火把 → 在脚下放一根 → 切回石镐，然后继续原来的流程。
        #   （铁镐一到手本局就结束，所以火把必须在铁镐之前做完）
        if self.torch_stage != "DONE":
            act = self.torch_task(observation)
            if act is not None:
                return act

        # [我] 2026-12-05：被“强制往前迈一步”标记 → 这一两拍就发前进（先摆正朝向）
        # 背包已经实得够数（掉落物后到也算）→ 立刻收尾放熔炉（[我] 2026-11-17）。
        # 只在最后那块矿就在身边时接，走远了就先继续掘进（下次路过再收）。
        if self._vein_cap_ready(observation):
            ox, oy, oz = self.vein_last_ore
            if (abs(ox + 0.5 - px) <= 5.0 and abs(oy - py) <= 4.0
                    and abs(oz + 0.5 - pz) <= 5.0):
                self._vein_enter_cap(observation, self.vein_last_ore)
                return list(NOOP)

        # ---- 0.5 · 3x3 补合成插队（[我] 2026-11-25 定）----
        # 矿道挖出来的石头就是圆石来源；攒够「一次合完」就退出矿道去放台子合成，
        # 合完规划层会把阶段送回 TUNNEL，这里从 LEVEL（平视 + 重扫一轮）接着走。
        if self.tun_craft_due(observation):
            self.tun_craft_exit += 1
            if self.tun_craft_exit > 3:
                self.tun_craft_off = True
                print(f"[TUN2] step={self.step} 已为补合成退出 {self.tun_craft_exit - 1} 次"
                      f"仍未补上（多半是矿道里放不下工作台）→ 关掉插队，继续挖矿", flush=True)
            else:
                self.tun_craft_cob = int(self.inv_counts(observation).get("cobblestone", 0) or 0)
                print(f"[TUN2] step={self.step} 圆石 {self.tun_craft_cob} 已够一次批量补合成"
                      f"（石镐累计 {self.picks_peak}/{STONE_PICKS_WANTED}）→ 退出矿道补合成"
                      f"（第 {self.tun_craft_exit} 次）", flush=True)
                # [我] 2026-12-05 定：**记下被打断到哪一步，回来就从那一步接回去**
                #   （以前这里直接把阶段压成 LEVEL，回来从头重扫，于是"头格已挖开、脚格没挖"
                #    这种半路状态被当成"没对上"，f10/world-99wej4gy 步 3786 起原地转了两万步）
                # [我] 2026-12-05 定：**记下被打断时的整份状态**（不只是步骤名）——
                #   步骤 + 站位 + 朝向 + 目标格/头格/脚格 + 已打几拍。
                self.tun_saved = {
                    "stage": self.tun_v2_stage,
                    "target": self.tun_target,
                    "block": self.tun_block,
                    "lower": self.tun_lower,
                    "mine": int(self.tun_mine),
                    "pos": (float(px), float(pz)),
                    "yaw": float(observation["orientation"]["yaw"]),
                }
                self.tun_resume_stage = self.tun_v2_stage
                self.tun_v2_stage = "LEVEL"
                self.tun_first_block = False
                self.tun_scan_i, self.tun_seen = 0, []
                self.tun_swap = False
                self.tun_adv_stuck, self.tun_adv_pos = 0, None
                self.phase = "CRAFT"
                return list(NOOP)

        # ---- 0 · 回平视 ----
        if self.tun_v2_stage == "RESTORE_TUN":
            # 矿脉阶段结束后：先把朝向复位到矿道方向、俯仰回平视
            act = self._tun_face(observation, self._tun_yaw_of(self.tun_hdir), 0.0)
            if act is not None:
                return act
            self.tun_v2_stage = "LEVEL"
            return list(NOOP)

        if self.tun_v2_stage == "LEVEL":
            act = self._tun_face(observation, observation["orientation"]["yaw"], 0.0)
            if act is not None:
                return act
            # [我] 2026-11-18：扫描基准每轮都取「当前朝向」。
            # 原来只在矿道初始化时记一次绝对值，分支转向 90° 后基准还是旧的 →
            # 5 个扫描位整体指错方向（去扫已挖空的来路）。
            self.tun_base_yaw = observation["orientation"]["yaw"]
            self.tun_seen, self.tun_scan_i = [], 0
            self.tun_v2_stage = "SCAN"
            return list(NOOP)

        # ---- 1 · 8 向读数（转视角 = 核验该相对位置的方块是不是铁矿）----
        if self.tun_v2_stage == "SCAN":
            if self.tun_scan_i >= len(self.TUN_SCAN_SEQ):
                # [我] 2026-11-12：同一轮同时扫到「头上 / 脚下」和其它方向的矿时，
                # 优先挖其它方向；只有其它方向都没有，才动头上 / 脚下。同级按扫描顺序。
                ore = [(1 if slot in self.TUN_SCAN_LOW else 0, i, slot, c)
                       for i, (n, c, slot) in enumerate(self.tun_seen)
                       if n == "iron_ore" and c[0] is not None]
                # [我] 2026-12-03：**只挖够得着的矿**。射线能穿过空气看很远，
                # 会把"隔着好几层看见的矿"也报进来（world-do037l50：人在 y=52、
                # 矿在 y=45，差 7 格，当成第一块矿反复瞄，448 行白耗）。
                # 够得着 = 垂直差 ≤1 格（身体占的那两层）且水平距离 ≤3 格（攻击约 3.5 米）。
                near, far = [], []
                for item in ore:
                    (near if self._ore_reachable(observation, item[3]) else far).append(item)
                for _p, _j, _s, c in far:
                    if tuple(c) not in self.vein_known:
                        self.vein_known.append(tuple(c))
                if far:
                    print(f"[TUN2] step={self.step} 扫到 {len(far)} 处够不着的矿"
                          f"（垂直差>1 或水平>3 格）→ 先记账，不挖", flush=True)
                ore = near
                ore.sort(key=lambda item: (item[0], item[1]))
                if ore:
                    # 熔炉已经放好 → 不再挖矿（交给熔炼模块）
                    if self.furnace_ready:
                        self.tun_v2_stage = "AIM_U"
                        return list(NOOP)
                    # [我] 2026-11-17：判据是「背包实得够数」。够了就不再挖新矿，
                    # 直接拿最后打掉的那块矿去收尾（放熔炉）。
                    if self._vein_cap_ready(observation):
                        self._vein_enter_cap(observation, self.vein_last_ore)
                        return list(NOOP)
                    pri, _i, slot, cell = ore[0]
                    rest = [(s, c) for _p, _j, s, c in ore[1:]]
                    print(f"[TUN2] step={self.step} 扫描发现铁矿 {cell}（扫描位 {slot}，"
                          f"{'次优先：头顶/脚下' if pri else '优先：侧/前'}），"
                          f"本轮另有 {len(rest)} 处矿备选 → 进矿脉阶段", flush=True)
                    self.vein_start(observation, cell, slot, rest)
                    if self.vein is None:
                        # 这块是「头上」→ 不挖，继续掘进
                        self.tun_v2_stage = "AIM_U"
                    return list(NOOP)
                self.tun_v2_stage = "AIM_U"
                return list(NOOP)
            yaw_off, pitch_abs = self.TUN_SCAN_SEQ[self.tun_scan_i]
            target = (self.tun_base_yaw + yaw_off * 15.0) % 360.0
            act = self._tun_face(observation, target, float(pitch_abs))
            if act is not None:
                return act
            self.tun_seen.append((name, cur, self.tun_scan_i))   # 朝向到位，记读数 + 扫描位
            self.tun_scan_i += 1
            return list(NOOP)

        # ---- 挖矿石 ----
        if self.tun_v2_stage == "ORE_AIM":
            yb, pb = EnvPerception.aim_at(observation, *self.tun_ore)
            if (yb != 0 or pb != 12) and self.tun_mine < 10:
                self.tun_mine += 1
                return self.aim(yb, pb)
            if cur == self.tun_ore:
                self.tun_mine = 0
                self.tun_v2_stage = "ORE_MINE"
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[TUN2] step={self.step} 铁矿 {self.tun_ore} 对不准 → 跳过", flush=True)
            self.tun_v2_stage = "AIM_U"
            return list(NOOP)

        if self.tun_v2_stage == "ORE_MINE":
            if cur == self.tun_ore and self.tun_mine < TUN_MINE_MAX:
                self.tun_mine += 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[TUN2] step={self.step} 铁矿已破（{self.tun_mine} 步）→ 继续扫",
                  flush=True)
            self.tun_scan_i = 0
            self.tun_seen = []
            self.tun_v2_stage = "SCAN"
            return list(NOOP)

        # ---- 2 · 先平视打掉「头格」，再打「脚格」----
        # 只有刚进矿道那一格需要用 aim_at 把准心找到位置；之后一律平视，
        # 准心正前方就是头格（[我] 2026-11-12 明确）。
        if self.tun_v2_stage == "AIM_U":
            u, l, c = self._tun_front3(observation)
            if self.tun_first_block:
                act = self._tun_face_aim(observation, u)
                if act is not None:
                    return act
            else:
                act = self._tun_face(observation, self._tun_yaw_of(self.tun_hdir), 0.0)
                if act is not None:
                    return act
            self.tun_first_block = False
            if cur == u:
                self.tun_mine = 0
                self.tun_u_miss = 0
                self.tun_v2_stage = "MINE_U"
                return [0, 0, 0, 12, 12, 3, 0, 0]
            if cur == l:                       # 头格已经是空的
                self.tun_u_miss = 0
                self.tun_v2_stage = "AIM_L"
                return list(NOOP)
            # [我] 2026-12-05：头格没对上就按准心实际命中处理 → 去瞄脚格；
            #   脚格若也空，会在 AIM_L 里转进"空腔兜底"（核地板 → 直走 → 到墙）。
            print(f"[TUN2] step={self.step} 头格 {u} 没对上（准心={name}{cur}）"
                  f"→ 按准心实际命中处理", flush=True)
            self.tun_v2_stage = "AIM_L"
            return list(NOOP)

        if self.tun_v2_stage == "MINE_U":
            u, l, c = self._tun_front3(observation)
            if cur == u and self.tun_mine < TUN_MINE_MAX:
                self.tun_mine += 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            self.tun_v2_stage = "AIM_L"
            return list(NOOP)

        if self.tun_v2_stage == "AIM_L":
            u, l, c = self._tun_front3(observation)
            self.tun_lower = l
            # 低头一定角度对准「脚格」（就是被我挖掉的头格的正下方那一格）
            act = self._tun_face_aim(observation, l)
            if act is not None:
                return act
            if cur == l:
                self.tun_mine = 0
                self.tun_v2_stage = "MINE_L"
                return [0, 0, 0, 12, 12, 3, 0, 0]
            # [我] 2026-12-05 定（按[我]原话）：脚格也是空的 → 直接核底面；
            #   核到有地就走进去、穿过这段空腔，继续下一格；核不到就换方向。
            print(f"[TUN2] step={self.step} 脚格 {l} 也是空的（准心={name}{cur}）"
                  f"→ 直接核底面", flush=True)
            self.tun_v2_stage = "FLOOR"
            return list(NOOP)

        if self.tun_v2_stage == "MINE_L":
            if cur == self.tun_lower and self.tun_mine < TUN_MINE_MAX:
                self.tun_mine += 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            self.tun_v2_stage = "FLOOR"
            return list(NOOP)

        # ---- 3 · 按坐标核验地板：命中的必须就是「下格的正下方」----
        if self.tun_v2_stage == "FLOOR":
            u, l, c = self._tun_front3(observation)
            act = self._tun_face_aim(observation, c)
            if act is not None:
                return act
            if cur == c and name not in (None, "lava", "water") and name not in NO_HIT:
                print(f"[TUN2] step={self.step} 地板核对通过 {name}{c} → 走进去", flush=True)
                self.tun_target = (u[0], u[2])      # 固定目标格！否则它会随人前进而移动
                self.tun_v2_stage = "CENTER"
                return list(NOOP)
            print(f"[TUN2] step={self.step} 地板核对失败（准心={name}{cur} 期望={c}）"
                  f"→ 分支循环（第 {self.tun_branch_i + 1} 步）", flush=True)
            self.tun_target = None       # [我] 2026-12-05：岔出去就不许再用"我正在走向那一格"
            self.tun_v2_stage = "BRANCH"
            return list(NOOP)

        # ---- 4 · 居中（两轴）----
        if self.tun_v2_stage == "CENTER":
            # [我] 2026-12-03：横移是**相对当前朝向**解释的，朝向不先摆回掘进轴，
            # 横移就会跑到另一条轴上（world-990hb83a：FLOOR 用 aim_at 把朝向拧到 75°，
            # 紧接着右移 12 步 → z 从 246.27 漂到 243.90、贴到侧墙，之后清 12 次也走不动）。
            act = self._tun_face(observation, self._tun_yaw_of(self.tun_hdir), 0.0)
            if act is not None:
                return act
            tgt = self.tun_target or (int(math.floor(px)), int(math.floor(pz)))
            move = self._tun_center_move(observation, tgt[0] + 0.5, tgt[1] + 0.5,
                                         lateral_only=True)
            if move is not None and self.tun_center_try < 12:
                self.tun_center_try += 1
                return move
            self.tun_center_try = 0
            self.tun_entry = (px, pz)
            self.tun_v2_stage = "ADVANCE"
            return list(NOOP)

        # ---- 5 · 平视走进去（按坐标判断到位）----
        if self.tun_v2_stage == "ADVANCE":
            act = self._tun_face(observation, self._tun_yaw_of(self.tun_hdir), 0.0)
            if act is not None:
                return act
            u, l, c = self._tun_front3(observation)
            tgt = self.tun_target or (u[0], u[2])
            if (int(math.floor(px)), int(math.floor(pz))) != tgt:
                # [我] 2026-11-18（方案 A）：卡住自愈 ——
                # 连续 3 步「位置一点没动」就认为路上有东西挡着：
                # 把「准心命中的那格」当机头格（没有命中就用坐标算出的前方头格），
                # 一直破坏到它不存在，再破坏它下面一格，然后核对地板决定前进还是转。
                here = (round(px, 2), round(pz, 2))
                if here == self.tun_adv_pos:
                    self.tun_adv_stuck += 1
                else:
                    self.tun_adv_pos, self.tun_adv_stuck = here, 0
                if self.tun_adv_stuck >= TUN_ADV_STUCK:
                    if name in ("lava", "water"):
                        print(f"[TUN2] step={self.step} 前方是 {name} → 不挖，转分支",
                              flush=True)
                        self.tun_adv_stuck, self.tun_adv_pos = 0, None
                        self.tun_v2_stage = "BRANCH"
                        return list(NOOP)
                    self.tun_adv_clears += 1
                    if self.tun_adv_clears > TUN_ADV_CLEARS_MAX:
                        print(f"[TUN2] step={self.step} 前方清了 "
                              f"{TUN_ADV_CLEARS_MAX} 次仍走不过去 → 停手", flush=True)
                        self.tun_v2_stage = None
                        self.mark_dig_failed()
                        return list(NOOP)
                    # [我] 2026-12-03：准心打到 3.5 米外的东西时不许直接开打
                    # （攻击有效距离约 3.5 米，实测 5.49 米连打 100 步一点没动）。
                    # 先把朝向摆回掘进轴，让准心重新落在近处那格再看。
                    if dist is not None and float(dist) > REACH:
                        print(f"[TUN2] step={self.step} 准心打到 {float(dist):.2f} 米外的 "
                              f"{name}（超过攻击距离 {REACH} 米）→ 先回正朝向再判断",
                              flush=True)
                        act = self._tun_face(observation, self._tun_yaw_of(self.tun_hdir), 0.0)
                        if act is not None:
                            return act
                        self.tun_adv_stuck = 0
                        return list(NOOP)
                    blk = cur if (cur is not None and name not in NO_HIT) else u
                    self.tun_block = (int(blk[0]), int(blk[1]), int(blk[2]))
                    self.tun_lower = (int(blk[0]), int(blk[1]) - 1, int(blk[2]))
                    self.tun_mine = 0
                    self.tun_block_gone = 0
                    # [我] 2026-11-18：要清的是沙土类 → 先换泥土（省镐耐久），清完再换回
                    self.tun_swap = (name in TUN_GRAVEL) and (
                        self.slot_of(observation, TUN_SWAP_ITEM) is not None)
                    print(f"[TUN2] step={self.step} 前进被挡（{self.tun_adv_stuck} 步没挪动，"
                          f"准心={name}@{dist}，第 {self.tun_adv_clears} 次清路）"
                          f" → 开始破坏头格 {self.tun_block}"
                          f"{'（先换泥土再挖，省镐耐久）' if self.tun_swap else ''}", flush=True)
                    self.tun_v2_stage = "SWAP_OUT" if self.tun_swap else "REBLOCK_U"
                    if self.tun_swap:
                        return list(NOOP)
                    return [0, 0, 0, 12, 12, 3, 0, 0]
                return list(FORWARD)
            # 到位 → 记账、进入下一格
            self.tun_path.append((int(math.floor(px)), int(math.floor(pz))))
            self.tun_clear_n = 0
            self.tun_block = None
            self.tun_branch_i = 0
            self.tun_target = None
            self.tun_adv_stuck, self.tun_adv_pos = 0, None
            self.tun_adv_clears = 0
            self.tun_ring_done = False       # [我] 2026-12-05：新一格 → 开挖前重新考虑要不要扫周围
            self.tun_u_miss = 0
            print(f"[TUN2] step={self.step} 进入 ({(int(math.floor(px)))},"
                  f"{(int(math.floor(pz)))}) 第 {len(self.tun_path)} 格", flush=True)
            self.tun_v2_stage = "LEVEL"
            return list(NOOP)

        # ---- 5b · 清路①：破坏挡路的「头格」，直到准心稳定不再命中它 ----
        if self.tun_v2_stage == "SWAP_OUT":
            # 换成杂物再挖沙土类（镐破沙砾不加速但照样扣耐久）
            slot = self.slot_of(observation, TUN_SWAP_ITEM)
            if slot is not None and self.equipped_name(observation) != TUN_SWAP_ITEM:
                print(f"[TUN2] step={self.step} 换手 {self.equipped_name(observation)} → "
                      f"{TUN_SWAP_ITEM} slot={slot}（省镐耐久）", flush=True)
                return [0, 0, 0, 12, 12, 5, 0, slot]
            self.tun_v2_stage = "REBLOCK_U"
            return list(NOOP)

        if self.tun_v2_stage == "REBLOCK_U":
            if cur == self.tun_block:
                self.tun_block_gone = 0
                if self.tun_mine < TUN_MINE_MAX:
                    self.tun_mine += 1
                    return [0, 0, 0, 12, 12, 3, 0, 0]
                # [我] 2026-12-05 定：**打满上限、准心还指着它 → 不算挖掉**（上限只限制拍数，
                #   不能替我们决定"这块没了"）→ 打不动就重新平视看一眼前方那一列（换方向）。
                print(f"[TUN2] step={self.step} 头格 {self.tun_block} 打了 "
                      f"{self.tun_mine} 拍还在（准心仍指着它）→ 判打不动，重新平视重扫",
                      flush=True)
                self.tun_mine, self.tun_block_gone = 0, 0
                self.tun_adv_stuck, self.tun_adv_pos = 0, None
                self.tun_target = None
                self.tun_v2_stage = "LEVEL"
                return list(NOOP)
            else:
                # 准心已经不在这一格 → 还要连续看几步确认「稳定」
                self.tun_block_gone += 1
                if self.tun_block_gone < TUN_STABLE:
                    return list(NOOP)
            print(f"[TUN2] step={self.step} 头格 {self.tun_block} 已稳定不存在"
                  f"（{self.tun_mine} 步，准心={cur}）→ 破坏脚格 {self.tun_lower}",
                  flush=True)
            self.tun_mine, self.tun_block_gone = 0, 0
            self.tun_v2_stage = "REBLOCK_L"
            return list(NOOP)

        # ---- 5c · 清路②：破坏「脚格」（同样要准心稳定不命中），完事交给 FLOOR ----
        if self.tun_v2_stage == "REBLOCK_L":
            yb, pb = EnvPerception.aim_at(observation, *self.tun_lower)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            if cur == self.tun_lower:
                self.tun_block_gone = 0
                if self.tun_mine < TUN_MINE_MAX:
                    self.tun_mine += 1
                    return [0, 0, 0, 12, 12, 3, 0, 0]
                print(f"[TUN2] step={self.step} 脚格 {self.tun_lower} 打了 "
                      f"{self.tun_mine} 拍还在（准心仍指着它）→ 判打不动，重新平视重扫",
                      flush=True)
                self.tun_mine, self.tun_block_gone = 0, 0
                self.tun_adv_stuck, self.tun_adv_pos = 0, None
                self.tun_target = None
                self.tun_v2_stage = "LEVEL"
                return list(NOOP)
            else:
                self.tun_block_gone += 1
                if self.tun_block_gone < TUN_STABLE:
                    return list(NOOP)
            print(f"[TUN2] step={self.step} 脚格 {self.tun_lower} 已稳定不存在"
                  f"（{self.tun_mine} 步）→ 核对地板决定前进还是转", flush=True)
            self.tun_mine, self.tun_block_gone = 0, 0
            self.tun_adv_stuck, self.tun_adv_pos = 0, None
            if self.tun_swap:
                # 清完沙土了 → 换回镐再去核对地板/前进
                self.tun_swap = False
                self.tun_v2_stage = "SWAP_BACK"
                return list(NOOP)
            self.tun_v2_stage = "FLOOR"      # 复用既有地板核对：通过→前进，不通过→分支转向
            return list(NOOP)

        # ---- 5d · 清路完事：换回最好的镐 ----
        if self.tun_v2_stage == "SWAP_BACK":
            act = self.ensure_pickaxe(observation)
            if act is not None:
                return act
            self.tun_v2_stage = "FLOOR"
            return list(NOOP)

        # ---- 6 · 分支循环：先回平视，再按 (+90 右, −180 左, −90 再来路) 依次试 ----
        if self.tun_v2_stage == "BRANCH":
            # [我] 2026-12-05：分支阶段不再有"我正在走向那一格" —— 过期坐标一律清掉
            self.tun_target = None
            act = self._tun_face(observation, observation["orientation"]["yaw"], 0.0)
            if act is not None:
                return act
            if self.tun_branch_i >= len(self.TUN_BRANCH):
                self.tun_retreat_round += 1
                if self.tun_retreat_round > TUN_RETREAT_MAX:
                    print(f"[TUN2] step={self.step} 回退 {TUN_RETREAT_MAX} 轮仍无出口 → 停手",
                          flush=True)
                    self.tun_v2_stage = None
                    self.mark_dig_failed()
                    return list(NOOP)
                self.tun_branch_i = 3          # 从回退点重新试「右90 / 左180」
                self.tun_ret_stuck, self.tun_ret_pos, self.tun_ret_clears = 0, None, 0
                self.tun_v2_stage = "RETREAT"
                return list(NOOP)
            bins = self.TUN_BRANCH[self.tun_branch_i]
            # [我] 2026-12-05 定：**每次从"固定的掘进方向"起算**（绝对方向），
            #   不再在上一支的结果上继续转（那样会累计漂移、也可能连着两次右转）。
            self.tun_hdir = self._tun_rot(getattr(self, "tun_hdir0", self.tun_hdir), bins)
            self.tun_hdir0 = self.tun_hdir   # [我] 2026-12-05：记下"固定的掘进方向"（分支都相对它算）
            self.tun_block = None
            if self.tun_branch_i in (2, 5):     # 这两步转成「朝来路」→ 进回退循环
                self.tun_branch_i += 1
                print(f"[TUN2] step={self.step} 分支：转 {bins * 15:+d}° → 朝来路，准备回退",
                      flush=True)
                self.tun_v2_stage = "RETREAT"
                return self.turn(bins)
            self.tun_branch_i += 1
            print(f"[TUN2] step={self.step} 分支：转 {bins * 15:+d}° 后重新挖验", flush=True)
            self.tun_v2_stage = "AIM_U"
            return self.turn(bins)

        # ---- 7 · 回退循环：平视 + 沿来路退 3 格（不足则退到底）+ 居中 ----
        if self.tun_v2_stage == "RETREAT":
            self.tun_target = None       # [我] 2026-12-05：回退时不许再拿"我正在走向那一格"
            act = self._tun_face(observation, self._tun_yaw_of(self.tun_hdir), 0.0)
            if act is not None:
                return act
            k = min(TUN_RETREAT_CELLS, len(self.tun_path))
            if k <= 0:
                print(f"[TUN2] step={self.step} 没有可退的路 → 停手", flush=True)
                self.tun_v2_stage = None
                self.mark_dig_failed()
                return list(NOOP)
            tgt = self.tun_path[-k]
            tx, tz = tgt[0] + 0.5, tgt[1] + 0.5
            move = self._tun_center_move(observation, tx, tz)
            if move is not None and (int(math.floor(px)), int(math.floor(pz))) == tgt:
                return move                    # 站到那一格了，再微调居中
            # [AI] 2026-12-05 临时诊断（只打印，不改行为）：查 f2 里"回退走了 131 格"。
            self.tun_dbg_n = getattr(self, "tun_dbg_n", 0) + 1
            if self.tun_dbg_n % 20 == 1:
                print(f"[TUN2-诊断] step={self.step} RETREAT 第{self.tun_dbg_n}拍 "
                      f"人=({int(math.floor(px))},{int(math.floor(pz))}) 目标={tgt} "
                      f"路长={len(self.tun_path)} 轮={self.tun_retreat_round} "
                      f"hdir={self.tun_hdir} 朝向={observation['orientation']['yaw']:.0f}°", flush=True)
            # [我] 2026-12-05 定：**回退里也要有「走不动」自愈** ——
            #   3 拍没挪动 = 被方块顶住：先就地挖准心那格（最多 4 次），
            #   挖了还不动 / 准心没东西可挖 → 回 LEVEL 重新平视扫描（不许永远发前进）。
            _here = (round(px, 2), round(pz, 2))
            if _here == getattr(self, "tun_ret_pos", None):
                self.tun_ret_stuck = getattr(self, "tun_ret_stuck", 0) + 1
            else:
                self.tun_ret_pos, self.tun_ret_stuck = _here, 0
            _at_tgt = (int(math.floor(px)), int(math.floor(pz))) == tgt
            if self.tun_ret_stuck >= 3 and not _at_tgt:
                _dd = dist
                _can_mine = (cur[0] is not None and name not in (None, "lava", "water")
                             and name not in NO_HIT
                             and (_dd is None or float(_dd) <= REACH))
                if _can_mine and getattr(self, "tun_ret_clears", 0) < 4:
                    self.tun_ret_clears = getattr(self, "tun_ret_clears", 0) + 1
                    print(f"[TUN2] step={self.step} 回退时前进不动（连卡 {self.tun_ret_stuck} 拍）"
                          f"→ 挖准心那格 {name}{cur}"
                          f"（第 {self.tun_ret_clears}/4 次）", flush=True)
                    self.tun_ret_stuck = 0
                    return [0, 0, 0, 12, 12, 3, 0, 0]
                print(f"[TUN2] step={self.step} 回退走不动、也没得挖"
                      f"（准心={name}{cur} 目标={tgt}）→ 回 LEVEL 重新平视扫描", flush=True)
                self.tun_ret_stuck, self.tun_ret_pos, self.tun_ret_clears = 0, None, 0
                self.tun_target = None
                self.tun_v2_stage = "LEVEL"
                return list(NOOP)
            if not _at_tgt:
                return list(FORWARD)
            self.tun_path = self.tun_path[:-k]
            self.tun_ret_stuck, self.tun_ret_pos, self.tun_ret_clears = 0, None, 0
            self.tun_retreat_round += 1
            if self.tun_retreat_round > TUN_RETREAT_MAX:
                print(f"[TUN2] step={self.step} 回退 {TUN_RETREAT_MAX} 轮仍挖不通 → 停手",
                      flush=True)
                self.tun_v2_stage = None
                self.mark_dig_failed()
                return list(NOOP)
            print(f"[TUN2] step={self.step} 回退 {k} 格到 {tgt}"
                  f"（第 {self.tun_retreat_round}/{TUN_RETREAT_MAX} 轮）", flush=True)
            self.tun_branch_i = 3
            self.tun_v2_stage = "BRANCH"
            return list(NOOP)

    @staticmethod
    def _tun_rot(heading, bins):
        """把朝向按 ±90/180 度转（bins 是 15° 档位）。"""
        dx, dz = heading
        yaw = math.degrees(math.atan2(-dx, dz)) % 360
        yaw = (yaw + bins * 15.0) % 360
        rad = math.radians(yaw)
        fx, fz = -math.sin(rad), math.cos(rad)
        if abs(fx) >= abs(fz):
            return (1 if fx > 0 else -1, 0)
        return (0, 1 if fz > 0 else -1)

    def _tun_face_aim(self, observation, blk):
        """对准指定方块；已对准返回 None。"""
        yb, pb = EnvPerception.aim_at(observation, *blk)
        if yb == 0 and pb == 12:
            return None
        return self.aim(yb, pb)

    # ================= ⑦ 矿脉（按 [我] 2026-11-12 口述）=================
    # 口诀：坐标对准破坏那块矿 → a 破坏同列「上/下剩下那格」形成两格高、与原矿道相接
    #      → 验这两格下方有无坠落风险 → b 核对新露出的邻格
    #        （只有第一块矿按「正面 / 左右」分规则，之后一律正面规则）
    #      → 前移到刚挖出的空腔中央 → 对准并破坏那块 → 回 a。
    # 只数「本地挖掉的块」：背包数量有拾取延迟（实测要走到掉落点才入包）。
    VEIN_NEED = 3
    VEIN_SLOT_CASE = {0: ("FRONT", 1), 5: ("FRONT", 1), 9: ("FRONT", 1),
                      6: ("FRONT", 0),
                      1: ("LEFT", 1), 2: ("LEFT", 0),
                      3: ("RIGHT", 1), 4: ("RIGHT", 0),
                      7: ("DOWN", 0), 8: ("FRONT", 1)}
    # 2026-11-18 修：删掉「头上」之后扫描位整体前移 —— 7 号现在是「脚下」(DOWN)，
    # 8 号是「回平视」（= 正平那次读数的重复）。原来表里 7=UP、8=DOWN 是旧的，
    # 会把「脚下矿」当成「头上」直接跳过。

    @staticmethod
    def _vein_reset_stand(v):
        """[我] 2026-12-05 定（1）：**换一块矿，就把"反推站位"作废**。

        以前 stand_done 只在这一窝第一块矿时算过一次，换目标矿时不重置 ——
        第二块起就退回普通 aim_at，被挡住就偏 3 格（f2/world-igfwwhy2 步 5590）。
        """
        v["stand_done"], v["stand_th"], v["stand_n"] = False, None, 0
        v["aim_retry"] = 0
        return v

    def _vein_init(self):
        self.vein = None
        self.vein_mined = 0
        # 注意：vein_last_ore / vein_cap_failed / furnace_ready 是整局级的，
        # 放在 reset() 里，隧道重启时不清零（[我] 2026-11-17）

    def _vein_done(self, why):
        """一段矿脉结束：先复位朝向 + 平视，再回矿道（[我] 2026-11-12）。"""
        print(f"[VEIN] step={self.step} {why} → 复位平视后回矿道"
              f"（本窝共挖 {self.vein_mined} 块）", flush=True)
        self.vein = None
        self.tun_seen, self.tun_scan_i = [], 0
        self.tun_v2_stage = "RESTORE_TUN"
        return list(NOOP)

    def _ore_reachable(self, observation, cell):
        """这块矿现在够不够得着：垂直差 ≤1 格（身体占的两层）且水平距离 ≤3 格。

        攻击有效距离实测约 3.5 米；射线能穿过空气看到很远的矿，
        那种只该记账、不该当挖矿目标（[我] 2026-12-03）。
        """
        px, py, pz = observation["position"]
        if abs(cell[1] - int(math.floor(py))) > 1:
            return False
        return math.hypot(cell[0] + 0.5 - px, cell[2] + 0.5 - pz) <= 3.0

    def vein_start(self, observation, cell, slot, pending=None):
        """扫描发现第一块矿 → 建矿脉状态。

        pending：同一轮扫描里还看到的其它矿 [(slot, cell), ...]，
        当前这块挖不动/这段矿挖完时会依次改试它们（[我] 2026-11-12）。
        """
        if not self._vein_begin(observation, cell, slot):
            return
        self.vein["pending"] = list(pending or [])

    def _vein_begin(self, observation, cell, slot):
        """建一份矿脉状态；返回 False 表示这块按规则不挖（头顶）。"""
        case, _layer = self.VEIN_SLOT_CASE.get(slot, ("FRONT", 1))
        if case == "UP":
            # [我] 2026-11-12：头顶的矿一律不挖（天花板上面可能是沙砾，挖了会塌）
            print(f"[VEIN] step={self.step} 头上铁矿 {cell} 不挖（规则：不挖天花板）"
                  f" → 跳过", flush=True)
            return False
        px, py, pz = observation["position"]
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        ox, oy, oz = cell
        dx, dz = ox - cx, oz - cz
        if dx == 0 and dz == 0:
            u = tuple(self.tun_hdir)
        elif abs(dx) >= abs(dz):
            u = (1 if dx > 0 else -1, 0)
        else:
            u = (0, 1 if dz > 0 else -1)
        rule = "SIDE" if case in ("LEFT", "RIGHT") else "FRONT"
        self.vein = {"stage": "MINE", "target": (ox, oy, oz), "u": u, "rule": rule,
                     "i": 0, "aim": 0, "cands": [], "next": None, "moves": 0,
                     "pending": [],
                     # [我] 2026-12-05 定（1）：反推站位必须**跟着目标矿走** ——
                     #   换一块矿就重新算一遍，不许沿用上一块算出来的站位/俯仰档。
                     "stand_done": False, "stand_th": None, "stand_n": 0,
                     "aim_retry": 0, "atk": 0}
        print(f"[VEIN] step={self.step} 第一块矿 {cell} 规则={rule} u={u} "
              f"已挖 {self.vein_mined}/{self.VEIN_NEED}", flush=True)
        return True

    def _vein_pending_or_done(self, observation, why):
        """这段矿挖不下去 → 先改试本轮扫描到的其它矿；全都不行才回矿道。

        [我] 2026-12-03：**已知是空的格直接跳过**。上一局就是拿「同列另一格」
        （已经被挖成空腔的那格）当矿点去瞄 → 准心穿过它打到下面的石头 →
        判「对不准」→ 整窝放弃，背包只有 2/3。
        """
        v = self.vein
        rest = list(v.get("pending") or [])
        while rest:
            slot, cell = rest.pop(0)
            if tuple(cell) in self.vein_open:
                print(f"[VEIN] step={self.step} 备选 {cell} 已经是空的（挖过/已通）→ 跳过",
                      flush=True)
                continue
            print(f"[VEIN] step={self.step} {why} → 改试此轮扫到的另一处 {cell}",
                  flush=True)
            if self._vein_begin(observation, cell, slot):
                self.vein["pending"] = rest
                return list(NOOP)
        return self._vein_done(why)

    def _vein_cands(self, observation, v):
        """b 要核对的邻格（[我] 2026-11-12：**不挖天花板**）。

        - 矿在上层（头层）→ 垂直那格就是天花板 → **不列入候选**（天花板上面可能是
          沙砾，挖了会塌；生成参数估：那一格是沙砾约 1.16%）。
        - 矿在下层（脚层）→ 垂直那格是地板 → 列入候选（地板下方先有坠落核验兜着）。
        规则：第一块矿才可能是 SIDE（背面 + 垂直），之后一律 FRONT（左/右/背面 + 垂直）。
        """
        ox, oy, oz = v["target"]
        y0 = int(math.floor(observation["position"][1]))
        ux, uz = v["u"]
        back = (ox + ux, oy, oz + uz)
        left = (ox + uz, oy, oz - ux)
        right = (ox - uz, oy, oz + ux)
        if oy > y0:
            # 上层矿：不要天花板
            return [((back, "back"))] if v["rule"] == "SIDE" else \
                [(left, "left"), (right, "right"), (back, "back")]
        vert = (ox, oy - 1, oz)
        if v["rule"] == "SIDE":
            return [(back, "back"), (vert, "floor")]
        return [(left, "left"), (right, "right"), (back, "back"), (vert, "floor")]

    def _vein_open_xz(self, observation):
        """已知空的列：走过的矿道格（tun_path）+ 人自己占的那列。"""
        s = {tuple(c) for c in (self.tun_path or [])}
        px, pz = observation["position"][0], observation["position"][2]
        s.add((int(math.floor(px)), int(math.floor(pz))))
        return s

    def _vein_ray_first(self, observation, sx, sz, th, t):
        """从站位 (sx, sz) 按俯仰 th（度）发射线，**先进入谁**：

        先进入矿格 t → True；先撞到「已知不是空」的格子 → False（被挡住）。
        纯几何（0.05 格步长），不发任何动作 —— 这就是"算出来"而不是"试出来"。
        """
        py = observation["position"][1]
        y0 = int(math.floor(py))
        eye = (sx, y0 + EYE_H, sz)
        dx = (t[0] + 0.5) - sx
        dz = (t[2] + 0.5) - sz
        horiz = math.hypot(dx, dz)
        if horiz < 1e-6:
            return False
        c = math.cos(math.radians(th))
        sn = math.sin(math.radians(th))
        d = (dx / horiz * c, -sn, dz / horiz * c)
        open_xz = self._vein_open_xz(observation)
        open3 = {tuple(c0) for c0 in self.vein_open}
        tgt = (int(t[0]), int(t[1]), int(t[2]))
        step = 0.05
        tt = step
        while tt <= 12.0:
            cell = (int(math.floor(eye[0] + d[0] * tt)),
                    int(math.floor(eye[1] + d[1] * tt)),
                    int(math.floor(eye[2] + d[2] * tt)))
            if cell == tgt:
                return True
            if cell not in open3 and not ((cell[0], cell[2]) in open_xz
                                          and cell[1] in (y0, y0 + 1)):
                return False
            tt += step
        return False

    def _vein_pick_stand(self, observation, t):
        """[我] 2026-12-03 批准：选档位不能只看「距离落在 1~4 格」，还要**算遮挡**。

        world-b5n8ic9o 的教训：矿在正前方脚格、头层那格还没挖开 ——
        d=vert/tan45=1.12 看着没问题，可 45° 射线在边界处高 52.12，正好撞进头层那格（52~53）
        的侧面；必须 tanθ > (眼高−目标格顶)/边界距离 才进得去，所以该用 60°。
        这里直接对「每一档 × 每个站位距离」做射线采样，取第一条"先撞到矿格"的。
        返回 (站 x, 站 z, 档位 th)；几何上都看不见 → None。
        """
        px, pz = observation["position"][0], observation["position"][2]
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        dx = t[0] - cx
        dz = t[2] - cz
        base = ((1 if dx > 0 else -1), 0) if abs(dx) >= abs(dz) else (0, (1 if dz > 0 else -1))
        dirs = [base, (0, 1), (0, -1), (1, 0), (-1, 0)]
        open_xz = self._vein_open_xz(observation)
        seen = []
        for u in dirs:
            if u in seen:
                continue
            seen.append(u)
            ux, uz = u
            for th in (45, 60, 75, 30):
                for b in (0.5, 0.7, 0.9, 1.1, 1.3, 1.5, 1.8, 2.1, 2.4, 2.7):
                    sx = t[0] + 0.5 - ux * b
                    sz = t[2] + 0.5 - uz * b
                    if (int(math.floor(sx)), int(math.floor(sz))) not in open_xz:
                        continue              # 站位不在走过的矿道里 → 走不过去
                    if self._vein_ray_first(observation, sx, sz, th, t):
                        return (sx, sz, th)
        return None

    def vein_step(self, observation):
        v = self.vein
        # ---- 0 · 收尾判据：背包实得 iron_ore ≥ VEIN_NEED → 立刻停挖，转「放熔炉」----
        if v.get("cap"):
            return self._vein_cap_step(observation, v)
        if self._vein_cap_ready(observation):
            self._vein_enter_cap(observation, self.vein_last_ore)
            return list(NOOP)
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        if cur[0] is not None:
            cur = (int(cur[0]), int(cur[1]), int(cur[2]))
        px, py, pz = observation["position"]
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        y0 = int(math.floor(py))          # 随时重算：挖了自己脚下那格之后人会掉一层

        # ---- 1 · 坐标对准 → 破坏目标矿 ----
        if v["stage"] == "MINE":
            t = v["target"]
            # [我] 2026-12-03：**先按「哪一档 + 站多远」反推站位**，再瞄。
            # 只有 15° 一档，算出来的角度表达不出来；反过来先挑一档，
            # 再算出"站在离矿块多远射线正好穿过它"，就能必然命中：
            #   d = (眼高 − 矿块中心高度) / tan θ
            if not v.get("stand_done"):
                pick = self._vein_pick_stand(observation, t)
                if pick is not None:
                    v["stand_th"] = pick[2]
                    gap = math.hypot(pick[0] - px, pick[1] - pz)
                    if gap > 0.25 and v.get("stand_n", 0) < 20:
                        v["stand_n"] = v.get("stand_n", 0) + 1
                        act = self._walk_to_xz(observation, pick[0], pick[1], tol=0.2)
                        if act is not None:
                            if v["stand_n"] == 1:
                                print(f"[VEIN] step={self.step} 反推站位：档位 {pick[2]}°"
                                      f" → 站到 ({pick[0]:.2f},{pick[1]:.2f})"
                                      f"（射线实测先命中矿格）", flush=True)
                            return act
                else:
                    v["stand_th"] = None
                    print(f"[VEIN] step={self.step} 矿 {tuple(t)} 任何档位都算不出射线"
                          f"（被挡或不在矿道里）→ 直接判对不准", flush=True)
                v["stand_done"] = True
            yb, pb = EnvPerception.aim_at(observation, *t)
            if v.get("stand_th") is not None:
                # 用"算出来能进矿格"的那一档俯仰，不要被 aim_at 拉回中心角
                pb = max(0, min(24, 12 + int(round(
                    (float(v["stand_th"]) - float(observation["orientation"]["pitch"])) / 15))))
            if (yb != 0 or pb != 12) and v["aim"] < 12:
                v["aim"] += 1
                return self.aim(yb, pb)
            v["aim"] = 0
            if cur == t:
                v["atk"] = v.get("atk", 0) + 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            if not v.get("atk"):
                # [我] 2026-12-03：准心穿过目标格、正打到它下面那格 = 这块已经是空的
                # （挖过/已通）→ 记下来，以后别再拿它当矿点。
                if cur == (t[0], t[1] - 1, t[2]):
                    self.vein_open.add(tuple(t))
                if not v.get("aim_retry"):
                    # [我] 2026-12-05 定（2）：**对不准先重试一次** —— 把反推站位作废、
                    #   重新算一遍（含站到算出来的那个位置），不许一次对不准就弃整窝。
                    #   依据 f2/world-igfwwhy2 步 5590：第三块矿准心偏 3 格，直接弃窝 →
                    #   只拿到 2 块（背包 1/3），后面 9,000 步白挖矿道。
                    self._vein_reset_stand(v)
                    v["aim_retry"] = 1        # helper 会清零 → 这里标成"重试已用"
                    v["aim"] = 0
                    print(f"[VEIN] step={self.step} 铁矿 {t} 对不准（准心={name}{cur}）"
                          f" → 重新反推站位，再试一次", flush=True)
                    return list(NOOP)
                # [我] 2026-12-05 定：**同列上方那块也是矿挡着 → 先挖挡住的那块** ——
                #   否则"想挖下面、准心总打到上面"会反复判对不准（ms44 里 1200+ 次、
                #   矿道↔矿脉来回弹 414 次）。
                if (cur is not None and name == "iron_ore"
                        and int(cur[0]) == int(t[0]) and int(cur[2]) == int(t[2])
                        and int(cur[1]) > int(t[1])):
                    print(f"[VEIN] step={self.step} 下面那块 {t} 被同列 {cur}"
                          f"（也是铁矿）挡住 → 先挖挡住的那块", flush=True)
                    # 状态里记目标用的是 target（不是 ore），必须改它，否则等于没改
                    v["target"] = tuple(int(x) for x in cur)
                    self._vein_reset_stand(v)
                    v["atk"], v["aim"], v["aim_retry"] = 0, 0, 0
                    return [0, 0, 0, 12, 12, 3, 0, 0]
                print(f"[VEIN] step={self.step} 铁矿 {t} 对不准（准心={name}{cur}）"
                      f" → 重试后仍不行 → 换下一处", flush=True)
                return self._vein_pending_or_done(observation, "对不准")
            v["atk"] = 0
            self.vein_mined += 1
            # [我] 2026-11-17：判据改成「背包实得 3 块」，本地计数只做日志；
            # 这块矿的坐标记下来，收尾时就是熔炉要放的那一格。
            self.vein_last_ore = t
            print(f"[VEIN] step={self.step} 铁矿 {t} 已破（本地已挖 {self.vein_mined} 块，"
                  f"背包 {self.inv_counts(observation).get('iron_ore', 0)}/{self.VEIN_NEED}）",
                  flush=True)
            if v.get("post") == "UND":
                # b 里的「地板铁矿」：破坏之后要核它下面那格是不是实心
                v.pop("post", None)
                v["stage"], v["aim"] = "UND", 0
                return list(NOOP)
            # [我] 2026-11-12：矿就在自己脚下时，直接破坏即可，
            # 不需要再做 a（构建两格空），也不需要前移进空腔（人就在那一列上），
            # 后面照常进 b；b 命中后直接在这里对准破坏。
            tox, toy, toz = v["target"]
            if (tox, toz) == (cx, cz) and toy == y0 - 1:
                print(f"[VEIN] step={self.step} 脚下矿：不做两格空、不前移，直接进 b",
                      flush=True)
                v["skip_approach"] = True
                v["cands"] = self._vein_cands(observation, v)
                # [我] 2026-11-17：脚下矿也先走进空腔（把中心挪到自己这一列）捡掉落物
                v["stage"], v["moves"], v["ctr"], v["aim"] = "COLLECT", 0, 0, 0
                return list(NOOP)
            v["stage"], v["aim"] = "PARTNER", 0
            return list(NOOP)

        # ---- a · 破坏同列上/下剩下那格 → 两格高，和原矿道相接 ----
        if v["stage"] == "PARTNER":
            ox, oy, oz = v["target"]
            p = (ox, oy - 1, oz) if oy == y0 + 1 else (ox, oy + 1, oz)
            yb, pb = EnvPerception.aim_at(observation, *p)
            if (yb != 0 or pb != 12) and v["aim"] < 12:
                v["aim"] += 1
                return self.aim(yb, pb)
            v["aim"] = 0
            if cur == p:
                return [0, 0, 0, 12, 12, 3, 0, 0]
            v["pair_low"] = min(oy, p[1])
            self.cavity_other = tuple(p)      # 两格空腔的另一格（放工作台用）
            self.vein_open.add(tuple(p))      # [我] 2026-12-03：这格已经是空的了，别再当矿点
            print(f"[VEIN] step={self.step} a：同列另一格 {p} 已通 → 两格高", flush=True)
            v["stage"], v["aim"] = "FALL", 0
            return list(NOOP)

        # ---- 2 · 验这两格下方有无坠落风险 ----
        if v["stage"] == "FALL":
            ox, oy, oz = v["target"]
            low = v.get("pair_low", min(oy, y0))
            f = (ox, low - 1, oz)
            yb, pb = EnvPerception.aim_at(observation, *f)
            if (yb != 0 or pb != 12) and v["aim"] < 12:
                v["aim"] += 1
                return self.aim(yb, pb)
            v["aim"] = 0
            if cur == f and name not in (None, "lava", "water") and name not in NO_HIT:
                print(f"[VEIN] step={self.step} 两格柱下方 {name}{f} 实心 → 无坠落风险",
                      flush=True)
                v["cands"] = self._vein_cands(observation, v)
                # [我] 2026-11-17：捡东西属于矿脉阶段 —— 空腔建好且坠亡核验通过后，
                # 先走进空腔把掉落物捡了，再看背包够不够，够了才收尾放熔炉。
                v["stage"], v["moves"], v["ctr"] = "COLLECT", 0, 0
                return list(NOOP)
            print(f"[VEIN] step={self.step} 下方核验失败（准心={name}{cur} 期望={f}）",
                  flush=True)
            return self._vein_pending_or_done(observation, "有坠落风险，这一段停手")

        # ---- b.0 · 地板矿：先退出这一格，再挖它（[我] 2026-11-18）----
        if v["stage"] == "FLOOR_RETREAT":
            tx, tz = v.get("retreat_to") or (cx, cz)
            if (cx, cz) != (tx, tz):
                if v["moves"] < 20:
                    v["moves"] += 1
                    act = self._walk_to_xz(observation, tx + 0.5, tz + 0.5)
                    if act is not None:
                        return act
                else:
                    print(f"[VEIN] step={self.step} 退不出这一格（{v['moves']} 步）"
                          f" → 直接挖地板矿", flush=True)
            v["moves"] = 0
            c = v["floor_target"]
            nx, nz = c[0] - cx, c[2] - cz
            v["u"] = ((1 if nx > 0 else -1, 0) if nx else (0, 1 if nz > 0 else -1))
            v["target"], v["rule"] = c, "FRONT"
            v["post"] = "UND"
            v["stage"], v["aim"] = "MINE", 0
            # [我] 2026-12-05 定（1）：换了一块矿 → 反推站位作废，下一拍重新算
            self._vein_reset_stand(v)
            print(f"[VEIN] step={self.step} 已退到 ({cx},{cz}) → 挖地板矿 {c}", flush=True)
            return list(NOOP)

        # ---- b.1 · 地板铁矿挖掉后：核它正下方一格是不是实心 ----
        if v["stage"] == "UND":
            ox, oy, oz = v["target"]
            b1 = (ox, oy - 1, oz)
            yb, pb = EnvPerception.aim_at(observation, *b1)
            if (yb != 0 or pb != 12) and v["aim"] < 12:
                v["aim"] += 1
                return self.aim(yb, pb)
            v["aim"] = 0
            if cur == b1 and name not in (None, "lava", "water") and name not in NO_HIT:
                print(f"[VEIN] step={self.step} 地板铁矿下方 {name}{b1} 实心 → 进 ⑤",
                      flush=True)
                if (cx, cz) == (ox, oz):
                    v["skip_approach"] = True
                    v["cands"] = self._vein_cands(observation, v)
                    print(f"[VEIN] step={self.step} b：核对 {len(v['cands'])} 格 "
                          f"{v['cands']}", flush=True)
                    v["stage"], v["i"] = "SCAN", 0
                    return list(NOOP)
                v["next"] = v["target"]
                v["stage"], v["aim"], v["moves"], v["ctr"] = "APPROACH", 0, 0, 0
                return list(NOOP)
            print(f"[VEIN] step={self.step} 地板铁矿下方核验失败"
                  f"（准心={name}{cur} 期望={b1}）", flush=True)
            return self._vein_pending_or_done(observation, "地板下方是空的，停手")

        # ---- 4 · 走进刚挖出的空腔把掉落物捡了（[我] 2026-11-17）----
        # 挖掉的矿不会自动进背包，必须人走到掉落点才捡得到（实测 world-jnvnp8r2
        # 步 4709~4717）。捡不到 = 坠落核验没过，那条路已经直接回矿道了。
        if v["stage"] == "COLLECT":
            ox, oy, oz = v["target"]
            # [我] 2026-11-17：不能只沿 u 前进 —— 人在空腔「后面/侧面」时就永远走不到。
            # 改成直接朝空腔列的中心按世界正交轴平移（跟当前朝向无关），任意方向都走得进。
            if v["moves"] < 40:
                dx = ox + 0.5 - px
                dz = oz + 0.5 - pz
                if abs(dx) > 0.12 or abs(dz) > 0.12:
                    # 锁定一根轴走到位再换另一根：每步重新挑轴会在两轴之间来回抖，
                    # 实测真机 40 步也挪不进一格（world-2_hzg8ao 步 4655~4696）。
                    ax = v.get("walk_axis")
                    if ax is None:
                        ax = 0 if abs(dx) >= abs(dz) else 1
                        v["walk_axis"] = ax
                    gap = (px - (ox + 0.5)) if ax == 0 else (pz - (oz + 0.5))
                    if abs(gap) <= 0.12:
                        ax = 1 - ax
                        v["walk_axis"] = ax
                        gap = (px - (ox + 0.5)) if ax == 0 else (pz - (oz + 0.5))
                    move = self.pair_strafe(observation, ax, gap)
                    v["moves"] += 1
                    lp = v.get("last_pos")
                    if lp is not None and abs(px - lp[0]) + abs(pz - lp[1]) <= 0.15:
                        v["stall"] = v.get("stall", 0) + 1
                    else:
                        v["stall"] = 0
                    v["last_pos"] = (px, pz)
                    # 跳跃必须有冷却：连续起跳会一直滞空，空中横移只有 0.03~0.05/步。
                    if v["stall"] >= 6 and self.step - v.get("last_jump", -99) >= 12:
                        v["last_jump"] = self.step
                        v["stall"] = 0
                        return [move[0], move[1], 1, 12, 12, 0, 0, 0]
                    return move
            else:
                print(f"[VEIN] step={self.step} 走不进空腔 ({ox},{oz})（{v['moves']} 步）"
                      f" → 直接核对邻格", flush=True)
            print(f"[VEIN] step={self.step} 已进空腔 ({ox},{oz}) 中心，背包 "
                  f"{self.inv_counts(observation).get('iron_ore', 0)}/{self.VEIN_NEED}"
                  f" → 核对 {len(v['cands'])} 格 {v['cands']}", flush=True)
            v["stage"], v["i"] = "SCAN", 0
            return list(NOOP)

        # ---- b · 逐格核对新露出的邻格 ----
        if v["stage"] == "SCAN":
            while v["i"] < len(v["cands"]):
                c, kind = v["cands"][v["i"]]
                yb, pb = EnvPerception.aim_at(observation, *c)
                if (yb != 0 or pb != 12) and v["aim"] < 8:
                    v["aim"] += 1
                    return self.aim(yb, pb)
                v["aim"] = 0
                if cur == c and name == "iron_ore":
                    # [我] 2026-11-12：第一块是「脚下矿」时不做前移，
                    # 人就在这一列上，直接对准破坏即可。
                    ox, oy, oz = v["target"]
                    nx, ny, nz = c
                    dxz = nx - ox, nz - oz
                    if dxz[0]:
                        u = (1 if dxz[0] > 0 else -1, 0)
                    elif dxz[1]:
                        u = (0, 1 if dxz[1] > 0 else -1)
                    else:
                        u = tuple(self.tun_hdir)
                    if kind == "floor":
                        # [我] 2026-11-18：地板矿（正下方那格）先**退出一格**再挖，
                        # 挖完核它正下方是否实心（UND），通过了再走进去把它捡起来。
                        v["floor_target"] = c
                        v["retreat_to"] = (cx - v["u"][0], cz - v["u"][1])
                        v["stage"], v["aim"] = "FLOOR_RETREAT", 0
                        print(f"[VEIN] step={self.step} b 命中地板矿 {c} → 先退一格再挖",
                              flush=True)
                        return list(NOOP)
                    if v.get("skip_approach"):
                        v.pop("skip_approach", None)
                        v["target"], v["u"], v["rule"] = c, u, "FRONT"
                        v["stage"], v["aim"], v["moves"] = "MINE", 0, 0
                        print(f"[VEIN] step={self.step} b 命中铁矿 {c}"
                              f" → 脚下矿后续：不前移，直接对准破坏", flush=True)
                        return list(NOOP)
                    print(f"[VEIN] step={self.step} b 命中铁矿 {c} → 前移后破坏", flush=True)
                    v["next"] = c
                    v["stage"], v["aim"], v["moves"], v["ctr"] = "APPROACH", 0, 0, 0
                    return list(NOOP)
                v["i"] += 1
                return list(NOOP)
            return self._vein_pending_or_done(observation, "邻格核完，这窝没更多矿")

        # ---- 3 · 前移到刚挖出的空腔中央，对准并破坏找到的那块 ----
        if v["stage"] == "APPROACH":
            ox, oy, oz = v["target"]
            if (cx, cz) != (ox, oz):
                act = self._tun_face(observation, self._tun_yaw_of(v["u"]), 0.0)
                if act is not None:
                    return act
                v["moves"] += 1
                if v["moves"] > 80:
                    return self._vein_pending_or_done(observation, "前移超时")
                return list(FORWARD)
            # 已经在空腔这一列里了：最多再横向微调 12 步，不收敛就直接干活
            if v.get("ctr", 0) < 12:
                move = self._tun_center_move(observation, ox + 0.5, oz + 0.5)
                if move is not None:
                    v["ctr"] = v.get("ctr", 0) + 1
                    return move
            nx, ny, nz = v["next"]
            dx, dz = nx - ox, nz - oz
            if dx:
                u = (1 if dx > 0 else -1, 0)
            elif dz:
                u = (0, 1 if dz > 0 else -1)
            else:
                u = tuple(self.tun_hdir)
            v["target"], v["u"], v["rule"] = (nx, ny, nz), u, "FRONT"
            v["stage"], v["aim"], v["moves"] = "MINE", 0, 0
            # [我] 2026-12-05 定（1）：换了一块矿 → 反推站位作废，下一拍重新算
            self._vein_reset_stand(v)
            print(f"[VEIN] step={self.step} 已进空腔 ({ox},{oz}) 中心 → 下一块 {v['target']}"
                  f" u={u}（后续一律正面规则）", flush=True)
            return list(NOOP)

        return self._vein_done("状态异常")

    # ---------- ⑦-收尾：背包实得够数 → 停挖 → 在矿格放熔炉（[我] 2026-11-17）----------
    def _vein_cap_ready(self, observation):
        """收尾判据只看背包：实得 iron_ore ≥ VEIN_NEED。

        [我] 2026-11-17 明确：不要求「连续挖到 3 块」，背包到 3 块就行；
        背包到 3 块时，就把「最后打掉的那块矿」当成第三块，后面的逻辑完全一样。
        """
        # [我] 2026-12-05 定：**背包实得够 3 块就收尾** —— 不再要求"已经有最后打掉的那块矿
        #   的坐标记录"（那是实现细节，不该当判据）。
        if self.vein_cap_failed or self.furnace_ready:
            return False
        return self.inv_counts(observation).get("iron_ore", 0) >= self.VEIN_NEED

    def _vein_enter_cap(self, observation, cell):
        """建收尾状态：目标格 = 最后打掉的那块矿的坐标（熔炉放这里）。

        [我] 2026-12-03：**矿在脚下方那一层时，熔炉要往上放一格**。
        熔炉落在脚下方（y0−1）时，头部到方块中心差 2.12 格 > 环境允许的 1.86 格，
        永远识别不了（`game-reference` §12 已算过；真机 world-ff0jtcjo 步 6858 就是这么失败的）。
        改放到矿格正上方那格（= 人脚同层），既看得见也够得着。
        """
        px, py, pz = observation["position"]
        y0 = int(math.floor(py))
        if cell is None:
            # 没有"最后一块矿"的记录（背包已够）→ 就用"人脚同层、正前方那一格"放熔炉
            _yaw = float(observation["orientation"].get("yaw", 0.0))
            _fx, _fz = front_cell((px, py, pz), _yaw)
            cell = (_fx, y0, _fz)
            print(f"[VEIN] step={self.step} 背包已够但没记下最后一块矿 → "
                  f"熔炉改放正前方脚层 {cell}", flush=True)
        if cell[1] < y0:
            print(f"[VEIN] step={self.step} 最后一块矿在脚下方 ({cell}) → 熔炉改放它上方"
                  f" {(cell[0], cell[1] + 1, cell[2])}（脚下方那格环境认不出）", flush=True)
            cell = (cell[0], cell[1] + 1, cell[2])
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        ox, oy, oz = cell
        dx, dz = ox - cx, oz - cz
        if dx == 0 and dz == 0:
            u = tuple(self.tun_hdir)
        elif abs(dx) >= abs(dz):
            u = (1 if dx > 0 else -1, 0)
        else:
            u = (0, 1 if dz > 0 else -1)
        n_ore = self.inv_counts(observation).get("iron_ore", 0)
        self.vein = {"stage": "CAP", "cap_cell": tuple(cell), "u": tuple(u),
                     "rule": "FRONT", "target": tuple(cell), "i": 0, "aim": 0,
                     "cands": [], "next": None, "moves": 0, "pending": [],
                     "cap": True, "face_i": 0, "place_pending": False,
                     "back": 0, "ctr": 0}
        print(f"[VEIN] step={self.step} 背包实得 {n_ore} 块铁矿石 → 停挖收尾："
              f"在矿格 {cell} 放熔炉", flush=True)
        return True

    def _furnace_faces(self, v, y0):
        """熔炉要落进矿格，只能瞄「相邻实心块的某个面」（[我] 2026-11-17 定）。

        - 侧面：背面（沿进入方向再远一格）/ 左 / 右 —— 先试侧面；
        - 矿格在下层（脚层或更低）→ 补「正下方地面」的顶面；
        - 矿格在上层（头层）→ 补「正上方天花板」的底面。
        """
        ox, oy, oz = v["cap_cell"]
        ux, uz = v["u"]
        faces = [(ox + ux, oy, oz + uz),      # 背面
                 (ox + uz, oy, oz - ux),      # 左
                 (ox - uz, oy, oz + ux)]      # 右
        if oy > y0:
            faces.append((ox, oy + 1, oz))    # 上层矿 → 天花板底面
        else:
            faces.append((ox, oy - 1, oz))    # 下层矿 → 地面顶面
        return faces

    def _vein_cap_step(self, observation, v):
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        cur = (int(cur[0]), int(cur[1]), int(cur[2])) if cur[0] is not None \
            else (None, None, None)
        px, py, pz = observation["position"]
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        y0 = int(math.floor(py))
        t = v["cap_cell"]

        # ---- 放置是否生效：一律看「熔炉从背包消失」----
        if v.get("place_pending"):
            v["place_pending"] = False
            if self.slot_of(observation, "furnace") is None:
                print(f"[VEIN] step={self.step} 熔炉已放下（背包已无熔炉）→ 核对落点",
                      flush=True)
                v["stage"], v["aim"] = "CAP_VERIFY", 0
                return list(NOOP)
            v["face_i"] += 1
            v["aim"] = 0
            print(f"[VEIN] step={self.step} 放置没生效（熔炉还在背包）→ 换下一个面",
                  flush=True)

        # ---- 1 · 收尾站位 ----
        # 例外（[我] 2026-11-18）：最后一块矿在「地板层/脚下层」（t[1] < 脚底那一层）→
        # 熔炉不能放矿格（会凹进地板下，高度差 2.12 > 5·sin21.9°=1.86，环境永远认不出），
        # 改走 CAP_LOW：居中 → 平视 → 对齐轴 → 破坏面前那格 → 把熔炉放进去。
        if v["stage"] == "CAP":
            if t[1] < y0:
                print(f"[VEIN] step={self.step} 最后一块矿在地板层 {t} → 熔炉改放"
                      f"「面前的格」（不塞进矿格）", flush=True)
                self.smelt_skip_preplace = True     # 例外路径：熔完再在原格放工作台
                v["stage"], v["aim"] = "CAP_LOW", 0
                return list(NOOP)

            # ---- 原设计：走进矿格捡掉落物 → 退到 (目标列 − u) → 再放 ----
            tx, tz = t[0], t[2]
            ux, uz = v["u"]
            # ① 走进矿格那一列，把掉落物吃掉
            if not v.get("picked"):
                if (cx, cz) == (tx, tz):
                    v["picked"] = True
                    print(f"[VEIN] step={self.step} 已进矿格 ({tx},{tz}) 捡掉落物"
                          f"（背包铁矿 {self.inv_counts(observation).get('iron_ore', 0)}）",
                          flush=True)
                elif v.get("pick_n", 0) < 40:
                    v["pick_n"] = v.get("pick_n", 0) + 1
                    act = self._walk_to_xz(observation, tx + 0.5, tz + 0.5)
                    if act is not None:
                        return act
                    v["picked"] = True
                else:
                    print(f"[VEIN] step={self.step} 走不进矿格 → 直接退出来放", flush=True)
                    v["picked"] = True
            # ② 退到 (目标列 − u) 那一列的中心：站位规范化
            # [我] 2026-12-03：人如果**正站在矿格里**，直接后退几步退出去 ——
            # 1 格宽矿道里按列中心横移经常走不动（world-wn44hmx4 步 3269：
            # 人在目标格、四个面都放不下熔炉，因为熔炉有碰撞箱、那格被自己占着）。
            if (cx, cz) == (tx, tz) and v.get("exit_back", 0) < 8:
                v["exit_back"] = v.get("exit_back", 0) + 1
                return [2, 0, 0, 12, 12, 0, 0, 0]        # 后退（沿当前朝向的反方向）
            wx, wz = tx - ux, tz - uz
            if (cx, cz) != (wx, wz):
                if v["back"] < 40:
                    v["back"] += 1
                    act = self._walk_to_xz(observation, wx + 0.5, wz + 0.5)
                    if act is not None:
                        if v["back"] % 6 == 0:
                            print(f"[VEIN] step={self.step} 退到规范站位 "
                                  f"({wx},{wz}) 第 {v['back']} 步", flush=True)
                            return [act[0], act[1], 1, act[3], act[4], 0, 0, 0]
                        return act
                print(f"[VEIN] step={self.step} 站位规范化：人在 ({cx},{cz})、"
                      f"目标格 ({tx},{tz})、u={v['u']} → 放熔炉", flush=True)
            v["stage"], v["aim"] = "CAP_PLACE", 0
            return list(NOOP)

        # ---- 1x · 例外收尾：居中 → 平视 → 对齐轴 → 破坏面前的格 → 放熔炉 ----
        if v["stage"] == "CAP_LOW":
            if v.get("cap_ctr", 0) < 12:
                move = self._tun_center_move(observation, cx + 0.5, cz + 0.5)
                if move is not None:
                    v["cap_ctr"] = v.get("cap_ctr", 0) + 1
                    return move
            yaw_now = observation["orientation"]["yaw"]
            snap = (round(yaw_now / 90.0) * 90.0) % 360
            act = self._tun_face(observation, snap, 0.0)
            if act is not None:
                return act
            dx, dz = self.tun_hdir
            front = (cx + dx, y0 + 1, cz + dz)
            yb, pb = EnvPerception.aim_at(observation, *front)
            if (yb != 0 or pb != 12) and v["aim"] < 12:
                v["aim"] += 1
                return self.aim(yb, pb)
            v["aim"] = 0
            if cur == front and name not in (None, "lava", "water") and name not in NO_HIT:
                v["cap_mine"] = v.get("cap_mine", 0) + 1
                if v["cap_mine"] > 200:
                    return self._vein_done("面前那格打不掉")
                return [0, 0, 0, 12, 12, 3, 0, 0]
            if v.get("cap_mine"):
                print(f"[VEIN] step={self.step} 面前那格已挖开（{v['cap_mine']} 步）"
                      f" → 把熔炉放进去 {front}", flush=True)
                v["cap_cell"] = front
                v["stage"], v["aim"], v["face_i"] = "CAP_PLACE", 0, 0
                return list(NOOP)
            return list(NOOP)

        # ---- 1b · 兜底：退不出空腔 → 居中 + 平视 + 破坏正前方那一格 → 熔炉放进那格 ----
        # （[我] 2026-11-17 定的方案：不依赖「跳得出去」这个前提）
        if v["stage"] == "CAP_NICHE":
            return self._vein_cap_niche(observation, v, cur, name, cx, cz)

        # ---- 2 · 逐个面试着把熔炉放进矿格 ----
        if v["stage"] == "CAP_PLACE":
            slot = self.slot_of(observation, "furnace")
            if slot is None:
                self.vein_cap_failed = True
                return self._vein_done("背包里没有熔炉，无法放置")
            # [我] 2026-12-03：**目标格不能是自己站的那两格**（熔炉有碰撞箱，放进去必被拒）。
            # 原来这条约束只写在一套「通用放置」里（plan_place_target），
            # 熔炉这套走的是自己算面+法线，没经过它 → 约束没生效（world-wn44hmx4 步 3269）。
            if t in self.body_cells(observation):
                if v.get("exit_back", 0) >= 8:
                    # 退不出去（死角/一格深的口袋）→ 改走「面前挖一格、把熔炉放进去」那套
                    print(f"[VEIN] step={self.step} 目标格一直被自己占着且退不出去 → "
                          f"改走「面前挖一格再放熔炉」", flush=True)
                    self.smelt_skip_preplace = True
                    v["stage"], v["aim"] = "CAP_LOW", 0
                    return list(NOOP)
                print(f"[VEIN] step={self.step} 目标格 {t} 正被自己占着 → 先退出去再放",
                      flush=True)
                v["stage"] = "CAP"
                return list(NOOP)
            # [我] 2026-11-17：改用落点算法 —— 由「人→目标格」方向定面序，
            # 且必须算准「命中格 + 法线 == 目标格」才发动作（不再固定面序瞎赌）
            faces = [f for f, _n in self.place_face_order(observation, t)]
            while v["face_i"] < len(faces):
                f = faces[v["face_i"]]
                yb, pb = EnvPerception.aim_at(observation, *f)
                if (yb != 0 or pb != 12) and v["aim"] < 10:
                    v["aim"] += 1
                    return self.aim(yb, pb)
                v["aim"] = 0
                if cur != f or name in NOT_PLACE_ON or name in (None, "lava", "water"):
                    print(f"[VEIN] step={self.step} 面 {f} 不可用（准心={name}{cur}）"
                          f" → 换下一个面", flush=True)
                    v["face_i"] += 1
                    continue
                nrm = self.hit_face_normal(observation, f)
                land = None if nrm is None else (f[0] + nrm[0], f[1] + nrm[1],
                                                 f[2] + nrm[2])
                if land != t:
                    print(f"[VEIN] step={self.step} 面 {f}（法线 {nrm}）落点 {land} "
                          f"≠ 目标 {t} → 换下一个面", flush=True)
                    v["face_i"] += 1
                    continue
                v["place_pending"] = True
                print(f"[VEIN] step={self.step} 落点算法确认：瞄 {name}{f}（法线 {nrm}）"
                      f" → 熔炉必落 {t}", flush=True)
                return [0, 0, 0, 12, 12, 6, 0, int(slot)]
            print(f"[VEIN] step={self.step} 侧面/垂直面都放不下熔炉 → 记录后回矿道",
                  flush=True)
            self.vein_cap_failed = True       # 本局不再反复重试收尾
            return self._vein_done("熔炉放不下")

        # ---- 3 · 核对熔炉是不是真的落在矿格 ----
        t = v.get("verify_cell") or t
        yb, pb = EnvPerception.aim_at(observation, *t)
        if (yb != 0 or pb != 12) and v["aim"] < 8:
            v["aim"] += 1
            return self.aim(yb, pb)
        v["aim"] = 0
        ok = (cur == t and name == "furnace")
        print(f"[VEIN] step={self.step} 熔炉落点核对：准心={name}{cur} 期望={t} → "
              f"{'就在矿格' if ok else '不在矿格（放到了相邻格）'}", flush=True)
        self.furnace_ready = True     # 放好了就不再挖矿，等熔炼模块接手
        self.furnace_pos = tuple(t)   # 熔炼阶段要用它的坐标瞄准
        # [我] 2026-11-17：熔炉放好就**当场**开熔炼，别再让隧道把人带走
        # （上一局就是隧道继续挖了 2370 步，人到 26.7 格外，准心打不到熔炉）。
        self.vein = None
        self.tun_v2_stage = None
        self.smelt_stage, self.smelt_ok = "AIM", 0
        self.smelt_try, self.smelt_pending, self.smelt_steps = 0, False, 0
        self.phase = "SMELT"
        print(f"[VEIN] step={self.step} 熔炉已放置 → 立即转熔炼（原地不动）", flush=True)
        return list(NOOP)

    def _vein_cap_niche(self, observation, v, cur, name, cx, cz):
        """退不出空腔时的兜底（[我] 2026-11-17 定的方案）：

        身体在空腔里**居中** → **平视**朝原路方向 → **破坏正前方那一格** →
        把熔炉**放进刚挖出来的那一格** → 核对。不依赖「跳得出去」这个前提。
        """
        ox, oy, oz = v["cap_cell"]
        ux, uz = v["u"]
        out_yaw = self._tun_yaw_of((-ux, -uz))

        # 放置是否生效：仍然看「熔炉从背包消失」
        if v.get("place_pending"):
            v["place_pending"] = False
            if self.slot_of(observation, "furnace") is None:
                print(f"[VEIN] step={self.step} 兜底：熔炉已放下（背包已无熔炉）→ 核对落点",
                      flush=True)
                v["stage"], v["aim"] = "CAP_VERIFY", 0
                return list(NOOP)
            print(f"[VEIN] step={self.step} 兜底：放置没生效 → 换下一个面", flush=True)
            v["n_face_i"] = v.get("n_face_i", 0) + 1
            v["aim"] = 0

        # ① 居中
        if v["ctr"] < 12:
            move = self._tun_center_move(observation, ox + 0.5, oz + 0.5)
            if move is not None:
                v["ctr"] += 1
                return move
        # ② 摆正朝向 + 平视
        act = self._tun_face(observation, out_yaw, 0.0)
        if act is not None:
            return act
        # ③ 破坏正前方那一格（用准心实测的坐标，不按位次猜）
        n = v.get("niche")
        if n is None:
            if cur[0] is None or name in (None, "lava", "water", "bedrock"):
                print(f"[VEIN] step={self.step} 兜底：正前方没有可破坏的方块"
                      f"（准心={name}{cur}）→ 改回常规放置", flush=True)
                v["stage"], v["aim"] = "CAP_PLACE", 0
                return list(NOOP)
            v["niche"], n = cur, cur
            print(f"[VEIN] step={self.step} 兜底：正前方那一格 = {name}{n} → 破坏它",
                  flush=True)
        if cur == n:
            v["n_mine"] += 1
            if v["n_mine"] > 120:
                print(f"[VEIN] step={self.step} 兜底：这一格打不掉 → 改回常规放置",
                      flush=True)
                v["stage"], v["aim"] = "CAP_PLACE", 0
                return list(NOOP)
            return [0, 0, 0, 12, 12, 3, 0, 0]
        print(f"[VEIN] step={self.step} 兜底：{n} 已破 → 把熔炉放进这一格", flush=True)
        v["verify_cell"] = n

        # ④ 放置：瞄相邻实心块的面，让熔炉落进 n（再远一格 / 下方 / 上方）
        slot = self.slot_of(observation, "furnace")
        if slot is None:
            self.vein_cap_failed = True
            return self._vein_done("背包里没有熔炉，无法放置")
        # ④ 放置：统一走落点算法（由「人→目标格」定面序 + 法线校验落点）
        faces = [f for f, _nn in self.place_face_order(observation, n)]
        i = v.get("n_face_i", 0)
        while i < len(faces):
            f = faces[i]
            yb, pb = EnvPerception.aim_at(observation, *f)
            if (yb != 0 or pb != 12) and v["aim"] < 10:
                v["aim"] += 1
                return self.aim(yb, pb)
            v["aim"] = 0
            if cur != f or name in NOT_PLACE_ON or name in (None, "lava", "water"):
                print(f"[VEIN] step={self.step} 兜底面 {f} 不可用（准心={name}{cur}）"
                      f" → 换下一个", flush=True)
                i += 1
                v["n_face_i"] = i
                continue
            nrm = self.hit_face_normal(observation, f)
            land = None if nrm is None else (f[0] + nrm[0], f[1] + nrm[1],
                                             f[2] + nrm[2])
            if land != n:
                print(f"[VEIN] step={self.step} 兜底面 {f}（法线 {nrm}）落点 {land} "
                      f"≠ 目标 {n} → 换下一个", flush=True)
                i += 1
                v["n_face_i"] = i
                continue
            v["place_pending"] = True
            print(f"[VEIN] step={self.step} 兜底落点确认：瞄 {name}{f}（法线 {nrm}）"
                  f" → 熔炉必落 {n}", flush=True)
            return [0, 0, 0, 12, 12, 6, 0, int(slot)]
        self.vein_cap_failed = True
        print(f"[VEIN] step={self.step} 兜底也放不下熔炉 → 记录后回矿道", flush=True)
        return self._vein_done("熔炉放不下")

    def _walk_to_xz(self, observation, tx, tz, tol=0.15):
        """朝世界坐标 (tx,tz) 走过去：先转到那个方向，再按前进键。到位返回 None。

        为什么不用 _tun_center_move：那个只会「左右横移」，当要移动的轴正好和
        朝向平行时，横移落到垂直轴上去 —— 实测会朝反方向走（world-rbp218_m 步 4365）。
        """
        px, _, pz = observation["position"]
        dx, dz = tx - px, tz - pz
        if abs(dx) <= tol and abs(dz) <= tol:
            return None
        want_yaw = math.degrees(math.atan2(-dx, dz)) % 360.0
        cur = observation["orientation"]
        dyaw = (want_yaw - cur["yaw"] + 540) % 360 - 180
        pb = self.pitch_action(observation, 0.0)          # 先平视
        if abs(dyaw) > 12:                                # 差得远：先转身
            yb = max(-12, min(12, int(round(dyaw / 15))))
            return [0, 0, 0, pb, 12 + yb, 0, 0, 0]
        if pb != 12:                                      # 朝向基本对，先把俯仰摆平
            return [0, 0, 0, pb, 12, 0, 0, 0]
        return [1, 0, 0, 12, 12, 0, 0, 0]                 # 前进

    def tunnel(self, observation):
        """平视 → 挖前方上格 A → 挖 A 下方 B → 验 B 下方 C 是否实心 →
        走进去 → 用**实际位移**定前进轴 → A_next = A + 方向 → 循环。
        流程按 [我] 2026-11-12 定的版本（含「验地板，悬空就换掘进方向」）。
        """
        hit = observation.get("crosshair_hit") or {}
        name, dist = hit.get("block_name"), hit.get("block_distance")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        if cur[0] is not None:
            cur = (int(cur[0]), int(cur[1]), int(cur[2]))
        px, py, pz = observation["position"]

        if self.tun_stage is None:
            self.tun_stage = "LEVEL"
            self.tun_block, self.tun_axis, self.tun_sign = None, None, 0
            self.tun_mine, self.tun_done_blocks, self.tun_no_ore = 0, 0, 0
            self.tun_steps, self.tun_entry = 0, None
            print(f"[TUN] step={self.step} 开始水平掘进 y={py:.2f} "
                  f"pos=({px:.2f},{pz:.2f}) 手持={self.equipped_name(observation)}", flush=True)

        self.tun_steps += 1
        if self.tun_steps > TUN_MAX_STEPS:
            print(f"[TUN] step={self.step} 矿道步数上限 {TUN_MAX_STEPS} → 停手", flush=True)
            self.tun_stage = None
            self.mark_dig_failed()
            return list(NOOP)

        act_equip = self.ensure_pickaxe(observation)
        if act_equip is not None:
            return act_equip

        # ---- 0 · 平视 + 定矿道列（按坐标，不靠准心猜）----
        # 顺序按 [我] 2026-11-12 指出的正确做法：
        #   ① 先定「要占的那一列」（身体中心所在的列）
        #   ② 再把这一列的头高/脚高两格挖开
        #   ③ 然后横移进这一列（此时已是空气，不会被挡）
        #   ④ 摆正朝向，按坐标一格一格前进
        if self.tun_stage == "LEVEL":
            pb = self.pitch_action(observation, 0)
            if pb != 12:
                return [0, 0, 0, pb, 12, 0, 0, 0]
            yaw = math.radians(observation["orientation"]["yaw"])
            if abs(-math.sin(yaw)) > abs(math.cos(yaw)):
                travel = 0
                tdir = 1 if -math.sin(yaw) > 0 else -1
            else:
                travel = 1
                tdir = 1 if math.cos(yaw) > 0 else -1
            perp = 1 - travel
            pcoord = px if perp == 0 else pz
            tcoord = px if travel == 0 else pz
            self.tun_axis, self.tun_sign = travel, tdir
            self.tun_perp_col = int(math.floor(pcoord))      # 身体中心所在的那一列
            self.tun_cx = self.tun_perp_col + 0.5            # 该列的轴心坐标
            a = [0, 0, 0]
            a[perp] = self.tun_perp_col
            a[travel] = int(math.floor(tcoord)) + tdir
            a[1] = int(math.floor(py))                       # 头高那格
            self.tun_block, self.tun_mine = tuple(a), 0
            print(f"[TUN] step={self.step} 矿道列 {'x' if perp == 0 else 'z'}="
                  f"{self.tun_perp_col}（身体中心列）前进轴="
                  f"{'x' if travel == 0 else 'z'} 方向{tdir:+d} 首格={self.tun_block}",
                  flush=True)
            self.tun_stage = "AIM_A"
            return list(NOOP)

        # ---- 1 · 选定上格 A 并对准 ----
        if self.tun_stage == "AIM_A":
            if self.tun_block is None:                 # 第一格：准心实拍
                if name is None or name in NO_HIT or cur[0] is None:
                    return list(FORWARD)               # 前方空着 → 挪半步再读
                self.tun_block, self.tun_mine = cur, 0
                print(f"[TUN] step={self.step} 上格 A={self.tun_block}（准心实拍）", flush=True)
                return [0, 0, 0, 12, 12, 3, 0, 0]
            yb, pb = EnvPerception.aim_at(observation, *self.tun_block)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            if cur[0] is None or name in NO_HIT:        # A 已经没了
                self.tun_stage = "AIM_B"
                return list(NOOP)
            if cur != self.tun_block:                   # 挡路的别的方块 → 先挖掉
                print(f"[TUN] step={self.step} 挡路块 {name}{cur} → 先挖", flush=True)
                self.tun_block, self.tun_mine = cur, 0
                return [0, 0, 0, 12, 12, 3, 0, 0]
            self.tun_mine = 0
            self.tun_stage = "MINE_A"
            return [0, 0, 0, 12, 12, 3, 0, 0]

        if self.tun_stage == "MINE_A":
            if cur == self.tun_block and self.tun_mine < TUN_MINE_MAX:
                self.tun_mine += 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            if self.tun_mine >= TUN_MINE_MAX:
                print(f"[TUN] step={self.step} 上格打了 {self.tun_mine} 步没破 → 停手", flush=True)
                self.tun_stage = None
                self.mark_dig_failed()
                return list(NOOP)
            self.tun_stage = "AIM_B"
            return list(NOOP)

        # ---- 2 · 挖 A 正下方那格 B ----
        if self.tun_stage == "AIM_B":
            self.tun_lower = (self.tun_block[0], self.tun_block[1] - 1, self.tun_block[2])
            yb, pb = EnvPerception.aim_at(observation, *self.tun_lower)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            if cur[0] is None or name in NO_HIT:
                self.tun_stage = "FLOOR"
                return list(NOOP)
            if cur != self.tun_lower:
                self.tun_lower = cur
            self.tun_mine = 0
            self.tun_stage = "MINE_B"
            return [0, 0, 0, 12, 12, 3, 0, 0]

        if self.tun_stage == "MINE_B":
            if cur == self.tun_lower and self.tun_mine < TUN_MINE_MAX:
                self.tun_mine += 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            if self.tun_mine >= TUN_MINE_MAX:
                print(f"[TUN] step={self.step} 下格打了 {self.tun_mine} 步没破 → 停手", flush=True)
                self.tun_stage = None
                self.mark_dig_failed()
                return list(NOOP)
            self.tun_stage = "CENTER"
            return list(NOOP)

        # ---- 3 · 验地板：必须「命中的就是下格正下方那一格」，否则视为有空洞 ----
        # 不是判「方块名像不像实心」，而是核对坐标：准心命中的 traced_block 必须 == C。
        # 命中别的格子或什么都没命中 → 前方脚下可能是空的 → 换方向，绝不走进去。
        if self.tun_stage == "FLOOR":
            c = (self.tun_lower[0], self.tun_lower[1] - 1, self.tun_lower[2])
            yb, pb = EnvPerception.aim_at(observation, *c)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            if cur != c or name is None or name in NO_HIT or name in ("lava", "water"):
                print(f"[TUN] step={self.step} 地板核对失败：准心={name}{cur} 期望={c}"
                      f" → 前方有空洞/液体，换掘进方向", flush=True)
                self.tun_stage = "TURN"
                return list(NOOP)
            print(f"[TUN] step={self.step} 地板核对通过 {name}{c} 实心 → 平视走进去", flush=True)
            self.tun_entry = (px, pz)
            # 进去前顺手扫两侧壁（只转头读，固定 5 步）
            self.tun_scan_i, self.tun_scan_seen = 0, []
            self.tun_stage = "SCAN"
            return list(NOOP)

        # ---- 3.5 · 扫一眼侧壁：只转头读，不做精确对准 ----
        # 侧壁在正侧方 1 格处，用 aim_at 精瞄会被 15° 量化卡住（不收敛）；
        # 改成「右转 90° 读 → 反向 180° 读 → 转回」，固定 5 步，确定性。
        if self.tun_stage == "SCAN":
            if self.tun_scan_i == 0:
                self.tun_scan_i = 1
                return self.turn(6)                      # 右转 90°
            if self.tun_scan_i == 1:
                self.tun_scan_seen.append((name, cur))
                self.tun_scan_i = 2
                return self.turn(-12)                    # 反向 180°
            if self.tun_scan_i == 2:
                self.tun_scan_seen.append((name, cur))
                self.tun_scan_i = 3
                return self.turn(6)                      # 转回前方
            if self.tun_scan_i == 3:
                ore = [c for n, c in self.tun_scan_seen if n == "iron_ore" and c[0] is not None]
                if ore:
                    self.tun_ore, self.tun_mine = ore[0], 0
                    print(f"[TUN] step={self.step} 侧壁发现铁矿 {self.tun_ore} → 挖它", flush=True)
                    self.tun_stage = "ORE_AIM"
                    return list(NOOP)
                self.tun_scan_i = 0
                self.tun_scan_seen = []
                self.tun_stage = "ADVANCE"
                return list(NOOP)

        # 对准侧壁上的铁矿（只在这里允许收敛，最多 8 步）
        if self.tun_stage == "ORE_AIM":
            self.tun_ore_try += 1
            yb, pb = EnvPerception.aim_at(observation, *self.tun_ore)
            if (yb != 0 or pb != 12) and self.tun_ore_try <= 8:
                return self.aim(yb, pb)
            if cur == self.tun_ore:
                self.tun_mine = 0
                self.tun_stage = "MINE_ORE"
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[TUN] step={self.step} 侧壁铁矿对不准（准心={name}{cur}）→ 放弃这一块",
                  flush=True)
            self.tun_ore_try, self.tun_scan_i, self.tun_scan_seen = 0, 0, []
            self.tun_stage = "ADVANCE"
            return list(NOOP)

        if self.tun_stage == "MINE_ORE":
            if cur == self.tun_ore and self.tun_mine < TUN_MINE_MAX:
                self.tun_mine += 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[TUN] step={self.step} 铁矿 {self.tun_ore} 已破（{self.tun_mine} 步）→ 继续扫",
                  flush=True)
            self.tun_stage = "SCAN"
            return list(NOOP)

        # ---- 4 · 平视走进去（先把自己居中到矿道这一列，否则会卡在侧壁）----
        if self.tun_stage == "ADVANCE":
            pb = self.pitch_action(observation, 0)
            if pb != 12:
                return [0, 0, 0, pb, 12, 0, 0, 0]
            # 1 格宽矿道：身体（0.6 宽）必须整块落在这列里，
            # 也就是离最近方块边界 ≥ 0.30；否则走一步就撞侧壁（实测卡 5000+ 步）
        # ---- 3.8 · 横移进入矿道列（这一列的头脚两格刚被挖开，此时才挪得动）----
        if self.tun_stage == "CENTER":
            pb = self.pitch_action(observation, 0)
            if pb != 12:
                return [0, 0, 0, pb, 12, 0, 0, 0]
            perp = 1 - self.tun_axis
            pcoord = px if perp == 0 else pz
            gap = pcoord - self.tun_cx
            if abs(gap) > 0.12 and self.tun_center_try < 12:
                self.tun_center_try += 1
                if self.tun_center_try == 1:
                    print(f"[TUN] step={self.step} 横移进矿道列"
                          f"（{'x' if perp == 0 else 'z'} 偏 {gap:+.2f} → 目标 {self.tun_cx:.1f}）",
                          flush=True)
                return self.pair_strafe(observation, perp, gap)
            self.tun_center_try = 0
            self.tun_stage = "FLOOR"        # 站进这一列之后再验地板
            return list(NOOP)

        # ---- 4 · 平视走进去（按坐标判断是否到位）----
        if self.tun_stage == "ADVANCE":
            # 走过去之前：如果准心 1.2 米内就有实体挡着（矿道内无法横移绕行），先挖掉它
            if (name is not None and name not in NO_HIT and (dist or 99) <= 1.2
                    and self.tun_clear_n < 4):
                self.tun_clear, self.tun_clear_n = cur, self.tun_clear_n + 1
                print(f"[TUN] step={self.step} 前方被 {name}@{dist:.2f}{cur} 挡住 → 先挖",
                      flush=True)
                self.tun_stage = "CLEAR_TUN"
                self.tun_mine = 0
                return [0, 0, 0, 12, 12, 3, 0, 0]
            if (int(math.floor(px)), int(math.floor(pz))) != (self.tun_block[0], self.tun_block[2]):
                return list(FORWARD)
            if self.tun_axis is None:
                dx, dz = px - self.tun_entry[0], pz - self.tun_entry[1]
                if abs(dx) < 0.05 and abs(dz) < 0.05:
                    print(f"[TUN] step={self.step} 走进去却没有实际位移 → 停手", flush=True)
                    self.tun_stage = None
                    self.mark_dig_failed()
                    return list(NOOP)
                if abs(dx) > abs(dz):
                    self.tun_axis, self.tun_sign = 0, (1 if dx > 0 else -1)
                else:
                    self.tun_axis, self.tun_sign = 1, (1 if dz > 0 else -1)
                print(f"[TUN] step={self.step} 前进轴="
                      f"{'x' if self.tun_axis == 0 else 'z'} 方向{self.tun_sign:+d}"
                      f"（实测 dx={dx:+.2f} dz={dz:+.2f}）", flush=True)
            nxt = list(self.tun_block)
            nxt[0 if self.tun_axis == 0 else 2] += self.tun_sign
            self.tun_block, self.tun_mine = tuple(nxt), 0
            self.tun_done_blocks += 1
            self.tun_clear_n = 0        # 新一格，挡路块计数重置
            self.tun_no_ore += 1
            if self.tun_no_ore > TUN_NO_ORE_MAX:
                print(f"[TUN] step={self.step} 连续 {self.tun_no_ore} 格没矿 → 换方向", flush=True)
                self.tun_stage = "TURN"
                return list(NOOP)
            self.tun_stage = "AIM_A"
            return list(NOOP)

        # ---- 4.5 · 清掉挡在矿道里的实体（1 格宽坑道不能横移绕行）----
        if self.tun_stage == "CLEAR_TUN":
            if cur == self.tun_clear and self.tun_mine < TUN_MINE_MAX:
                self.tun_mine += 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[TUN] step={self.step} 挡路块 {self.tun_clear} 已清（{self.tun_mine} 步）→ 继续走",
                  flush=True)
            self.tun_clear, self.tun_mine = None, 0
            self.tun_stage = "ADVANCE"
            return list(NOOP)

        # ---- 5 · 换掘进方向 ----
        if self.tun_stage == "TURN":
            if self.tun_axis is not None:
                self.tun_dead.add((self.tun_axis, self.tun_sign))
            self.tun_turns += 1
            if self.tun_turns > 4:
                print(f"[TUN] step={self.step} 换向 {self.tun_turns - 1} 次仍无路 → 停手", flush=True)
                self.tun_stage = None
                self.mark_dig_failed()
                return list(NOOP)
            print(f"[TUN] step={self.step} 换掘进方向（第 {self.tun_turns} 次，右转 90°）",
                  flush=True)
            self.tun_axis, self.tun_sign = None, 0
            self.tun_block, self.tun_no_ore, self.tun_entry = None, 0, None
            self.tun_stage = "LEVEL"
            return self.turn(6)

        print(f"[TUN] step={self.step} 未知子状态 {self.tun_stage} → 重开", flush=True)
        self.tun_stage = None
        return list(NOOP)

    def tunnel_scan_targets(self, blk):
        """顺手要看的几格：左右壁（头高、脚高各一格）+ 地板。

        只花「转头 + 读数」的步数，不挖 —— 同样步数能检查 5 格而不是 2 格。
        """
        side = 1 - (self.tun_axis if self.tun_axis is not None else 0)
        targets = []
        for d in (1, -1):
            for dy in (0, -1):
                t = list(blk)
                t[side] += d
                t[1] += dy
                targets.append(tuple(t))
        targets.append((blk[0], blk[1] - 2, blk[2]))     # 地板（下格的正下方）
        return targets

    def iron_wait(self, observation):
        """已降到目标深度 y=PAIR_TARGET_Y。水平矿道（模块⑥）还没实现，
        这里只做占位并定期打日志 —— 绝不静默空转。"""
        self.iron_wait_n += 1
        if self.iron_wait_n % 50 == 1:
            py = observation["position"][1]
            ch = observation.get("crosshair_hit") or {}
            print(f"[IRON] step={self.step} 已在目标深度 y={py:.2f}"
                  f"（准心={ch.get('block_name')}）；水平矿道模块⑥未实现，原地等待",
                  flush=True)
        return list(NOOP)

    def mark_dig_failed(self):
        """挖矿停手：记步号并计数。隔 DIG_RETRY_STEPS 步会允许重试，
        不再像以前那样一局永久放弃（否则剩下的步数全在空转）。"""
        self.dig_failed = True
        self.dig_fail_at = self.step
        self.dig_retries += 1
        self.phase = "S0"
        print(f"[DIG] step={self.step} 挖矿停手（第 {self.dig_retries} 次），"
              f"{DIG_RETRY_STEPS} 步后允许重试（上限 {DIG_MAX_RETRIES} 次）", flush=True)

    def auto_phase(self, observation):
        """v3.3 迷你规划层：按背包决定该合成、该下挖、还是该回去找目标。

        返回 "CRAFT" / "PAIR" / "WIDEN" / None（None = 交给原来的搜索状态机）。
        挖矿主路径 = PAIR（两格交界下挖法）；dig_vertical / dig_alt 存档保留，不删。
        """
        inv = self.inv_counts(observation)
        # 「有没有合格镐子」：石镐/铁镐同样能干木镐的活，别因为没木镐就去重做一把
        wood_pick = (inv.get("wooden_pickaxe", 0) >= 1
                     or inv.get("stone_pickaxe", 0) >= 1
                     or inv.get("iron_pickaxe", 0) >= 1)
        logs = self.log_count(observation)

        # 木镐之前：攒够原木就去合成
        if not wood_pick:
            if logs < NEED_LOGS and inv.get("planks", 0) < 4:
                return None
            # 木镐是 3x1+2x1 的配方，必须用工作台；放置统一走已验证的 TABLE 事务
            # （旧的地表放置路径会把工作台放到环境不认可的位置：准心能看到它，
            #   但 craftable 里始终没有 3x3 物品，craft[219] 连发几十次全失败）
            if not self.placed_table and inv.get("crafting_table", 0) >= 1 \
                    and not self._tbl_gave_up():
                if self.tbl_stage is None:
                    self.tbl_stage = "ALIGN"
                return "TABLE"
            return "CRAFT"

        # [我] 2026-12-03：台子还立在地上，就必须**先拆回**再决定去挖还是去合。
        # 这条必须排在「去挖」之前 —— 原来排在后面，一旦进了 PAIR 就把 placed_table
        # 清成 False，need_teardown 再也没人执行，台子就永久留在世界里（world-70f3iopn）。
        if self.placed_table and self.need_teardown and not self.table_needed(observation):
            if self.tbl_stage is None:
                self.tbl_stage = "BREAK"
            return "TABLE"

        # 木镐之后：圆石不够就去挖，够了就去合成石镐 / 熔炉
        # 挖矿停手不再是永久放弃：隔 DIG_RETRY_STEPS 步、且未超重试上限时，允许再挖
        can_dig = (not self.dig_failed) or (
            self.dig_fail_at is not None
            and self.step - self.dig_fail_at >= DIG_RETRY_STEPS
            and self.dig_retries < DIG_MAX_RETRIES)
        need = self.cobble_need(observation)
        cob = inv.get("cobblestone", 0)
        # [我] 2026-11-25 定：这条只在「还没降到目标层」时成立。
        # 到层以后缺圆石要靠挖矿道顺带攒，不许再为了凑圆石往更深处挖
        # （原来到 y=52 之后仍被这条拖住继续深挖，且永远进不了补合成）。
        if need > 0 and cob < need and can_dig and not self.iron_done:
            if self.dig_failed:
                self.dig_failed = False        # 到达重试窗口 → 重新允许挖
                self.dig_probe = 0             # 让 dig_pair 从 ALIGN 重新开局，不继承上次的残状态
                print(f"[DIG] step={self.step} 重试挖矿（第 {self.dig_retries + 1} 轮）",
                      flush=True)
            return "PAIR"
        # 圆石够了但石镐/熔炉还没出来：3x3 合成必须先有工作台（木镐同理）。
        if self.table_needed(observation):
            if (not self.placed_table and inv.get("crafting_table", 0) >= 1
                    and not self._tbl_gave_up()):
                if self.tbl_stage is None:
                    self.tbl_stage = "ALIGN"
                return "TABLE"
            return "CRAFT"
        # 铁器档（2026-11-12 新增 ⑤⑥）：
        #   已到目标深度 → 开水平矿道挖铁；还没到深度 → 继续用 PAIR 往下挖
        if inv.get("iron_ore", 0) < IRON_NEED and self.iron_done:
            return "TUNNEL"
        if (inv.get("stone_pickaxe", 0) >= 1
                and inv.get("iron_ore", 0) < IRON_NEED
                and self.cobble_need(observation) == 0
                and not self.iron_done
                and can_dig):
            if self.dig_failed:
                self.dig_failed = False
                self.dig_probe = 0
            return "PAIR"

        # ⑦后半 · 熔炼 → 铁锭 → 铁镐（[我] 2026-11-17）：熔炉已放好就交棒给 SMELT
        if (self.furnace_pos is not None and inv.get("iron_pickaxe", 0) < 1
                and self.smelt_stage != "DONE"):
            return "SMELT"

        return "CRAFT"

    def table_needed(self, observation):
        """还「真的需要」3x3 工作台吗？木镐也是 3x3 配方（3 木板 + 2 木棍）。

        用户定死：工作台所有情况下都是「合成完就破坏回收」——
        所以这个判据为 False 时，已经放下的工作台必须拆掉。
        """
        inv = self.inv_counts(observation)
        cob = inv.get("cobblestone", 0)
        # 「有没有镐」要认所有镐：石镐/铁镐同样能干活。
        # 原来只认木镐 → 预设石镐的场景里这个判据永远为真 →
        # auto_phase 一直返回 CRAFT，铁器分支永远走不到（实测浪费 1370 步）。
        has_pick = (inv.get("wooden_pickaxe", 0) >= 1
                    or inv.get("stone_pickaxe", 0) >= 1
                    or inv.get("iron_pickaxe", 0) >= 1)
        return ((not has_pick)
                or (inv.get("stone_pickaxe", 0) < 1 and cob >= STONE_NEED)
                # [我] 2026-12-03：熔炉放进世界后背包就是 0，不能再用背包判「有没有熔炉」
                or (not self.has_furnace(observation) and cob >= FURNACE_NEED)
                # [我] 2026-11-18：第二把石镐也是 3x3 配方，必须把工作台算进来，
                # 否则 next_craft 想合第二把镐却没有台子 -> craft 连败、规划死循环
                # 判据用「累计获得」：累计已够 2 把就不再要求台子。
                or (self.picks_peak < STONE_PICKS_WANTED
                    and cob >= STONE_NEED))

    def next_craft(self, observation):
        """按依赖顺序决定下一个动作。返回 ("craft"|"place", 物品名) 或 None。

        v3.3 完整链条（不再依赖 craftable 字段，见 v3.1 的教训）：
          原木 → 木板 → 工作台 →(放置)→ 木棍 → 木镐
                              → 木棍 → 石镐(3 圆石)
                              → 熔炉(8 圆石)
        None 有两种含义：真的没事做（铁镐到手），或需要交给 DIG 去补圆石。
        """
        inv = self.inv_counts(observation)
        logs = self.log_count(observation)
        # 工作台是否「可用」，以环境给的 nearby_tools.table 为准（3x3 合成的前提）
        if (observation.get("nearby_tools") or {}).get("table"):
            self.placed_table = True
        planks = inv.get("planks", 0)
        sticks = inv.get("stick", 0)
        cob = inv.get("cobblestone", 0)
        # 石镐/铁镐也能干木镐的活 —— 预设了石镐时不要再去重做一把木镐
        # （2026-11-12：这里原来只认木镐，导致预设石镐的铁器场景回头合木镐、缺料后回砍树）
        wood_pick = (inv.get("wooden_pickaxe", 0) >= 1
                     or inv.get("stone_pickaxe", 0) >= 1
                     or inv.get("iron_pickaxe", 0) >= 1)
        stone_pick = inv.get("stone_pickaxe", 0) >= 1
        furnace = self.has_furnace(observation)    # 背包里有 or 已经放进世界里

        if self.craft_done(observation):
            return None                                    # 铁镐到手，收工

        # 放置是否成功，一律以「物品从背包消失」为准（用户定的一贯检测）。
        # 上一步发过放置动作 → 这一步核对；没消失就是放置失败，别当成功。
        if self.place_pending:
            self.place_pending = False
            if inv.get("crafting_table", 0) < self.tables_before:
                self.placed_table = True
            else:
                self.placed_table = False
                self.place_fail += 1
                # 放不下就把人往边上挪一步，把自己占的那格空出来再放（用户定的做法）
                self.place_strafe = 2
                print(f"[CRAFT] 放置失败（物品没消失，第 {self.place_fail} 次）→ 平移身体再试",
                      flush=True)

        # 1) 工作台：只有「真的还有 3x3 合成要做」时才需要它（木镐也要）。
        #    用完即拆，所以判据为 False 时不该再去放。
        if not self.placed_table and self.table_needed(observation) \
                and not self._tbl_gave_up():
            have = inv.get("crafting_table", 0)
            if self.tables_made < TABLES_WANTED and (logs > 0 or planks >= 4):
                if planks < 4:
                    return ("craft", "planks")
                return ("craft", "crafting_table")
            if have >= 1:
                return ("place", "crafting_table")
            return None

        # 2) 木镐
        if not wood_pick:
            if sticks < 2:
                if planks < 2:
                    return ("craft", "planks") if logs > 0 else None
                return ("craft", "stick")
            if planks < 3:
                return ("craft", "planks") if logs > 0 else None
            return ("craft", "wooden_pickaxe")

        # 2.5) 木棍不再预先囤货（[我] 2026-12-03 定：没有「备到 20 根」这个要求）。
        #      每个 3×3 配方自己在下面判「木棍够不够 2 根，不够就合一次」——
        #      一次合成是 2 板 → 4 棍，正好够两把镐，不会把留给熔炼的木板吃掉。

        # 3) 第一批 · 第 1 把石镐：石头一够 3 块就合（换掉木镐，挖石头快一倍多）
        #    [我] 2026-12-03：把「第 1 把石镐 + 熔炉」和「剩下的石镐」分成两批，
        #    熔炉不再排在第 7 把石镐之后（以前要 29 块才轮得到 → 熔炉永远不够料）。
        if inv.get("stone_pickaxe", 0) < 1:
            if sticks < 2:
                if planks < 2:
                    return ("craft", "planks") if logs > 0 else None
                return ("craft", "stick")
            if cob < STONE_NEED:
                return None
            return ("craft", "stone_pickaxe")

        # 4) 第一批 · 熔炉（8 圆石）
        if not furnace:
            if cob < FURNACE_NEED:
                return None
            return ("craft", "furnace")

        # 5) 第二批 · 剩下的石镐（第 2~7 把）：按「累计获得」判，磨坏一把不再补；
        #    但一把都不剩时必须能再合（否则没法干活）。
        if self.picks_peak < STONE_PICKS_WANTED or inv.get("stone_pickaxe", 0) < 1:
            if sticks < 2:
                if planks < 2:
                    return ("craft", "planks") if logs > 0 else None
                return ("craft", "stick")
            if cob < STONE_NEED:
                return None
            return ("craft", "stone_pickaxe")

        return None

    def craft(self, observation):
        """每步只发一个**一次性**动作（合成/放置），下一步读背包再决定。

        一次性动作绝不能跨步重复（会连做 20 次把材料烧光），
        所以这里用 craft_wait 冷却，冷却期间只发 NOOP。
        """
        if self.craft_wait > 0:
            self.craft_wait -= 1
            return list(NOOP)

        craftable = set(observation.get("craftable") or [])
        plan = self.next_craft(observation)
        if plan is None:
            # 什么都做不了：可能是合成刚生效还没反映到背包 —— 只等很短几次，绝不无限等。
            # （老版本在这里「还有原木就一直等」，实战里静默空转了 1758 步）
            if self.log_count(observation) > 0 and self.craft_none < 2:
                self.craft_none += 1
                self.craft_wait = 3
                print(f"[CRAFT] step={self.step} 配方暂时推不出来（背包还有原木）"
                      f"→ 再等 3 步重试（{self.craft_none}/2）", flush=True)
                return list(NOOP)
            self.craft_none = 0
            inv_now = self.inv_counts(observation)
            need_cob = self.cobble_need(observation)
            # [我] 2026-12-03：矿道里补合成做完 → 先把身后那张台子拆掉再回矿道，
            # 不许带着台子直接甩给 PAIR（既堵路，也违反"工作台一律回收"）。
            if self.tun_v2_stage is not None and self.placed_table and self.need_teardown:
                self.tbl_stage = "BREAK"
                self.phase = "TABLE"
                # 拆台段的计数器/步号每次重新进这一段时清零（含新增的硬预算步号）
                self.tt_brk_step, self.tt_aim_n = None, 0
                self.tt_wait, self.tt_nudge = 0, 0
                print(f"[TABLE2] step={self.step} 矿道补合成做完 → 先拆身后台子再回矿道",
                      flush=True)
                return list(NOOP)
            # [我] 2026-12-03：判据改成「圆石真的不够」才去挖。原来只看 need_cob > 0，
            # 圆石已经 42/11 了还强制回 PAIR → PAIR 到 52 层又交接回 CRAFT，空转（world-imy2vre9）。
            if (inv_now.get("wooden_pickaxe", 0) >= 1
                    and need_cob > inv_now.get("cobblestone", 0)):
                # 有木镐、缺的是圆石 → 该去挖，不该回砍树
                # （seed 44 实测：圆石 0/11 却在「砍树 ↔ 合成」之间来回，3500 步一步没挖）
                self.dig_failed, self.dig_fail_at = False, None
                self.dig_steps, self.dig_probe = 0, 0
                self.phase = "PAIR"
                print(f"[NAV] step={self.step} 缺的是圆石"
                      f"（{inv_now.get('cobblestone', 0)}/{need_cob}）→ 直接去挖，不回砍树",
                      flush=True)
                return list(NOOP)
            # 铁器期：石镐和熔炉都有了、缺的是铁矿石 → 去挖，别回砍树
            if (inv_now.get("stone_pickaxe", 0) >= 1
                    and inv_now.get("iron_ore", 0) < IRON_NEED
                    and not self.iron_done):
                self.dig_failed, self.dig_fail_at = False, None
                self.dig_steps, self.dig_probe = 0, 0
                self.phase = "PAIR"
                print(f"[NAV] step={self.step} 缺的是铁矿石（已到 y "
                      f"{observation['position'][1]:.1f}，目标 {PAIR_TARGET_Y}）→ 继续往下挖",
                      flush=True)
                return list(NOOP)
            # [我] 2026-12-05 定：**料够却推不出配方，多半是缺工作台**（3×3 配方都要台子）——
            #   包里没台子就现场合一张（台子是 2×2，不需要台子）；木板不够就先解原木。
            #   f15/world-* 拆台后掉落物没捡，这里连发 21 次"推不出合成"空转。
            if self.slot_of(observation, "crafting_table") is None:
                _ct = getattr(self, "nav_table_craft", 0)
                if _ct < 4:
                    if inv_now.get("planks", 0) >= 4:
                        self.nav_table_craft = _ct + 1
                        print(f"[NAV] step={self.step} 料够但没工作台 → 现场合一张 "
                              f"craft[7]（第 {self.nav_table_craft}/4 次）", flush=True)
                        return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["crafting_table"], 0]
                    if (inv_now.get("log", 0) + inv_now.get("log2", 0)) >= 1:
                        self.nav_table_craft = _ct + 1
                        print(f"[NAV] step={self.step} 没工作台且木板不够 → 先解原木 "
                              f"craft[29]（第 {self.nav_table_craft}/4 次）", flush=True)
                        return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["planks"], 0]
            # [我] 2026-12-03：合成是**打断**，合完必须回到被打断的那件事——
            # 还没到目标深度 → 回 PAIR 继续往下挖；到了深度 → 回矿道继续掘进。
            # 绝不能回地面砍树。
            if self.iron_done:
                self.phase = "TUNNEL"
                print(f"[NAV] step={self.step} 料够但这一步推不出合成 → 回矿道继续挖",
                      flush=True)
            else:
                self.dig_probe = 0          # PAIR 从 ALIGN 重新开局，不继承半挖状态
                self.dig_steps = 0
                self.phase = "PAIR"
                print(f"[NAV] step={self.step} 料够但这一步推不出合成 → 回 PAIR 继续往下挖",
                      flush=True)
            return list(NOOP)
            self.phase = "S0"
            self.tree_wp, self.walk = None, 0
            print(f"[NAV] step={self.step} 合成缺素材（圆石 {inv_now.get('cobblestone', 0)}"
                  f"/{need_cob}）→ 回 S0 继续砍树", flush=True)
            return list(NOOP)

        kind, name = plan

        # [我] 2026-12-03：工作台一律走「放 → 合 → 拆回」那套（table_task），
        # 这里不再自己放。craft() 的老放置路径不设 need_teardown、也不记台子落在哪一格，
        # 合完木镐那张台子就留在世界里了（world-imy2vre9 丢掉唯一那张台子就是这么来的）。
        if kind == "place":
            self.tbl_stage = "ALIGN"
            self.tbl_a, self.tbl_b = None, None
            self.table_from = self.phase      # [我] 2026-12-05：记住来源，决定拆完捡不捡
            self.phase = "TABLE"
            print(f"[NAV] step={self.step} 要放 {name} → 转工作台事务（放→合→拆回）",
                  flush=True)
            return list(NOOP)

        # [我] 2026-12-03：台子没放出来就不许发 3×3 合成（发了也无效，实测连发 2500 次、
        # 烧掉约 1 万步：world-xyb49p8i 步 3083 起）。直接回去挖，等下次有地方放再来。
        if kind == "craft" and name in TABLE_3X3 and not self.placed_table:
            # [我] 2026-12-05 定：**料够就现场合一张台子**（台子是 2×2，不需要台子）——
            #   否则会 PAIR↔CRAFT 之间来回弹（ms44 步 19000~19420 原地 400+ 拍：
            #   要木镐→没台子→回去挖→PAIR 又要镐→再回 CRAFT）。
            _ct0 = int(getattr(self, "nav_table_craft", 0))
            if _ct0 < 4:
                _inv0 = self.inv_counts(observation)
                if _inv0.get("planks", 0) >= 4:
                    self.nav_table_craft = _ct0 + 1
                    print(f"[CRAFT] step={self.step} 没有台子且料够 → 现场合一张 "
                          f"craft[7]（第 {self.nav_table_craft}/4 次）", flush=True)
                    return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["crafting_table"], 0]
                if (_inv0.get("log", 0) + _inv0.get("log2", 0)) >= 1:
                    self.nav_table_craft = _ct0 + 1
                    print(f"[CRAFT] step={self.step} 没有台子、木板不够 → 先解原木 "
                          f"craft[29]（第 {self.nav_table_craft}/4 次）", flush=True)
                    return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["planks"], 0]
            # [我] 2026-12-05 定：**顺序硬约束** —— 台子没放成之前不许进 PAIR 徒手挖
            #   （否则就是"徒手挖两拍 → 忽然想起还没镐 → 跑回来"，CRAFT↔PAIR 原地弹）。
            #   就在这一步等：冷却到点后规划层会重新尝试放台子。
            print(f"[CRAFT] step={self.step} 没有放好的工作台 → {name} 先不合，"
                  f"留在这一步等台子（不回去徒手挖）", flush=True)
            self.craft_target, self.craft_tries = None, 0
            self.craft_wait = 8
            # [我] 2026-12-05 定：**必须有人主动去放台子** —— CRAFT 阶段规划层不接管，
            #   只"等"会原地空转。冷却到点就直接切到 TABLE 再放一次。
            if (int(self.step) >= int(getattr(self, "tbl_retry_at", 0))
                    and self.slot_of(observation, "crafting_table") is not None):
                self.tbl_retry_at = int(self.step) + 60      # 每 60 拍主动再试一次
                print(f"[CRAFT] step={self.step} 冷却到点 → 主动去放一次台子", flush=True)
                self.tbl_stage = "ALIGN"
                self.tbl_a, self.tbl_b = None, None
                self.tbl_tries = 0
                self.tbl_mine = 0
                self.table_from = "CRAFT"      # 别沿用上一次的来源（否则会误判"不用捡"）
                self.phase = "TABLE"
            return list(NOOP)

        # 3x3 物品合成前，必须让准心真的对上工作台。
        # 依据 NearbyCraftCommandsImplementation.hasNearbyCraftingTable：
        #   距离 ≤5 格 且 在视野内（水平 ±35°、垂直 ±21.9°）；
        # 不满足 → nearby_tools.table=false → craft_smelt 的 3x3 位全被清空 → 合成必失败。
        # 这里用坐标反算角度摆过去，转向这一步不算一次合成失败。
        if (kind == "craft" and name in TABLE_3X3
                and not (observation.get("nearby_tools") or {}).get("table")
                and self.table_pos is not None):
            yb, pb = EnvPerception.aim_at(observation, *self.table_pos)
            if yb != 0 or pb != 12:
                print(f"[CRAFT] step={self.step} 合 {name} 前先对准工作台 "
                      f"{self.table_pos}（yaw{'%+d' % yb} 俯仰{'%+d' % (pb - 12)}）", flush=True)
                self.craft_wait = 0
                return [0, 0, 0, pb, 12 + yb, 0, 0, 0]
            # [我] 2026-11-18：**只在这种几何下才额外低头** ——
            # 工作台正好在熔炉「正下方」（同列、y 相差 1）。此时瞄格子中心会被上方熔炉
            # 擦着挡住（边界高度 53.08 vs 台子顶 53.00，差 0.08），必须压低到 60° 才进得去。
            # 其它情况（例如工作台放熔炉上方）一律不改行为。
            if (self.furnace_pos is not None
                    and self.table_pos[0] == self.furnace_pos[0]
                    and self.table_pos[2] == self.furnace_pos[2]
                    and self.table_pos[1] == self.furnace_pos[1] - 1):
                cur_hit = (observation.get("crosshair_hit") or {})
                hit_cell = (cur_hit.get("traced_block_x"), cur_hit.get("traced_block_y"),
                            cur_hit.get("traced_block_z"))
                hit_ok = (hit_cell == tuple(self.table_pos)
                          and cur_hit.get("block_name") == "crafting_table")
                if hit_ok:
                    self.table_aim_extra = 0
                elif self.table_aim_extra < 3:
                    self.table_aim_extra += 1
                    print(f"[CRAFT] step={self.step} 台子在熔炉正下方、瞄中心被熔炉挡住 "
                          f"→ 再低头 15°（第 {self.table_aim_extra}/3 次）", flush=True)
                    self.craft_wait = 0
                    return [0, 0, 0, 13, 12, 0, 0, 0]
            else:
                self.table_aim_extra = 0

        if name != self.craft_target:
            self.craft_target, self.craft_tries = name, 0
        self.craft_tries += 1
        if self.craft_tries > CRAFT_RETRY_MAX:
            verb = "合成" if kind == "craft" else "放置"
            print(f"[NAV] step={self.step} {verb} {name} 连续 {CRAFT_RETRY_MAX} 次无进展 → 放弃",
                  flush=True)
            self.craft_target, self.craft_tries = None, 0
            if name == "wooden_pickaxe":
                # 木镐做不出来，多半是工作台没真正落在附近：重做一张再放
                self.placed_table = False
            self.craft_wait = 5
            return list(NOOP)

        if kind == "craft":
            idx = CRAFT_INDEX.get(name)
            if idx is None:
                self.craft_wait = 2
                return list(NOOP)
            self.craft_wait = CRAFT_COOLDOWN
            self.last_craft_item = name      # [我] 2026-12-05：记下这次合的是什么（拆台时要用）
            if name == "crafting_table":
                self.tables_made += 1
            print(f"[NAV] step={self.step} 合成 {name} craft[{idx}]", flush=True)
            return [0, 0, 0, 12, 12, 4, idx, 0]

        slot = self.slot_of(observation, name)
        if slot is None:
            self.craft_wait = 2
            return list(NOOP)

        # 准心已经对着一个工作台 → 说明已经放好了，别再往它上面放（必定失败）
        if (observation.get("crosshair_hit") or {}).get("block_name") == name:
            self.placed_table = True
            self.place_pending = False
            print(f"[NAV] step={self.step} 已有 {name} 在眼前 → 视为已放置", flush=True)
            return list(NOOP)

        # 上次放失败 → 先平移把身体挪开一格，让脚下那格空出来
        if self.place_strafe > 0:
            self.place_strafe -= 1
            return [0, 1, 0, 12, 12, 0, 0, 0]      # 左平移

        # 放置：先把准心压到脚前的地面。平视时准心打在树干或远处，
        # [5]=6 没有可依附的面，会一直悄悄失败（seed 42 实测连试 60 步无一次成功）。
        bins = self.pitch_action(observation, PLACE_PITCH)
        if bins != 12:
            self.craft_tries -= 1                 # 对准动作不算一次失败
            return [0, 0, 0, bins, 12, 0, 0, 0]

        hit = observation.get("crosshair_hit") or {}
        name_hit, dist_hit = hit.get("block_name"), hit.get("block_distance")

        # 依附面必须是「地面类」，不能是树干/树叶。
        # 实测 seed 42：埋头 50° 时准心先撞上贴身的树干，工作台被架在树干侧面，
        # 之后 nearby_tools.table 一直是 false，木镐 craft[219] 连发 6 次全部无效。
        if name_hit in WOODS or name_hit in LEAVES:
            self.craft_tries -= 1                 # 转开不算一次失败
            self.place_probe += 1
            if self.place_probe <= 8:
                print(f"[NAV] step={self.step} 准心对着 {name_hit}，先右转 90° 再放", flush=True)
                return [0, 0, 0, 12, 18, 0, 0, 0]
            self.place_probe = 0
            self.craft_wait = 5
            return list(NOOP)

        usable = (name_hit is not None and name_hit not in NO_HIT
                  and name_hit not in NOT_PLACE_ON and dist_hit is not None
                  and dist_hit <= PLACE_REACH)
        if not usable:
            self.craft_tries -= 1                 # 微调不算失败
            self.place_probe += 1
            if self.place_probe <= 8:
                return list(FORWARD)              # 往外挪一点，找一块能放的地面
            self.place_probe = 0
            if self.place_fail < 3:
                self.place_fail += 1
                self.craft_wait = 2
                print(f"[NAV] step={self.step} 放不下（准心={name_hit}）→ 平移一格再试"
                      f"（{self.place_fail}/3）", flush=True)
                return [0, 1, 0, 12, 12, 0, 0, 0]     # 左平移一格，换个落脚格
            print(f"[NAV] step={self.step} 连续 {self.place_fail} 次放不下 → 暂停放置", flush=True)
            self.craft_wait = 10
            return list(NOOP)

        self.place_probe = 0
        self.craft_wait = PLACE_COOLDOWN
        # 不乐观置位：下一回合用「物品是否从背包消失」核对（用户定的统一检测）
        self.place_pending = True
        self.tables_before = self.inv_counts(observation).get("crafting_table", 0)
        print(f"[NAV] step={self.step} 放置 {name} slot={slot} 面={name_hit}@{dist_hit:.2f}m",
              flush=True)
        return [0, 0, 0, 12, 12, 6, 0, slot]


    # ======================================================================
    # 【垂直挖矿法】v1 —— 只挖自己脚下那一格，一直垂直下挖。
    # 已存档保留作对照。缺点（实测）：
    #   · 井只有 1 格宽，人占着唯一空格 → 到石层后工作台放不下（连试 232 次失败）
    #   · 挖了有时不下降，需要恢复层补一步前进
    # 方法名保留 dig_vertical，新的「交替挖矿法」见 dig_alt。
    # ======================================================================
    def dig_vertical(self, observation):
        pos = observation["position"]
        y = pos[1]
        hit = observation.get("crosshair_hit") or {}
        cob = self.inv_counts(observation).get("cobblestone", 0)
        need = self.cobble_need(observation)

        if self.dig_probe == 0:
            self.dig_probe = 1
            self.dig_y0 = y
            self.dig_stage = "EQUIP"
            self.perc.start_scan()
            print(f"[DIG] step={self.step} 进入下挖 y={y:.2f} 需圆石={need} "
                  f"手持={self.equipped_name(observation)}", flush=True)

        if need <= 0 or cob >= need:
            print(f"[DIG] step={self.step} 圆石 {cob}/{need} → 转合成", flush=True)
            self.phase = "CRAFT"
            return list(NOOP)

        self.dig_steps += 1
        if self.dig_steps > DIG_MAX:
            print(f"[DIG] step={self.step} DIG {DIG_MAX} 步未达成 y={y:.2f} 圆石={cob} → 停",
                  flush=True)
            self.mark_dig_failed()
            return list(NOOP)

        # ===== 任务层：当前任务是「下矿」，动作只能是向下挖 =====
        # 感知层只给事实；跳跃属于「越过障碍」任务、绕行属于「寻路」任务，都不在这里触发。

        # ⓪ 装备（守卫前置）：镐必须拿在手上，否则挖石头极慢且不掉落
        if self.dig_stage == "EQUIP":
            held = self.equipped_name(observation)
            if held in ("wooden_pickaxe", "stone_pickaxe", "iron_pickaxe"):
                self.dig_stage = "CHECK"
                return list(NOOP)
            slot, name = self.pickaxe_slot(observation)
            if slot is None:
                print(f"[DIG] step={self.step} 背包里没有镐 → 回 CRAFT", flush=True)
                self.phase = "CRAFT"
                return list(NOOP)
            print(f"[DIG] step={self.step} 装备 {name} slot={slot}（原手持={held}）", flush=True)
            self.dig_stage = "EQUIP_WAIT"
            return [0, 0, 0, 12, 12, 5, 0, slot]

        if self.dig_stage == "EQUIP_WAIT":
            self.dig_stage = "EQUIP"
            return list(NOOP)

        # ① 把视角压到正下方（俯仰 90°）
        if self.dig_stage == "CHECK":
            pb = self.perc.pitch_action(observation, 90)
            if pb != 12:
                self.dig_stage = "READ"
                return [0, 0, 0, pb, 12, 0, 0, 0]
            self.dig_stage = "READ"

        # ② 读事实：射线打在正下方，traced_block 就是脚下那一格（可能是草丛）
        if self.dig_stage == "READ":
            px, py, pz = observation["position"]
            cx, cy, cz = int(math.floor(px)), int(math.floor(py)), int(math.floor(pz))
            nm = hit.get("block_name")
            hx, hy, hz = (hit.get("traced_block_x"), hit.get("traced_block_y"),
                          hit.get("traced_block_z"))
            if nm in ("lava", "water"):
                print(f"[DIG] 守卫：正下方是 {nm} → 停", flush=True)
                self.mark_dig_failed()
                return list(NOOP)
            if nm is None or nm in NO_HIT or hx is None:
                print(f"[DIG] 守卫：正下方无实体({nm}) → 停", flush=True)
                self.mark_dig_failed()
                return list(NOOP)
            if hx != cx or hz != cz or hy > cy:
                print(f"[DIG] 读数不在自身列（{hx},{hy},{hz} vs 列 {cx},{cz}）→ 微调", flush=True)
                return list(NOOP)
            self.dig_target = (hx, hy, hz)
            self.dig_target_name = nm
            self.dig_stage = "MINE"
            print(f"[DIG] step={self.step} 正下方 {nm}@{hit.get('block_distance'):.2f}"
                  f" 格={self.dig_target} y={py:.2f} → 向下挖", flush=True)
            return [0, 0, 0, 12, 12, 3, 0, 0]

        # ③ 挖：读数还是那一格就继续打
        if self.dig_stage == "MINE":
            tx, ty, tz = self.dig_target
            if (hit.get("traced_block_x") == tx and hit.get("traced_block_y") == ty
                    and hit.get("traced_block_z") == tz):
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[DIG] step={self.step} 那一格已挖掉（y={y:.2f} 圆石={cob}）", flush=True)
            self.dig_stage = "SETTLE"
            self.dig_march = 3
            return list(NOOP)

        # ④ 结算：应该掉 1 格；没掉就前进 1 步（恢复层，不是任务层）
        if self.dig_stage == "SETTLE":
            # 补丁：草丛/花/高草/蘑菇这类非实体方块本来就不承载人物，
            # 挖掉它不需要「掉一格」，直接继续往下读，不触发恢复层的前进。
            if self.dig_target_name in PASSABLE:
                self.dig_stage = "READ"
                return list(NOOP)
            if self.dig_y0 is not None and y <= self.dig_y0 - 0.4:
                self.dig_y0 = y
                self.dig_march = 0
                self.dig_stage = "READ"
                return list(NOOP)
            if self.dig_march > 0:
                self.dig_march -= 1
                return list(FORWARD)
            print(f"[DIG] step={self.step} 挖了但没下降（y={y:.2f}）→ 前进 1 步后重试", flush=True)
            self.dig_stage = "READ"
            return list(FORWARD)
        return list(NOOP)

    # ---------- WIDEN：把 1 格竖井挖成 2 格宽（腾出放工作台的位置）----------
    def widen(self, observation):
        """平视略俯 30°，挖开正前方「身体高度」那一格，让身边多出一个空格。

        为什么必须这么做：1 格宽竖井里，人占着唯一的一格，工作台无处可放
        （实测连试 232 次全失败）。挖掉侧壁后，那一格就是空的，工作台能落进去。
        """
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        dist = hit.get("block_distance")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"), hit.get("traced_block_z"))

        if self.wide_stage == "aim":
            pb = self.pitch_action(observation, 30)      # 略俯，打在身体那一格
            if pb != 12:
                return [0, 0, 0, pb, 12, 0, 0, 0]
            if name is None or name in NO_HIT:
                print(f"[WIDE] step={self.step} 前方无实体 → 右转 90° 换个方向", flush=True)
                return [0, 0, 0, 12, 18, 0, 0, 0]
            if dist is not None and dist > REACH:
                return list(FORWARD)
            self.wide_target = cur
            self.wide_stage = "mine"
            print(f"[WIDE] step={self.step} 挖侧壁 {name}@{dist:.2f} 格={cur}", flush=True)
            return [0, 0, 0, 12, 12, 3, 0, 0]

        if cur == self.wide_target:
            return [0, 0, 0, 12, 12, 3, 0, 0]
        print(f"[WIDE] step={self.step} 侧壁已挖开 → 去放工作台", flush=True)
        self.widened, self.wide_stage = True, "aim"
        self.phase = "CRAFT"
        return list(NOOP)

    # ======================================================================
    # 【交替挖矿法】v2 —— 用户算法：只挖「旁边那一格」，确认下方不是空洞才迈步。
    #   TURN(转到 A/B 朝向) → AIM(低头 30° 对准旁边那格) → MINE(挖掉)
    #   → VERIFY(低头 65° 看那格下方是否空洞) → MOVE(走过去落 1 格)
    #   → 转 180°，A/B 两列交替，井自然就是 2 格宽。
    # 好处：从不挖自己脚下、不依赖"挖掉会掉"的假设；到石层后两格都在，工作台放得下。
    # ======================================================================
    def dig_side_target(self, observation):
        """算出「紧邻那一格」的方块坐标：朝向前进 1 格、与脚下同层。

        为什么用坐标而不是固定角度：固定 30° 会打到 1.7~3.2 米外的方块，
        人要跟着漂；按坐标反算角度 + 核对 traced_block 才能只挖紧邻那格。
        """
        px, py, pz = observation["position"]
        cx, cy, cz = int(math.floor(px)), int(math.floor(py)), int(math.floor(pz))
        yaw = math.radians(observation["orientation"]["yaw"])
        fx, fz = -math.sin(yaw), math.cos(yaw)
        return (cx + int(round(fx)), cy - 1, cz + int(round(fz)))

    def dig_alt(self, observation):
        hit = observation.get("crosshair_hit") or {}
        name, dist = hit.get("block_name"), hit.get("block_distance")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"), hit.get("traced_block_z"))
        y = observation["position"][1]
        cob = self.inv_counts(observation).get("cobblestone", 0)
        need = self.cobble_need(observation)

        if self.dig_probe == 0:
            self.dig_probe = 1
            self.dig_y0 = y
            self.dig_stage, self.dig_face = "TURN", 0
            self.dig_base_h = observation["orientation"]["yaw"]
            print(f"[ALT] step={self.step} 进入交替下挖 y={y:.2f} 需圆石={need} "
                  f"手持={self.equipped_name(observation)}", flush=True)

        if need <= 0 or cob >= need:
            print(f"[ALT] 圆石 {cob}/{need} → 转合成", flush=True)
            self.phase = "CRAFT"
            return list(NOOP)

        self.dig_steps += 1
        if self.dig_steps > DIG_MAX:
            print(f"[ALT] 步数上限 y={y:.2f} 圆石={cob} → 停", flush=True)
            self.mark_dig_failed()
            return list(NOOP)

        # G. 装备：镐必须在手上
        if self.equipped_name(observation) not in ("wooden_pickaxe", "stone_pickaxe",
                                                   "iron_pickaxe"):
            slot, nm = self.pickaxe_slot(observation)
            if slot is None:
                self.phase = "CRAFT"
                return list(NOOP)
            print(f"[ALT] step={self.step} 装备 {nm} slot={slot}", flush=True)
            return [0, 0, 0, 12, 12, 5, 0, slot]

        # ⓪ 等落地：刚走完只等最多 10 步，避免 y 微小抖动导致永远等下去（会静默空转）
        if self.alt_wait > 0:
            self.alt_wait -= 1
            changed = self.alt_last_y is None or abs(y - self.alt_last_y) > 0.02
            self.alt_last_y = y
            if changed or self.alt_wait == 0:
                self.alt_wait = 0
            else:
                return list(NOOP)

        # ① TURN：每轮转 90° 面向「要挖的那一格」（不转就无法判断坠落风险）
        #    转向左右交替，于是人在相邻两格之间来回，井就是 2 格宽。
        if self.dig_stage == "TURN":
            if not self.turned_round:
                self.turned_round = True
                print(f"[ALT] step={self.step} 转 90°（方向 {self.dig_turn_sign:+d}）", flush=True)
                return self.turn(6 * self.dig_turn_sign)
            self.dig_stage = "AIM"

        # ② AIM：用坐标算出「紧邻的那一格」，按坐标反算角度对准，再核对准心是否命中它
        if self.dig_stage == "AIM":
            # 先清掉挡视线的草/花/藤蔓等非实体方块（否则射线永远打在它们身上）
            if name in PASSABLE:
                return [0, 0, 0, 12, 12, 3, 0, 0]
            tgt = self.dig_side_target(observation)
            self.dig_target = tgt
            yb, pb = EnvPerception.aim_at(observation, *tgt)
            if yb != 0 or pb != 12:
                return [0, 0, 0, pb, 12 + yb, 0, 0, 0]
            if cur == tgt:
                self.dig_stage = "MINE"
                print(f"[ALT] step={self.step} 核对命中 {name}@{dist:.2f} 目标格={tgt}", flush=True)
                return [0, 0, 0, 12, 12, 3, 0, 0]
            # 没命中目标格：说明被别的方块挡住 —— 不挖，原地等/微调
            if self.dig_steps % 10 == 1:
                print(f"[ALT] step={self.step} 未命中目标{tgt}（准心={name}@{dist}）→ 微调",
                      flush=True)
            return list(NOOP)

        # ③ MINE：连按攻击直到那一格消失
        if self.dig_stage == "MINE":
            if cur == self.dig_target:
                return [0, 0, 0, 12, 12, 3, 0, 0]
            self.dig_stage = "VERIFY"
            return list(NOOP)

        # ④ VERIFY：低头 65° 看目标格下方，确认不是空洞才迈步
        if self.dig_stage == "VERIFY":
            pb = self.pitch_action(observation, 65)
            if pb != 12:
                return [0, 0, 0, pb, 12, 0, 0, 0]
            if name in ("lava", "water") or name is None or name in NO_HIT:
                print(f"[ALT] step={self.step} 目标下方是 {name} → 不迈步，停手", flush=True)
                self.mark_dig_failed()
                return list(NOOP)
            print(f"[ALT] step={self.step} 下方 {name}@{dist} 实心 → 迈步", flush=True)
            self.dig_stage, self.dig_march = "MOVE", 2

        # ⑤ MOVE：走过去（落 1 格），确认 y 真的降了；没降就多走两步，仍不降则回 VERIFY
        if self.dig_march > 0:
            self.dig_march -= 1
            return [2, 0, 0, 12, 12, 0, 0, 0] if self.dig_face else list(FORWARD)
        if self.dig_y0 is not None and y > self.dig_y0 - 0.4:
            if self.dig_move_try < 2:
                self.dig_move_try += 1
                self.dig_march = 2
                print(f"[ALT] step={self.step} 没落下去(y={y:.2f}) → 再走两步 "
                      f"({self.dig_move_try}/2)", flush=True)
                return list(FORWARD)
            print(f"[ALT] step={self.step} 连续没落下去 → 回 VERIFY 重看", flush=True)
            self.dig_move_try, self.dig_stage = 0, "VERIFY"
            return list(NOOP)
        self.dig_move_try = 0
        self.dig_y0 = y
        self.alt_wait = 10                           # 刚走完 → 最多等 10 步落地
        self.dig_turn_sign = -self.dig_turn_sign     # 下一轮转向左右交替
        self.turned_round = False
        print(f"[ALT] step={self.step} 落下一层 y={y:.2f} 圆石={cob} → 转 180°", flush=True)
        self.dig_face = 1 - self.dig_face
        self.dig_stage = "TURN"
        return list(NOOP)

    # ======================================================================
    # 【第三种下矿法 · PAIR】两格交界下挖法（用户方案，2026-11-11 定）
    #
    #   ① ALIGN     左右平移（action[1]），让人站在「两格交界」上
    #                （碰撞箱跨两格 → 挖掉任一侧都不会掉下去）
    #   ② LOOK/MINE 低头 90°，挖掉「正站着的方块」
    #                —— 目标格一律取自准心实际命中 traced_block，不用 floor(y)−1 猜
    #   ③ SIDE_*    转 ±90°，再从 90° 逐步抬头，直到准心离开本列
    #                —— 离开本列时命中的那一格，就是「邻列那一格」，挖掉
    #   ④ CHECK_*   每挖掉一格都低头 90° 复核脚下：none / water / lava → 立刻停手
    #   ⑤ DROP      本列 + 邻列都空 → 自然下落 1 格 → 回 ①，逐层下降
    #
    # 与前两种的区别（三种并存，互不覆盖）：
    #   dig_vertical：1 格竖井，挖正下方，靠「挖掉就掉」下降          → 存档
    #   dig_alt     ：交替挖相邻格，目标格靠 floor(y)−1 推算 → 会打偏 → 存档
    #   dig_pair    ：站位跨两格 + 目标格全部由准心实际命中确定       → 当前主路径
    # ======================================================================
    @staticmethod
    def pair_frac(pos):
        """(x 残差, z 残差)：相对**最近**方块边界的偏差。0 = 正落在两格交界。"""
        return pos[0] - round(pos[0]), pos[2] - round(pos[2])

    @staticmethod
    def pair_col(observation):
        """人当前所在列（水平格坐标），只拿来判断「准心是否已离开本列」。"""
        px, _, pz = observation["position"]
        return int(math.floor(px)), int(math.floor(pz))

    @staticmethod
    def pair_strafe(observation, axis, gap):
        """沿指定轴 ± 方向平移一步（action[1]：1=左、2=右，相对当前朝向）。

        gap = 当前坐标 − 最近的方块边界，所以「需要的移动方向 = −gap」。
        用右手向量换算成左/右，避免"转身之后平移方向反了"这种低级错
        （朝向靠实测标定：yaw 0 → 前进 +Z，右手 = −X）。
        """
        yaw = math.radians(observation["orientation"]["yaw"])
        rx, rz = -math.cos(yaw), -math.sin(yaw)      # 右手向量
        want_x, want_z = (1.0, 0.0) if axis == 0 else (0.0, 1.0)
        dot = want_x * rx + want_z * rz              # >0 = 该轴正方向在右手边
        right = (dot > 0) == (gap < 0)               # 要往该轴 + 方向走 ⇔ gap < 0
        return [0, 2 if right else 1, 0, 12, 12, 0, 0, 0]

    @staticmethod
    def pair_forward(observation, front_gap, front_axis):
        """沿「前向轴」前进/后退一步（action[0]：1=前进、2=后退，相对当前朝向）。

        front_gap = 当前坐标 − 目标坐标，所以「需要的移动方向 = −front_gap」。
        """
        yaw = math.radians(observation["orientation"]["yaw"])
        fx, fz = -math.sin(yaw), math.cos(yaw)
        along = fx if front_axis == 0 else fz     # 前进时该轴的位移符号
        same = (along > 0) == (front_gap < 0)     # 要往该轴 + 方向走 ⇔ front_gap < 0
        return [1, 0, 0, 12, 12, 0, 0, 0] if same else [2, 0, 0, 12, 12, 0, 0, 0]

    def pair_axes(self, observation):
        """按基准朝向给出 (横向轴 = 交界轴, 前向轴)；0 = x，1 = z。

        轴线必须按**基准朝向**算，不能按当前朝向算 —— 挖邻列时人会转 90°，
        用当前朝向算会把「横向」和「前向」判反，井就被挖成 3 格宽（已踩过）。
        """
        yaw = (self.pair_base_yaw if self.pair_base_yaw is not None
               else observation["orientation"]["yaw"])
        rad = math.radians(yaw)
        fx, fz = -math.sin(rad), math.cos(rad)
        front_axis = 0 if abs(fx) > abs(fz) else 1
        return 1 - front_axis, front_axis

    def pair_other_col(self, observation):
        """人跨两列，返回「另一列」的格坐标与把它摆在正前方的 yaw。

        另一列判定（交界对齐后 px 落在方块边界上）：
          floor(px) 是本列；px 超过「本列中心」→ 另一列在 + 侧，否则在 − 侧。
        """
        side_axis, _ = self.pair_axes(observation)
        px, _, pz = observation["position"]
        coord = px if side_axis == 0 else pz
        c0 = int(math.floor(coord))
        c1 = c0 + 1 if coord > c0 + 0.5 else c0 - 1
        if side_axis == 0:
            dx, dz = (c1 + 0.5) - px, 0.0
        else:
            dx, dz = 0.0, (c1 + 0.5) - pz
        want_yaw = math.degrees(math.atan2(-dx, dz)) % 360
        return c1, want_yaw

    def pair_second_block(self, observation, b1):
        """人跨两格，已知其中一格 b1 → 由跨列几何算出**另一格**的坐标。

        两格必然同层、同「前向轴」格、相邻两列（交界轴 c0 与 c0±1）。
        b1 是哪一列由准心实测决定（浮点偏哪边都行），另一列就是剩下那个。
        """
        side_axis, _ = self.pair_axes(observation)
        px, _, pz = observation["position"]
        coord = px if side_axis == 0 else pz
        c0 = int(math.floor(coord))
        c1 = c0 + 1 if coord > c0 + 0.5 else c0 - 1
        col1 = int(b1[0]) if side_axis == 0 else int(b1[2])
        col2 = c1 if col1 == c0 else c0
        if side_axis == 0:
            return (col2, int(b1[1]), int(math.floor(pz)))
        return (int(math.floor(px)), int(b1[1]), col2)

    # ==================================================================
    # ⓪ SITE：PAIR 前置保障（[我] 2026-11-18 口述算法，2026-11-18 [AI] 实现）
    #
    #   ① 在当前格居中（x、z 都到 0.5）→ ② 平视 → ③ 朝向摆到 90° 倍数（按轴对齐）
    #   ④ 从当前朝向起「顺时针」依次试 4 个方向（前/右/后/左），每个方向查两格：
    #        · 头层那格（脚下 +1 层）
    #        · 脚层那格（脚下那层）
    #      两格必须都能站（空腔或可打掉的无碰撞方块），且「两格再往下一格」是实心
    #      （那格就是将来要挖的第二格；没有地板就没有第二格 → 舍弃该方向）
    #   ⑤ 第一个满足的方向定下来 → 把两格定为（本列地面 + 邻列地面）→ 走到交界 → ALIGN
    #
    #   为什么居中 + 平视 + 按轴对齐：这样射线目标点纯由坐标算出，角度不用试凑。
    #   实测几何：眼高 1.62、居中时到邻列面 0.5 —— 头层用近水平射线（约 7°）就打得准；
    #   脚层从正面打不进去（正面 0.5 米处高度 1.06 仍属头层），必须走「顶面」进入，
    #   所以直接瞄「地板那格」（俯角约 65°）：射线先穿脚层、再落到地板，
    #   一次读数同时判出「脚层是不是实心」和「地板是不是实心」。
    # ==================================================================
    @staticmethod
    def site_dir_of(yaw):
        """朝向 → 水平格方向单位向量（只取 4 个轴向之一）。"""
        rad = math.radians(yaw)
        return int(round(-math.sin(rad))), int(round(math.cos(rad)))

    @staticmethod
    def site_hit_cell(cur):
        """准心实际命中的格坐标；没命中返回 None（只信 traced_block，不信估算）。"""
        if not cur or cur[0] is None:
            return None
        try:
            return (int(cur[0]), int(cur[1]), int(cur[2]))
        except (TypeError, ValueError):
            return None

    def site_move(self, observation, axis, sign):
        """沿世界轴（0=x / 1=z）按 sign（+1 / −1）移动一步：能前进就前进，否则横移。"""
        yaw = math.radians(observation["orientation"]["yaw"])
        fx, fz = -math.sin(yaw), math.cos(yaw)      # 前向单位向量
        rx, rz = -math.cos(yaw), -math.sin(yaw)     # 右手单位向量
        wx, wz = (1.0, 0.0) if axis == 0 else (0.0, 1.0)
        dot_f = wx * fx + wz * fz
        dot_r = wx * rx + wz * rz
        if abs(dot_f) >= abs(dot_r):
            return [1 if sign * dot_f > 0 else 2, 0, 0, 12, 12, 0, 0, 0]
        return [0, 2 if sign * dot_r > 0 else 1, 0, 12, 12, 0, 0, 0]

    def site_next(self):
        """这个方向不行 → 顺时针换下一个。"""
        self.site_k += 1
        self.site_clears = 0
        self.site_stage = "FACE"
        return list(NOOP)

    def site_dispatch(self):
        """调度下一个要试的方向：先顺时针扫 4 个，再回头清树叶；都没有就原地重测。

        [我] 2026-11-18 定：某方向上读到的实体方块「仅为树叶」时不算否决 ——
        4 个方向全部走完后，按读取顺序回头把树叶打掉、再查那一侧的两格与地板，
        满足就选它；一旦有方向成立，后面的候选不再尝试。
        """
        if not self.site_leaf_mode:
            if self.site_k < 4:
                self.site_stage = "FACE"
                return list(NOOP)
            if self.site_leaf:
                self.site_leaf_mode, self.site_leaf_i = True, 0
                self.site_k = self.site_leaf[0][0]
                self.site_clears = 0
                print(f"[PAIR] step={self.step} SITE 4 个方向扫完：有 {len(self.site_leaf)} 个"
                      f"方向只被树叶挡着 {[d for _, d in self.site_leaf]} → 按顺序回头清树叶",
                      flush=True)
                self.site_stage = "FACE"
                return list(NOOP)
            return self.site_rescan()
        # ---- 树叶复查模式：换下一个候选 ----
        self.site_leaf_i += 1
        if self.site_leaf_i < len(self.site_leaf):
            self.site_k = self.site_leaf[self.site_leaf_i][0]
            self.site_clears = 0
            self.site_stage = "FACE"
            print(f"[PAIR] step={self.step} SITE 换下一个树叶方向 "
                  f"({self.site_leaf_i + 1}/{len(self.site_leaf)})", flush=True)
            return list(NOOP)
        print(f"[PAIR] step={self.step} SITE 树叶方向全部清完仍不合适", flush=True)
        return self.site_rescan()

    def site_rescan(self):
        """没有任何方向可用 → 回 CENTER 重测（[我] 要求兜底后面再补，这里绝不硬挖）。"""
        self.site_rounds += 1
        self.site_k, self.site_clears = 0, 0
        self.site_leaf, self.site_leaf_i, self.site_leaf_mode = [], 0, False
        self.site_stage = "CENTER"
        print(f"[PAIR] step={self.step} SITE 无可用方向（第 {self.site_rounds} 轮）"
              f"→ 原地重测（兜底待补）", flush=True)
        return list(NOOP)

    def site_give_up(self):
        """当前方向不行：扫描期记一个顺序位；树叶复查期换下一个候选。"""
        if not self.site_leaf_mode:
            self.site_k += 1
        self.site_clears = 0
        return self.site_dispatch()

    def site_note_leaf(self, cell):
        """该方向的「那两格」里是树叶：扫描期入队，复查期打掉它再看。

        [我] 2026-11-18：只处理那两格内的树叶；更远处的树叶不算挡路。
        """
        if not self.site_leaf_mode:
            if not any(k == self.site_k for k, _ in self.site_leaf):
                self.site_leaf.append((self.site_k, self.site_dir))
            print(f"[PAIR] step={self.step} SITE {self.site_dir} 命中的是树叶 {cell}"
                  f" → 先记下（第 {len(self.site_leaf)} 个候选），接着扫下一个方向",
                  flush=True)
            return self.site_give_up()
        if self.site_clears < SITE_MAX_CLEAR:
            self.site_clears += 1
            self.site_clear, self.site_stage = cell, "CLEAR"
            print(f"[PAIR] step={self.step} SITE 回头清树叶 {cell}"
                  f"（本方向第 {self.site_clears}/{SITE_MAX_CLEAR} 块）", flush=True)
            return list(NOOP)
        print(f"[PAIR] step={self.step} SITE {self.site_dir} 树叶清了 {self.site_clears} 块"
              f"还没通 → 放弃这个方向", flush=True)
        return self.site_give_up()

    def site_choose(self, cx, cz):
        """选中方向：定两格、定基准朝向、定要站上去的交界。"""
        dx, dz = self.site_dir
        axis = 0 if dx != 0 else 1
        base = (cx + 0.5) if axis == 0 else (cz + 0.5)
        self.site_boundary = base + 0.5 * (dx if axis == 0 else dz)
        # 基准朝向必须垂直交界轴（pair_axes 靠 base_yaw 反推前向轴 / 横向轴）
        self.site_base_yaw = 0.0 if axis == 0 else 90.0
        print(f"[PAIR] step={self.step} SITE 选中方向 {self.site_dir}："
              f"两格 = {(cx, self.site_floor[1], cz)}（脚下）+ {self.site_floor}（邻列地面）"
              f" → 走到交界 {self.site_boundary:.2f}", flush=True)
        self.site_stage = "MOVE"

    def site_step(self, observation):
        """SITE 状态机：返回动作；返回 None = 站好了，交回 ALIGN。"""
        px, py, pz = observation["position"]
        y0 = int(math.floor(py + 0.05))
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        cur = self.site_hit_cell((hit.get("traced_block_x"), hit.get("traced_block_y"),
                                  hit.get("traced_block_z")))
        yaw = observation["orientation"]["yaw"]

        # ---------- ① 在当前格居中 ----------
        if self.site_stage == "CENTER":
            ex = 0.5 - (px - math.floor(px))
            ez = 0.5 - (pz - math.floor(pz))
            if abs(ex) <= SITE_CENTER_TOL and abs(ez) <= SITE_CENTER_TOL:
                print(f"[PAIR] step={self.step} SITE 已居中"
                      f"（{px - math.floor(px):.2f}, {pz - math.floor(pz):.2f}）→ 平视",
                      flush=True)
                self.site_stage = "PITCH"
                return list(NOOP)
            if abs(ex) >= abs(ez):
                return self.site_move(observation, 0, 1 if ex > 0 else -1)
            return self.site_move(observation, 1, 1 if ez > 0 else -1)

        # ---------- ② 平视 ----------
        if self.site_stage == "PITCH":
            pb = self.pitch_action(observation, 0)
            if pb != 12:
                return [0, 0, 0, pb, 12, 0, 0, 0]
            self.site_stage = "YAW"
            return list(NOOP)

        # ---------- ③ 按轴对齐（yaw 摆到最近的 90° 倍数）----------
        if self.site_stage == "YAW":
            snap = (round(yaw / 90.0) * 90.0) % 360
            dyaw = (snap - yaw + 540) % 360 - 180
            if abs(dyaw) > SITE_YAW_TOL:
                return self.turn(int(round(dyaw / 15)))
            self.site_yaw = snap
            self.site_k, self.site_stage = 0, "FACE"
            print(f"[PAIR] step={self.step} SITE 轴对齐 yaw={snap:.0f}°"
                  f" → 顺时针试 4 个方向（前/右/后/左）", flush=True)
            return list(NOOP)

        # ---------- ④ 转向当前要试的方向，并算出这个方向的三个格 ----------
        if self.site_stage == "FACE":
            want = (self.site_yaw + 90 * self.site_k) % 360
            dyaw = (want - yaw + 540) % 360 - 180
            if abs(dyaw) > SITE_YAW_TOL:
                return self.turn(int(round(dyaw / 15)))
            dx, dz = self.site_dir_of(want)
            self.site_dir = (dx, dz)
            self.site_head = (cx + dx, y0 + 1, cz + dz)
            self.site_feet = (cx + dx, y0, cz + dz)
            self.site_floor = (cx + dx, y0 - 1, cz + dz)
            self.site_stage = "HEAD"
            return list(NOOP)

        # ---------- ⑤ 读「头层」那格 ----------
        if self.site_stage == "HEAD":
            yb, pb = EnvPerception.aim_at(observation, *self.site_head)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            if cur == self.site_head and name not in NO_HIT:
                if name in LEAVES:
                    return self.site_note_leaf(self.site_head)
                if name in SITE_NOSOLID and self.site_clears < SITE_MAX_CLEAR:
                    print(f"[PAIR] step={self.step} SITE {self.site_dir} 头层是非实体 "
                          f"{name}{self.site_head} → 打掉", flush=True)
                    self.site_clears += 1
                    self.site_clear, self.site_stage = self.site_head, "CLEAR"
                    return list(NOOP)
                print(f"[PAIR] step={self.step} SITE {self.site_dir} 头层实心 "
                      f"{name}{self.site_head} → 舍弃该方向", flush=True)
                return self.site_give_up()
            print(f"[PAIR] step={self.step} SITE {self.site_dir} "
                  f"头层空（准心={cur} {name}）→ 查脚层与地板", flush=True)
            self.site_stage = "FEET"
            return list(NOOP)

        # ---------- ⑤' 先降一层：邻列地板低一格时，挖自己脚下、落下 1 格再站回交界（[我] 2026-12-03 定）----------
        if self.site_stage == "STEPDOWN":
            _tgt = getattr(self, "site_stepdown", None)
            if _tgt is None:
                self.site_stage = "CENTER"
                return list(NOOP)
            yb, pb = EnvPerception.aim_at(observation, *_tgt)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            if cur == tuple(_tgt) and name not in NO_HIT:
                return [0, 0, 0, 12, 12, 3, 0, 0]
            # 脚下那块没了 → 等它落地（y 掉 ≥0.8 格），然后回 CENTER 重新站两格交界
            if getattr(self, "site_stepdown_y", None) is None:
                self.site_stepdown_y = float(observation["position"][1])
            _wait = getattr(self, "site_stepdown_wait", 0) + 1
            self.site_stepdown_wait = _wait
            _dropped = float(observation["position"][1]) < float(self.site_stepdown_y) - 0.8
            if _dropped or _wait > 60:
                print(f"[PAIR] step={self.step} SITE 已降一层"
                      f"（{'已落下 1 格' if _dropped else '等满 %d 拍没落下' % _wait}）"
                      f"→ 回 SITE 重新站两格交界", flush=True)
                self.site_stepdown, self.site_stepdown_y, self.site_stepdown_wait = None, None, 0
                self.site_rounds, self.site_k, self.site_clears = 0, 0, 0
                self.site_stage = "CENTER"
                return list(NOOP)
            return list(NOOP)

        # ---------- ⑥ 读「脚层 + 地板」：瞄地板中心，一次拿两个结论 ----------
        if self.site_stage == "FEET":
            yb, pb = EnvPerception.aim_at(observation, *self.site_floor)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            # [我] 2026-11-18 更正：只有「那两格里面」存在的树叶才算树叶挡路；
            # 射线在更远处（邻格之外）扫到的树叶一律不管，按原来的规矩判空/实心。
            if (cur == self.site_feet or cur == self.site_head) and name in LEAVES:
                return self.site_note_leaf(cur)
            if cur == self.site_feet and name not in NO_HIT:
                if name in SITE_NOSOLID and self.site_clears < SITE_MAX_CLEAR:
                    print(f"[PAIR] step={self.step} SITE {self.site_dir} 脚层是非实体 "
                          f"{name}{self.site_feet} → 打掉", flush=True)
                    self.site_clears += 1
                    self.site_clear, self.site_stage = self.site_feet, "CLEAR"
                    return list(NOOP)
                print(f"[PAIR] step={self.step} SITE {self.site_dir} 脚层实心 "
                      f"{name}{self.site_feet} → 舍弃该方向", flush=True)
                return self.site_give_up()
            if cur == self.site_floor and name not in NO_HIT:
                print(f"[PAIR] step={self.step} SITE {self.site_dir} 脚层空 + 地板实心 "
                      f"{name}{self.site_floor} → 这个方向可以", flush=True)
                self.site_choose(cx, cz)
                return list(NOOP)
            # [我] 2026-12-03 批准：**邻列地板低一格也收** —— 站方块边缘、确认外面只低一格，
            #   先挖掉自己脚下那两格，人落到低一层，再站回两格交界，落差就抹平了。
            #   依据 world-l3qprd0v：站在 (123.51,57.00,166.52)，期望地板 (123,56,167)，
            #   实读 stone(123,55,168)（低一层、远一格）→ 判"没地板"，四个方向全舍弃，
            #   而这一分支的兜底一直没写（日志「兜底待补」880 次），原地重测到步数耗尽。
            if (cur is not None and name not in NO_HIT
                    and "water" not in str(name) and "lava" not in str(name)
                    and abs(int(cur[0]) - int(self.site_floor[0])) <= 1
                    and abs(int(cur[2]) - int(self.site_floor[2])) <= 1
                    and int(cur[1]) == int(self.site_floor[1]) - 1):
                # [我] 2026-12-03 定：**只挖自己脚下那一格，落下 1 格，再站到两格之间**
                #   （不是在两层不同的地方直接挖两格 —— 那样井就歪了）。
                _p = observation["position"]
                self.site_stepdown = (int(math.floor(float(_p[0]))),
                                      int(self.site_floor[1]),
                                      int(math.floor(float(_p[2]))))
                self.site_stepdown_y = float(_p[1])
                self.site_stepdown_wait = 0
                self.site_stage = "STEPDOWN"
                print(f"[PAIR] step={self.step} SITE {self.site_dir} 脚层空 + 地板低一格 "
                      f"{name}{cur}（期望 {self.site_floor}）→ 先挖自己脚下 "
                      f"{self.site_stepdown}，落到低一层再站回交界", flush=True)
                return list(NOOP)
            # [我] 2026-12-05：**挡视线的非实体（草/花/plant）先打掉再看** ——
            #   低头瞄地板时射线会先撞上自己脚边那格的小草，读到 plant 就判"没地板"，
            #   四个方向全否。f16/world-* 步 8000+ 原地重测 46 轮就是这个。
            if (cur is not None and name in SITE_NOSOLID
                    and dist is not None and float(dist) <= 2.5
                    and self.site_clears < SITE_MAX_CLEAR):
                print(f"[PAIR] step={self.step} SITE {self.site_dir} 挡视线的非实体 "
                      f"{name}{cur}（{float(dist):.2f} 米）→ 先打掉", flush=True)
                self.site_clears += 1
                self.site_clear, self.site_stage = (int(cur[0]), int(cur[1]), int(cur[2])), "CLEAR"
                return list(NOOP)
            print(f"[PAIR] step={self.step} SITE {self.site_dir} 脚层/地板都没打到实心"
                  f"（准心={cur} {name}）→ 下方没地板，舍弃该方向", flush=True)
            return self.site_give_up()

        # ---------- ⑦ 打掉挡在路上的非实体方块 ----------
        if self.site_stage == "CLEAR":
            yb, pb = EnvPerception.aim_at(observation, *self.site_clear)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            if cur == self.site_clear and name not in NO_HIT:
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[PAIR] step={self.step} SITE 非实体 {self.site_clear} 已清 → 重读该方向",
                  flush=True)
            self.site_stage = "HEAD"
            return list(NOOP)

        # ---------- ⑧ 朝选中的那一侧走到交界 ----------
        if self.site_stage == "MOVE":
            axis = 0 if self.site_dir[0] != 0 else 1
            coord = px if axis == 0 else pz
            err = self.site_boundary - coord
            if abs(err) <= SITE_MOVE_TOL:
                print(f"[PAIR] step={self.step} SITE 已站到交界"
                      f"（{'x' if axis == 0 else 'z'}={coord:.2f}，偏差 {err:+.2f}）→ 交 ALIGN",
                      flush=True)
                self.site_stage = "DONE"
                return None
            return self.site_move(observation, axis, 1 if err > 0 else -1)

        return None

    # ==================================================================
    # 交接三步：PAIR（两格交界）→ 水平矿道（单列中心）（[我] 2026-11-18 定）
    #
    #   ① HANDOFF_C：横移回 floor(x)/floor(z) 那一格的中心
    #      —— 跨两列的人必须先落回单列，矿道的「前方一格」才算得对。
    #   ② HANDOFF_P：平视（俯仰 90° → 0°）
    #   ③ HANDOFF_Y：朝向吸附到最近的 90° 倍数（保持正负，即与交界线平行的那个轴）
    #   都完成返回 None，由 dig_pair 切到 TUNNEL。
    # ==================================================================
    def pair_handoff(self, observation):
        px, py, pz = observation["position"]
        if self.pair_stage == "HANDOFF_C":
            tx, tz = math.floor(px) + 0.5, math.floor(pz) + 0.5
            ex, ez = tx - px, tz - pz
            if abs(ex) <= PAIR_HANDOFF_TOL and abs(ez) <= PAIR_HANDOFF_TOL:
                print(f"[PAIR] 交接① 已回到格中心 ({px:.2f}, {pz:.2f}) "
                      f"= ({tx:.1f}, {tz:.1f})", flush=True)
                self.pair_stage = "HANDOFF_P"
                return list(NOOP)
            if self.handoff_try >= PAIR_HANDOFF_MAX:
                print(f"[PAIR] 交接① 挪了 {self.handoff_try} 步仍有残差 "
                      f"({ex:+.2f},{ez:+.2f}) → 带残差进矿道", flush=True)
                self.pair_stage = "HANDOFF_P"
                return list(NOOP)
            self.handoff_try += 1
            if abs(ex) >= abs(ez):
                return self.site_move(observation, 0, 1 if ex > 0 else -1)
            return self.site_move(observation, 1, 1 if ez > 0 else -1)

        if self.pair_stage == "HANDOFF_P":
            pb = self.pitch_action(observation, 0)
            if pb != 12:
                return [0, 0, 0, pb, 12, 0, 0, 0]
            self.pair_stage = "HANDOFF_Y"
            return list(NOOP)

        if self.pair_stage == "HANDOFF_Y":
            yaw = observation["orientation"]["yaw"]
            snap = (round(yaw / 90.0) * 90.0) % 360
            dyaw = (snap - yaw + 540) % 360 - 180
            if abs(dyaw) > SITE_YAW_TOL:
                return self.turn(int(round(dyaw / 15)))
            print(f"[PAIR] 交接②③ 平视完成、朝向对齐 {snap:.0f}°（与交界线平行的轴）",
                  flush=True)
            return None
        return None

    def _wmap(self):
        """老链路自己的格地图（只用来记水/查水/记危险）—— 第一次用到时才建。

        [AI] 2026-12-05：WaterMap 原来只在树阶段模块里有（TreeStage.map），老链路没有，
        新加的水相关代码直接用 self.map 会 AttributeError（f7/world-* 步 10687 就撞了）。
        """
        m = getattr(self, "map", None)
        if m is None:
            m = WorldMap()
            self.map = m
        return m

    # ---------- 水里脱困（[我] 2026-12-05 定：低头 90° 看脚下 →
    #            脚层水 = 一格水，转身朝来路返回；头层水 = 已泡深水，等死重来）----------
    WATER_LOOK_PITCH = 90.0     # 低头 90°：直直往下看，只看自己脚下这一列
    WATER_RESC_MAX = 60         # 一次脱困最多几拍
    LAND_ASK_EVERY = 45         # [我] 2026-12-05：上岸时每这么多拍问一次"干地在哪边"

    def _trail_target(self, px, pz):
        """从来时位置里挑一个"至少隔 1 格、而且是刚走过的"格子（来路）。"""
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        hist = list(self.pos_hist or [])[:-1]
        for (x, z) in reversed(hist):
            gx, gz = int(math.floor(x)), int(math.floor(z))
            if math.hypot(gx - cx, gz - cz) >= 1.0:
                return (gx, gz)
        return (cx, cz)

    # [我] 2026-12-05 定：放台子/下挖前"先上岸"用的问句（模型只回一个字）。
    LAND_PROMPT = (
        "你正站在水里，需要先走到干地（岸边/陆地）上。\n"
        "看画面：干地在哪个方向？只回一个字：左 / 右 / 前 / 后。\n"
        "四面都是水就回：无。\n")

    def land_step(self, observation):
        """放台子/下挖之前**先上岸**（[我] 2026-12-05 定）。

        返回 None = 已经在岸上（或放弃），动作 = 这一拍由"上岸"接管。
        判据：低头 90°，准心命中的是自己这一列的水 → 人在水里。
        方向：满 LAND_ASK_EVERY 拍问一次模型"干地/岸在哪边"，然后朝那边 前进+跳。
        """
        # [我] 2026-12-05 定：**只在"进入之前"查一次** —— 查完就记下来，
        #   这一阶段里不再每拍抢动作（否则会跟"放台子要对准放置面"打架）。
        if getattr(self, "land_done", False):
            return None
        pos = observation["position"]
        px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        pitch = float(observation["orientation"].get("pitch", 0.0))
        self.land_n = int(getattr(self, "land_n", 0))
        # ① 先低头 90°（判"人在水里"只认自己脚下这一列）
        if pitch < 80.0 and self.land_n == 0:
            act = list(NOOP)
            act[3] = 12 + int(round(self.WATER_LOOK_PITCH / 15.0))
            return act
        hit = observation.get("crosshair_hit") or {}
        name = str(hit.get("block_name") or "")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        _in_water = (cur[0] is not None and "water" in name
                     and int(cur[0]) == cx and int(cur[2]) == cz)
        if not _in_water:
            if self.land_n > 0:
                print(f"[LAND] step={self.step} 已经上岸（脚下不是水）→ 继续原来的事",
                      flush=True)
            self.land_n, self.land_yaw, self.land_asked = 0, None, False
            self.land_done = True          # 查完了：这一阶段不再重复查
            return None
        self.land_n += 1
        if self.land_n > 300:
            print(f"[LAND] step={self.step} 游了 {self.land_n} 拍还没上岸 → 不再硬磕，按原逻辑走",
                  flush=True)
            self.land_n, self.land_yaw, self.land_asked = 0, None, False
            self.land_done = True          # 放弃也算查完
            return None
        # ② 每 LAND_ASK_EVERY 拍问一次模型"干地/岸在哪边"
        if (not getattr(self, "land_asked", False)
                or self.land_n % self.LAND_ASK_EVERY == 0):
            self.land_asked = True
            raw = str(self._call(self.LAND_PROMPT,
                                 observation.get("image_jpeg_base64")) or "")
            cur_yaw = float(observation["orientation"].get("yaw", 0.0))
            rel = None
            for k, off in (("前", 0.0), ("右", 90.0), ("后", 180.0), ("左", 270.0)):
                if k in raw:
                    rel = off
                    break
            if rel is not None:
                self.land_yaw = (cur_yaw + rel) % 360.0
                print(f"[LAND] step={self.step} 在水里（第 {self.land_n} 拍）→ "
                      f"模型说干地在「{raw.strip()[:4]}」→ 朝 {self.land_yaw:.0f}° 游",
                      flush=True)
            else:
                self.land_yaw = cur_yaw
                print(f"[LAND] step={self.step} 在水里 → 模型答 {raw.strip()[:8]!r}"
                      f"（没给方向）→ 先按当前朝向游", flush=True)
        # ③ 朝方向转正，然后 前进 + 跳
        act = list(FORWARD)
        act[2] = 1
        if self.land_yaw is not None:
            dy = (float(self.land_yaw) - float(observation["orientation"].get("yaw", 0.0))
                  + 540.0) % 360.0 - 180.0
            if abs(dy) > 20.0:
                act[0], act[2] = 0, 0
                act[4] = 12 + max(-3, min(3, int(round(dy / 15.0))))
        return act

    def water_rescue_step(self, observation):
        """水里自检 + 脱困。

        [我] 2026-12-05 定的判据（照原话）：
          低头 90° 看自己脚下
            命中的是**脚层**的水  → 说明人正处在一格水里 → 转身朝来路返回（前进／前进+跳）
            命中的是**头层**的水  → 已经泡在深水里 → 不救，等死重来
        来路是刚才走过的格子，一定上得去。
        返回 None = 不用管/已脱困；返回动作 = 这一拍由脱困接管。
        """
        pos = observation["position"]
        px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        self.water_resc_left = getattr(self, "water_resc_left", 0)
        self.water_resc_stuck = getattr(self, "water_resc_stuck", 0)
        self.water_resc_pos = getattr(self, "water_resc_pos", None)
        self.water_resc_tgt = getattr(self, "water_resc_tgt", None)

        # ① 正在脱困：朝来路那一格走
        if self.water_resc_left > 0:
            tgt = self.water_resc_tgt
            self.water_resc_left -= 1
            if (tgt is None or (cx, cz) == tuple(tgt) or self.water_resc_left <= 0):
                self.water_resc_left, self.water_resc_tgt = 0, None
                print(f"[WATER] step={self.step} 已回到来路 ({cx},{cz}) → 交回原流程",
                      flush=True)
                return None
            tx, tz = tgt[0] + 0.5, tgt[1] + 0.5
            want = math.degrees(math.atan2(-(tx - px), tz - pz)) % 360.0
            cur_yaw = float(observation["orientation"].get("yaw", 0.0))
            dyaw = (want - cur_yaw + 540) % 360 - 180
            if abs(dyaw) > 20.0:
                return self.turn(int(round(dyaw / 15.0)))
            here = (round(px, 2), round(pz, 2))
            if here == self.water_resc_pos:
                self.water_resc_stuck += 1
            else:
                self.water_resc_pos, self.water_resc_stuck = here, 0
            act = list(FORWARD)
            if self.water_resc_stuck >= 3:
                act[2] = 1                      # 前进 + 跳（上岸那一下常常要跳）
            return act

        # ② 没在脱困：每个阶段只自检一次
        if getattr(self, "water_checked", False):
            return None
        pitch = float(observation["orientation"].get("pitch", 0.0))
        if pitch < 80.0:
            act = list(NOOP)
            act[3] = 12 + int(round(self.WATER_LOOK_PITCH / 15.0))   # 18 档 = 低头 90°
            return act
        hit = observation.get("crosshair_hit") or {}
        name = str(hit.get("block_name") or "")
        d = hit.get("block_distance")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        if cur[0] is None:                      # 打空了 → 脚下这列没有方块（虚空/洞），不管
            self.water_checked = True
            return None
        cur = (int(cur[0]), int(cur[1]), int(cur[2]))
        in_water = ("water" in name and d is not None and float(d) <= 2.0)
        if in_water and cur[1] > int(math.floor(py)):
            # 头层的水 = 眼睛已经在深水里 → 不救，等死重来（[我] 2026-12-05 定）
            print(f"[WATER] step={self.step} 低头读到水在头层 {cur}（人已泡深水）"
                  f" → 不救，等死重来", flush=True)
            self.water_checked = True
            return None
        if in_water:
            # 脚层的水 = 人正处在一格水里 → 转身朝来路返回
            self._wmap().note_cell(cx, cz, self.step, water=3)
            tgt = self._trail_target(px, pz)
            if (cx, cz) == tuple(tgt):
                print(f"[WATER] step={self.step} 站在一格水里，但来路找不到可退的格"
                      f" → 先按原流程继续（需人工看）", flush=True)
                self.water_checked = True
                return None
            self.water_resc_tgt = tgt
            self.water_resc_left = self.WATER_RESC_MAX
            self.water_resc_stuck, self.water_resc_pos = 0, None
            print(f"[WATER] step={self.step} 站在一格水里（低头读到 {name}{cur}@{d}）"
                  f"→ 转身朝来路 {tgt} 走回去（最多 {self.WATER_RESC_MAX} 拍）", flush=True)
            return list(NOOP)
        self.water_checked = True
        print(f"[WATER] step={self.step} 脚下不是水（低头读到 {name}{cur}）→ 正常开工",
              flush=True)
        return None

    PAIR_DRY_RING = ((-1, 0), (1, 0), (0, -1), (0, 1),
                     (-1, -1), (-1, 1), (1, -1), (1, 1))

    def pair_dry_step(self, observation):
        """PAIR 必须在「周围一圈都不是水」的空地上进行（[我] 2026-12-05 定）。

        做法：把周围 8 格的**脚层**逐格瞄一眼（每格一次瞄准、到位读准心）。
          任一格命中 water → 这个位置不行：后退 + 跳 一格，重查（最多 4 次）；
          8 格都不是水 → 通过，交给后面的选址流程。
        """
        if getattr(self, "pair_dry_ok", False):
            return None
        pos = observation["position"]
        px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
        # [我] 2026-12-05 定：**只有水边/沼泽才做这一步** —— 地图 8 格内没有水记录就直接开钻。
        if self._wmap().water_near(px, pz, 8.0) <= 0:
            self.pair_dry_ok = True
            print(f"[PAIR] step={self.step} 附近没有水 → 跳过周围扫查，直接开钻", flush=True)
            return None
        cx, cz, y0 = int(math.floor(px)), int(math.floor(pz)), int(math.floor(py))
        hit = observation.get("crosshair_hit") or {}
        name = str(hit.get("block_name") or "")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        i = getattr(self, "pair_dry_i", 0)
        if i >= len(self.PAIR_DRY_RING):
            self.pair_dry_ok = True
            print(f"[PAIR] step={self.step} 周围一圈 {len(self.PAIR_DRY_RING)} 格都不是水"
                  f" → 可以在这儿开钻", flush=True)
            return None
        dx, dz = self.PAIR_DRY_RING[i]
        cell = (cx + dx, y0, cz + dz)
        yb, pb = EnvPerception.aim_at(observation, *cell)
        if yb != 0 or pb != 12:
            return self.aim(yb, pb)
        if cur[0] is not None and "water" in name and \
                (int(cur[0]), int(cur[2])) == (cell[0], cell[2]):
            self.pair_dry_n = getattr(self, "pair_dry_n", 0) + 1
            self.pair_dry_i = 0
            if self.pair_dry_n > 4:
                print(f"[PAIR] step={self.step} 周围一圈总是有水（试了 {self.pair_dry_n} 次）"
                      f" → 不再挑地，按原位开钻（需人工看）", flush=True)
                self.pair_dry_ok = True
                return None
            print(f"[PAIR] step={self.step} 周围一圈有 {name}{cell}"
                  f"（第 {self.pair_dry_n} 次）→ 后退+跳 换个位置再查", flush=True)
            act = list(NOOP)
            act[0], act[2] = 2, 1
            return act
        self.pair_dry_i = i + 1
        return list(NOOP)

    def dig_pair(self, observation):
        # [我] 2026-12-05 定：**顺序硬前提 —— 手里必须有镐（木镐以上）才允许开挖**。
        #   没有镐就先去合成，不许徒手挖（否则"徒手挖两拍→想起没镐→回去"原地弹）。
        _inv0 = self.inv_counts(observation)
        if not any(_inv0.get(k, 0) > 0 for k in ("wooden_pickaxe", "stone_pickaxe",
                                                 "iron_pickaxe", "diamond_pickaxe")):
            print(f"[PAIR] step={self.step} 手里没有镐（木镐以上都没有）→ 不挖，先去合成",
                  flush=True)
            self.dig_probe, self.dig_steps = 0, 0
            self.pair_stage = None
            self.phase = "CRAFT"
            return list(NOOP)

        # [我] 2026-12-05 定：**PAIR 之前也要先上岸** —— 判定用"低头看自己脚下是不是水"，
        #   在水里就问模型干地/岸在哪边、朝那边 前进+跳；上岸了再按 PAIR 的要求做。
        #   （tree54/f24 都是"站的那格是浅水、但准心看着草地"漏掉了，然后在两格水之间来回弹。）
        if int(getattr(self, "dig_probe", 0)) == 0:
            self.land_done = False          # 刚进 PAIR → 重新查一次"是不是在水里"
        act_land = self.land_step(observation)
        if act_land is not None:
            return act_land
        hit = observation.get("crosshair_hit") or {}
        name, dist = hit.get("block_name"), hit.get("block_distance")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        px, py, pz = observation["position"]
        y = py
        inv = self.inv_counts(observation)
        cob, need = inv.get("cobblestone", 0), self.cobble_need(observation)

                # ---- 首帧初始化 ----
        if self.dig_probe == 0:
            self.dig_probe = 1
            self.dig_steps = 0
            self.dig_y0 = y
            self.pair_stage = "SITE"
            self.pair_align = 0
            self.pair_align_rounds = 0
            self.handoff_try = 0         # 交接①「回到格中心」已挪几步
            # ---- SITE：找一块「能自由横移的 2 格空腔」再对齐（[我] 2026-11-18）----
            self.site_stage = "CENTER"   # CENTER→PITCH→YAW→FACE→HEAD→FEET→MOVE
            self.site_yaw = 0.0          # 轴对齐后的基准朝向（90° 的倍数）
            self.site_k = 0              # 顺时针第几个方向（0 前 / 1 右 / 2 后 / 3 左）
            self.site_dir = (0, 0)       # 选中的方向单位向量（轴向）
            self.site_head = None        # 该方向「头层」那格
            self.site_feet = None        # 该方向「脚层」那格
            self.site_floor = None       # 该方向「两格再往下一格」= 要挖的第二格
            self.site_clear = None       # 正在打掉的无碰撞方块
            self.site_clears = 0         # 本方向已清掉几块
            self.site_boundary = 0.0     # 要站上去的交界坐标（交界轴的绝对坐标）
            self.site_base_yaw = 0.0     # 交给 ALIGN 的基准朝向（垂直交界轴）
            self.site_rounds = 0         # 4 方向全败的轮数（兜底待补）
            self.water_checked = False   # [我] 2026-12-05：水里自检做过没有（每个阶段一次）
            self.pair_dry_ok = False     # [我] 2026-12-05：周围一圈是不是查过不是水
            self.pair_dry_i = 0          # 环检查到第几格（8 格一圈）
            self.pair_dry_n = 0          # 这一处"周围有水"被抓到第几次
            self.water_resc_left = 0     # 水里脱困还要走几拍（0 = 没在脱困）
            self.water_resc_tgt = None   # 脱困目标 = 来路那一格
            self.water_resc_stuck = 0    # 脱困时连续几拍没挪动（→ 前进+跳）
            self.water_resc_pos = None
            # [我] 2026-11-18：某方向只被树叶挡着时先记下来，4 个方向扫完再回头清
            self.site_leaf = []          # 树叶候选：[(方向序号, 方向向量)]，按读取顺序
            self.site_leaf_i = 0         # 复查到第几个候选
            self.site_leaf_mode = False  # True = 正在「回头清树叶」阶段
            self.pair_side = 1
            self.pair_mine = 0
            self.pair_wait = 0
            self.pair_last_y = y
            self.pair_pitch_deg = PAIR_SIDE_PITCH
            self.pair_retry = 0
            self.pair_base_yaw = None
            self.pair_slot_y = None
            self.pair_target = None
            self.pair_target2 = None
            self.pair_block = None
            self.pair_blockers = 0
            gx, gz = self.pair_frac(observation["position"])
            print(f"[PAIR] step={self.step} 进入两格交界下挖 y={y:.2f} 需圆石={need} "
                  f"pos=({px:.2f},{py:.2f},{pz:.2f}) 残差=({gx:+.2f},{gz:+.2f}) "
                  f"列={self.pair_col(observation)} 手持={self.equipped_name(observation)}",
                  flush=True)

        # ---- 0 · 水里脱困（[我] 2026-12-05 定：转身朝来路，前进／前进+跳 返回）----
        #   人只要被判定"站进水里"，就**顺着来时的路走回去**，不要再往水里钻：
        #   来路是刚才走过的格子，一定上得去。树阶段那套（水门）是同一思路，这里是
        #   老链路用的公共版本（dig_pair 先接上；以后哪个阶段需要就调这个函数）。
        _act_w = self.water_rescue_step(observation)
        if _act_w is not None:
            return _act_w

        # ---- 0.5 · 空地挑选（[我] 2026-12-05 定：PAIR 一定要在「周围一圈不是水」的空地上做）----
        _act_d = self.pair_dry_step(observation)
        if _act_d is not None:
            return _act_d

        # ---- 到达目标深度：先做「交接三步」再进矿道（[我] 2026-11-18 定）----
        # 为什么必须有：PAIR 结束时人**按要求停在两格交界上**（身体跨两列），
        # 而水平矿道的前提是「人站在某一列的正中，floor() 就是唯一那一列」。
        # 衔接不统一 → 矿道只挖一侧那列、另一侧还站着墙 → 前进被挡（实测烧了 6046 步）。
        # 交接三步：① 横移回 floor() 那格中心 ② 平视 ③ 朝向吸附到最近的 90° 倍数
        #          （保持正负方向不变 —— 该轴即「与交界线平行」那一轴）
        if y <= PAIR_TARGET_Y:
            if self.pair_stage not in PAIR_HANDOFF:
                self.iron_done = True
                self.iron_ready = True
                print(f"[PAIR] 到达目标深度 y={y:.2f}（目标 {PAIR_TARGET_Y}）→ 先做交接三步",
                      flush=True)
                self.tun_stage = None
                self.handoff_try = 0
                self.pair_stage = "HANDOFF_C"
                return list(NOOP)
            act = self.pair_handoff(observation)
            if act is not None:
                return act
            print(f"[PAIR] 交接完成 → 转水平矿道", flush=True)
            self.phase = "TUNNEL"
            return list(NOOP)
        # [我] 2026-11-17：只在「整轮刚跑完、人还跨在两格中央」时才允许退出 PAIR
        # 去放工作台/合成；否则人会在半挖状态下掉进一格，再也跨不回交界。
        if need > 0 and cob >= need and self.pair_cycle_done:
            print(f"[PAIR] 圆石 {cob}/{need}、且整轮刚跑完 → 转合成", flush=True)
            self.phase = "CRAFT"
            self.pair_cycle_done = False
            return list(NOOP)
        self.dig_steps += 1
        if self.dig_steps > PAIR_MAX_STEPS:
            print(f"[PAIR] 步数上限 y={y:.2f} 圆石={cob} → 停", flush=True)
            self.mark_dig_failed()
            return list(NOOP)

        # ---- 装备：手里必须是最好的那把镐（石 > 木；合出石镐后自动换掉木镐）----
        act_equip = self.ensure_pickaxe(observation)
        if act_equip is not None:
            return act_equip
        if self.best_pickaxe(observation)[1] is None:
            self.phase = "CRAFT"
            return list(NOOP)

        # ================== ⓪ SITE：先站进「可自由横移的 2 格空腔」==================
        if self.pair_stage == "SITE":
            act = self.site_step(observation)
            if act is not None:
                return act
            self.pair_base_yaw = self.site_base_yaw
            self.pair_stage, self.pair_align = "ALIGN", 0
            self.pair_align_rounds = 0
            return list(NOOP)

        # ================== ① ALIGN：站到两格交界 ==================
        # 几何：一个轴落在方块边界（0.0，AABB 跨两列），另一轴落在格中心（0.5，只占一列）。
        # 这样两层两格挖完人就掉 1 格；两轴都在边界上会跨 4 格、得挖 4 格才掉。
        # 交界轴选「横向轴」（垂直当前朝向那一轴）—— 因为邻列就是横向转 90° 挖出来的。
        if self.pair_stage == "ALIGN":
            yaw = observation["orientation"]["yaw"]
            if self.pair_base_yaw is None:
                snap = (round(yaw / 90.0) * 90.0) % 360      # 首次：摆到最近的 90° 倍数
            else:
                snap = self.pair_base_yaw                    # 之后：一律摆回基准朝向
            dyaw = (snap - yaw + 540) % 360 - 180
            if abs(dyaw) > 8:
                yb = max(-12, min(12, int(round(dyaw / 15))))
                print(f"[PAIR] step={self.step} 摆回基准朝向 yaw {yaw:.0f}° → {snap:.0f}°",
                      flush=True)
                return self.turn(yb)
            self.pair_base_yaw = snap

            gx, gz = self.pair_frac(observation["position"])
            side_axis, front_axis = self.pair_axes(observation)
            side_gap = (gx if side_axis == 0 else gz) - PAIR_TARGET_FRAC
            front_frac = (gx if front_axis == 0 else gz)
            # 非交界轴只要求「别压在方块边界附近」：|frac| ≥ 0.30 → AABB 只占一列。
            # 原来死要求 frac = +0.5，可 +0.5 和 −0.5 都是格中心，
            # 站在 −0.5 时会白走整整一格，走到半路 −0.3 又被判成没对齐（实测卡死 66 次）。
            need_front = max(0.0, PAIR_EDGE_SAFE - abs(front_frac))
            front_gap = -need_front if front_frac >= 0 else need_front   # 正=该轴还差多少

            if need_front == 0.0 and abs(side_gap) <= PAIR_ALIGN_TOL:
                print(f"[PAIR] step={self.step} 已站交界 横向{'x' if side_axis == 0 else 'z'}"
                      f"残差={side_gap:+.2f} 前向离边界={abs(front_frac):.2f} "
                      f"pos=({px:.2f},{pz:.2f}) → 低头看脚下", flush=True)
                self.pair_stage, self.pair_mine = "LOOK", 0
                self.pair_align_rounds = 0
                return list(NOOP)

            if self.pair_align >= PAIR_ALIGN_MAX:
                # 用户定死：必须「对齐稳定后」才允许施工，绝不硬挖。
                # 一轮对齐用尽 → 重新来一轮；连续 PAIR_ALIGN_ROUNDS 轮都不行才停手。
                self.pair_align_rounds += 1
                if self.pair_align_rounds >= PAIR_ALIGN_ROUNDS:
                    print(f"[PAIR] step={self.step} 对齐 {self.pair_align_rounds} 轮仍不成 "
                          f"横向={side_gap:+.2f} 前向={front_gap:+.2f} → 停手（不硬挖）",
                          flush=True)
                    self.mark_dig_failed()
                    return list(NOOP)
                self.pair_align = 0
                print(f"[PAIR] step={self.step} 对齐一轮用尽 横向={side_gap:+.2f} "
                      f"前向={front_gap:+.2f} → 再来一轮 "
                      f"({self.pair_align_rounds}/{PAIR_ALIGN_ROUNDS})", flush=True)
                return list(NOOP)
            self.pair_align += 1
            if abs(side_gap) > PAIR_ALIGN_TOL:
                print(f"[PAIR] step={self.step} 横向平移 {'x' if side_axis == 0 else 'z'} "
                      f"残差={side_gap:+.2f}（第 {self.pair_align} 步）", flush=True)
                return self.pair_strafe(observation, side_axis, side_gap)
            print(f"[PAIR] step={self.step} 前向微调 离边界={abs(front_frac):.2f} "
                  f"还差={need_front:+.2f}（第 {self.pair_align} 步）", flush=True)
            return self.pair_forward(observation, front_gap, front_axis)

        # ================== ② 低头 90°，锁定「正站着的方块」 ==================
        if self.pair_stage == "LOOK":
            pb = self.pitch_action(observation, PAIR_DOWN_PITCH)
            if pb != 12:
                return [0, 0, 0, pb, 12, 0, 0, 0]
            if name is None or name in NO_HIT:
                print(f"[PAIR] step={self.step} 脚下是空气({name}) → 等落地", flush=True)
                self.pair_stage, self.pair_wait = "DROP", PAIR_SETTLE
                self.pair_last_y = y
                return list(NOOP)
            self.pair_target = (int(cur[0]), int(cur[1]), int(cur[2]))
            self.pair_target2 = self.pair_second_block(observation, self.pair_target)
            self.pair_blockers = 0        # 每层重新计数
            self.pair_slot_y = int(cur[1])   # 本列这一层的 y
            self.pair_mine = 0
            self.pair_layer_y = y          # 本层开挖前的 y，用来判断「真的掉下去 1 格」
            self.pair_stage = "MINE"
            print(f"[PAIR] step={self.step} 第一格 {name}@{dist:.2f} 格={self.pair_target} "
                  f"（脚下实拍，非估算）｜第二格由几何算出={self.pair_target2}", flush=True)
            return [0, 0, 0, 12, 12, 3, 0, 0]

        self.pair_cycle_done = False
        if self.pair_stage == "MINE":
            if cur == self.pair_target and self.pair_mine < PAIR_MINE_MAX:
                self.pair_mine += 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[PAIR] step={self.step} 本列那格已破（{self.pair_mine} 步）→ 复核脚下",
                  flush=True)
            self.pair_stage = "CHECK"
            return list(NOOP)

        # ================== ④ 防卫检验：看刚挖掉那格的**正下方** ==================
        # 用坐标对准「那一格的下方」，不用低头 90° 直下 ——
        # 人站在方块边界上，90° 射线正压在边界线上，命中哪一格由浮点决定，不可靠。
        if self.pair_stage == "CHECK":
            below = (self.pair_target[0], self.pair_target[1] - 1, self.pair_target[2])
            yb, pb = EnvPerception.aim_at(observation, *below)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            if name in ("lava", "water") or name is None or name in NO_HIT:
                # [我] 2026-12-05 定：这里**只报一个危险、什么也不做，照常往下挖**
                #   （不再 mark_dig_failed 停手；点位上做"先回中心再换边"那套来不及了）
                print(f"[PAIR] step={self.step} 第一格下方是 {name} → 记一次危险"
                      f"（不停手，继续往下挖）", flush=True)
                self._wmap().note_cell(int(self.pair_target[0]), int(self.pair_target[2]),
                                   self.step, danger=1)
                self.pair_stage, self.pair_mine = "AIM_SIDE", 0
                return list(NOOP)
            print(f"[PAIR] step={self.step} 第一格 {self.pair_target} 下方 {name}@{dist:.2f} "
                  f"实心 → 直接指向第二格 {self.pair_target2}", flush=True)
            self.pair_stage, self.pair_mine = "AIM_SIDE", 0
            return list(NOOP)

        # ================== ⑤ 指向第二格：挖到挡路的就先清掉，一直到本层两格都通 =====
        if self.pair_stage == "AIM_SIDE":
            if self.pair_target2 is None:
                print(f"[PAIR] step={self.step} 第二格坐标未知 → 回对齐", flush=True)
                self.pair_stage = "ALIGN"
                return list(NOOP)
            if self.pair_blockers > PAIR_BLOCKER_MAX:
                print(f"[PAIR] step={self.step} 挡路块已清 {self.pair_blockers} 块仍通不了 → 停手",
                      flush=True)
                self.mark_dig_failed()
                return list(NOOP)
            yb, pb = EnvPerception.aim_at(observation, *self.pair_target2)
            if yb != 0 or pb != 12:
                print(f"[PAIR] step={self.step} 指向第二格 {self.pair_target2} "
                      f"yaw{yb:+d}格 pitch{pb - 12:+d}格", flush=True)
                return self.aim(yb, pb)
            # 已经摆到位 → 看准心实际落在哪一格，据此决定「挖」还是「本层已通」
            if cur[0] is not None and name is not None and name not in NO_HIT:
                hy = int(cur[1])
                if hy >= self.pair_slot_y:
                    # 本层或更高的实心块：要么就是第二格，要么是压在上面的挡路块 —— 都得挖
                    tag = "第二格" if tuple(cur) == self.pair_target2 else "挡路块"
                    self.pair_block = (int(cur[0]), hy, int(cur[2]))
                    self.pair_mine = 0
                    self.pair_stage = "MINE_SIDE"
                    print(f"[PAIR] step={self.step} {tag} {name}@{dist:.2f} 格={self.pair_block}"
                          f" → 开挖（本层 y={self.pair_slot_y}）", flush=True)
                    return [0, 0, 0, 12, 12, 3, 0, 0]
                print(f"[PAIR] step={self.step} 准心已低到 y={hy}（本层 {self.pair_slot_y}）"
                      f"→ 本层两格已通，复位等下落", flush=True)
                self.pair_stage = "RESET"
                return list(NOOP)
            print(f"[PAIR] step={self.step} 准心是 {name} → 本层两格已通，复位等下落",
                  flush=True)
            self.pair_stage = "RESET"
            return list(NOOP)

        if self.pair_stage == "MINE_SIDE":
            if cur == self.pair_block and self.pair_mine < PAIR_MINE_MAX:
                self.pair_mine += 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            if self.pair_mine >= PAIR_MINE_MAX:
                print(f"[PAIR] step={self.step} 这一格打了 {self.pair_mine} 步还没破 → 停手",
                      flush=True)
                self.mark_dig_failed()
                return list(NOOP)
            if self.pair_block != self.pair_target2:
                self.pair_blockers += 1
                print(f"[PAIR] step={self.step} 挡路块 {self.pair_block} 已破"
                      f"（{self.pair_mine} 步，累计 {self.pair_blockers}/{PAIR_BLOCKER_MAX}）"
                      f" → 重新对准第二格", flush=True)
            else:
                print(f"[PAIR] step={self.step} 第二格已破（{self.pair_mine} 步）→ 视角复位",
                      flush=True)
                self.pair_stage = "RESET"
                return list(NOOP)
            self.pair_stage = "AIM_SIDE"
            return list(NOOP)

        # ================== ⑥ 视角复位（俯仰回 90°、朝向回基准）==================
        if self.pair_stage == "RESET":
            yaw_now = observation["orientation"]["yaw"]
            snap = self.pair_base_yaw if self.pair_base_yaw is not None else yaw_now
            dyaw = (snap - yaw_now + 540) % 360 - 180
            pb = self.pitch_action(observation, PAIR_DOWN_PITCH)
            if abs(dyaw) > 8 or pb != 12:
                yb = 0 if abs(dyaw) <= 8 else max(-12, min(12, int(round(dyaw / 15))))
                print(f"[PAIR] step={self.step} 视角复位 yaw{dyaw:+.0f}° "
                      f"pitch→{PAIR_DOWN_PITCH}°", flush=True)
                return self.aim(yb, pb)
            self.pair_stage, self.pair_wait = "DROP", PAIR_SETTLE
            return list(NOOP)

        # ================== ⑤ 等下落 1 格 → 下一层 ==================
        if self.pair_stage == "DROP":
            if self.pair_layer_y is not None and y <= self.pair_layer_y - 0.4:
                self.dig_y0 = y
                self.pair_retry = 0
                # 用户定死：施工开始后人不横移 → 交界关系天然保持，不必每层重新对齐。
                # 只做一次廉价残差校验，真漂了才回 ALIGN。
                gx, gz = self.pair_frac(observation["position"])
                side_axis, front_axis = self.pair_axes(observation)
                side_gap = (gx if side_axis == 0 else gz) - PAIR_TARGET_FRAC
                front_frac = (gx if front_axis == 0 else gz)
                need_front = max(0.0, PAIR_EDGE_SAFE - abs(front_frac))
                if need_front == 0.0 and abs(side_gap) <= PAIR_ALIGN_TOL:
                    self.pair_cycle_done = True     # 整轮跑完，人仍跨在两格中央
                    self.pair_stage, self.pair_mine = "LOOK", 0
                    print(f"[PAIR] step={self.step} 落到 y={y:.2f} 圆石={cob} → 下一层"
                          f"（交界保持 横向{side_gap:+.2f} 前向离边界{abs(front_frac):.2f}，免对齐）",
                          flush=True)
                else:
                    self.pair_stage, self.pair_align = "ALIGN", 0
                    print(f"[PAIR] step={self.step} 落到 y={y:.2f} 但残差漂了 "
                          f"横向{side_gap:+.2f} 前向离边界{abs(front_frac):.2f} → 重新对齐",
                          flush=True)
                return list(NOOP)
            if self.pair_wait > 0:
                self.pair_wait -= 1
                return list(NOOP)
            # 两格都空了却没下落 → 站位没对上（可能还踩在第三格上）→ 重新对齐再挖。
            # 绝不"换边去挖第三列"：那会把井挖成 3 格宽，且破坏「两格交界」这个前提。
            self.pair_retry += 1
            if self.pair_retry > PAIR_DROP_RETRY:
                print(f"[PAIR] step={self.step} 连续 {self.pair_retry} 次没下落(y={y:.2f}) "
                      f"→ 停手", flush=True)
                self.mark_dig_failed()
                return list(NOOP)
            print(f"[PAIR] step={self.step} 没下落(y={y:.2f}) → 重新对齐再挖 "
                  f"({self.pair_retry}/{PAIR_DROP_RETRY})", flush=True)
            self.pair_stage, self.pair_align = "ALIGN", 0
            return list(NOOP)

        # 兜底：状态异常就回对齐，绝不静默空转
        print(f"[PAIR] step={self.step} 未知子状态 {self.pair_stage} → 回 ALIGN", flush=True)
        self.pair_stage = "ALIGN"
        return list(NOOP)

    # ======================================================================
    # 【工作台事务】TABLE —— 井里放工作台的正确做法（用户方案 2026-11-11）
    #
    #   ① ALIGN   平移到「一格的正中心」站好（井里两格，人只占其中一格）
    # ======================================================================
    #  ⑧ SMELT —— 熔炼 → 铁锭 → 铁镐（[我] 2026-11-17 口述流程）
    #  源码判据（镜像内 Malmo：NearbySmeltCommandsImplementation + CraftingHelper）：
    #   · action[5]=4 且 [6]=239(iron_ingot) → 环境派发 smeltNearby
    #   · 门槛：头部到熔炉方块中心 ≤5 格且在视野（水平 ±35°、垂直 ±21.9°）→ 必须先瞄准
    #   · 熔炼**瞬时完成**（源码注释："returns instantly, disregarding cooking times"）
    #   · 原料从背包扣、燃料也从背包扣（每次 200 tick；木板 300 tick/块 → 3 锭要 2 块）
    #   · 产物直接进背包 → 环境里不存在「把矿石/木板塞进熔炉再等 10 秒」这套
    #  ① AIM 对准熔炉 → ② BURN 一次一发 craft[239] → ③ BREAK 破坏回收熔炉
    #  → ④ TABLE 把工作台放到熔炉原位 → ⑤ PICK craft[146] 铁镐
    # ======================================================================
    SMELT_NEED = 3
    SMELT_COOK_TICKS = 200      # TileEntityFurnace.getCookTime()
    PLANK_TICKS = 300           # 木板燃烧时间
    STICK_TICKS = 100

    @staticmethod
    def hit_face_normal(observation, cell):
        """已知准心命中 cell 时，反推「命中的是哪一个面」，返回朝外的法线。

        原理（[我] 2026-11-17 定）：MC 的放置落点 = 命中格 + 命中面法线。
        所以只要能算出法线，就能判断「瞄准这一格放置，会落到哪一格」。
        这里用眼位 + 当前朝向做射线-方块求交，取进入参数最大的那个轴，
        法线 = 与该轴射线方向相反的方向。
        """
        px, py, pz = observation["position"]
        eye = (px, py + 1.62, pz)
        yaw = math.radians(observation["orientation"]["yaw"])
        pitch = math.radians(observation["orientation"]["pitch"])
        d = (-math.sin(yaw) * math.cos(pitch),
             -math.sin(pitch),
             math.cos(yaw) * math.cos(pitch))
        lo = (cell[0], cell[1], cell[2])
        hi = (cell[0] + 1.0, cell[1] + 1.0, cell[2] + 1.0)
        best_t, axis, sign = -1e9, None, 0
        for a in range(3):
            if abs(d[a]) < 1e-9:
                continue
            t1 = (lo[a] - eye[a]) / d[a]
            t2 = (hi[a] - eye[a]) / d[a]
            t_near = min(t1, t2)        # 进入这一层薄板的参数
            # 进入 AABB 的那一面 = 「各轴 t_near 里最大的那个轴」
            if t_near > best_t:
                best_t, axis, sign = t_near, a, (-1 if d[a] > 0 else 1)
        if axis is None:
            return None
        n = [0, 0, 0]
        n[axis] = sign
        return tuple(n)

    def place_face_order(self, observation, target):
        """由「人眼位置 → 目标格中心」的方向，推算该瞄哪一个面（不用瞎扫）。

        原理：要把方块放进 T，必须打中 T **对面那一侧**邻居的、朝向 T 的那一面。
        所以取 d = T中心 − 眼睛，按 |d| 分量从大到小排序，逐轴取「指向 T 的那一侧」
        邻居 N = T + n（n 是轴单位向量），射线就会先穿过 T 再撞到 N，落点必然是 T。
        只有 N 不是实心（准心没命中它）时，才退到次大的轴。
        """
        px, py, pz = observation["position"]
        eye = (px, py + 1.62, pz)
        c = (target[0] + 0.5, target[1] + 0.5, target[2] + 0.5)
        d = (c[0] - eye[0], c[1] - eye[1], c[2] - eye[2])
        order = sorted(range(3), key=lambda a: -abs(d[a]))
        faces = []
        for a in order:
            if abs(d[a]) < 1e-6:
                continue
            n = [0, 0, 0]
            n[a] = 1 if d[a] > 0 else -1
            n = tuple(n)
            faces.append(((target[0] + n[0], target[1] + n[1], target[2] + n[2]), n))
        # 剩下的轴也补上（万一三个轴都不满足）
        for n in ((0, 0, -1), (0, 0, 1), (-1, 0, 0), (1, 0, 0), (0, -1, 0), (0, 1, 0)):
            f = (target[0] + n[0], target[1] + n[1], target[2] + n[2])
            if all(f != g for g, _ in faces):
                faces.append((f, n))
        return faces

    @staticmethod
    def body_cells(observation):
        """玩家身体占的两格（脚格 + 头格）：这两格放不进方块。"""
        px, py, pz = observation["position"]
        cx, cz = int(math.floor(px)), int(math.floor(pz))
        y0 = int(math.floor(py))
        return {(cx, y0, cz), (cx, y0 + 1, cz)}

    def plan_place_target(self, observation, target, cur, name):
        """在 6 个邻居里找一个「瞄准它就能把方块放进 target」的面。

        返回 (face_cell, ok)；ok=True 表示当前准心已经停在正确的面上，
        可以直接发放置动作（因为落点必然 = target）。
        """
        if target in self.body_cells(observation):
            return None, False          # 自己身上放不了方块
        for face, n in self.place_face_order(observation, target):
            if cur == face and name not in NOT_PLACE_ON \
                    and name not in (None, "lava", "water"):
                nrm = self.hit_face_normal(observation, face)
                if nrm is not None and (face[0] + nrm[0], face[1] + nrm[1],
                                        face[2] + nrm[2]) == target:
                    return face, True
        return None, False

    # ================= ⑨ 火把支线（矿道里挖到煤就立刻做）=================
    def torch_task(self, observation):
        """挖到煤 → 合 1 次火把 → 在脚下放一根 → 切回石镐。

        返回动作；返回 None 表示「现在不该做/已经做完」，交回原来的流程。
        （铁镐一到手本局即结束，所以火把必须抢在铁镐之前完成）
        """
        inv = self.inv_counts(observation)
        if self.torch_stage is None:
            if inv.get("coal", 0) < 1 or inv.get("torch", 0) >= 1:
                return None                      # 没煤 或 已经有火把
            if inv.get("stick", 0) < 1:
                return None
            self.torch_stage = "CRAFT"
            print(f"[TORCH] step={self.step} 挖到煤 → 合火把（煤 {inv.get('coal')} + "
                  f"木棍 {inv.get('stick')}）", flush=True)

        if self.torch_stage == "CRAFT":
            self.torch_stage = "VERIFY"
            self.smelt_try = 0
            return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["torch"], 0]

        if self.torch_stage == "VERIFY":
            if inv.get("torch", 0) >= 1:
                print(f"[TORCH] step={self.step} 火把到手（{inv.get('torch')} 支）"
                      f" → 在脚下放一根", flush=True)
                self.torch_stage = "PLACE"
                return list(NOOP)
            self.smelt_try = getattr(self, "smelt_try", 0) + 1
            if self.smelt_try > 3:
                print(f"[TORCH] step={self.step} 火把合不出来 → 放弃支线", flush=True)
                self.torch_stage = "DONE"
                return None
            return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["torch"], 0]

        if self.torch_stage == "PLACE":
            slot = self.slot_of(observation, "torch")
            if slot is None:
                self.torch_stage = "EQUIP"
                return list(NOOP)
            px, py, pz = observation["position"]
            cx, cz = int(math.floor(px)), int(math.floor(pz))
            floor = (cx, int(math.floor(py)) - 1, cz)     # 脚下方块：火把放到它顶面
            yb, pb = EnvPerception.aim_at(observation, *floor)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            hit = observation.get("crosshair_hit") or {}
            cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
                   hit.get("traced_block_z"))
            if cur != floor:
                return list(self.turn(1))
            print(f"[TORCH] step={self.step} 对准脚下 {floor} → 放置火把", flush=True)
            self.torch_stage = "EQUIP"
            return [0, 0, 0, 12, 12, 6, 0, int(slot)]

        if self.torch_stage == "EQUIP":
            act = self.ensure_pickaxe(observation)        # 切回石镐继续挖矿
            if act is not None:
                return act
            print(f"[TORCH] step={self.step} 已切回石镐 → 继续原流程", flush=True)
            self.torch_stage = "DONE"
            return None

        return None

    def smelt_burn_ticks(self, inv):
        """背包里的总燃烧时间（tick）。"""
        return (inv.get("planks", 0) * self.PLANK_TICKS
                + inv.get("stick", 0) * self.STICK_TICKS
                + inv.get("log", 0) * self.PLANK_TICKS
                + inv.get("log2", 0) * self.PLANK_TICKS)

    def smelt_task(self, observation):
        inv = self.inv_counts(observation)
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        cur = (int(cur[0]), int(cur[1]), int(cur[2])) if cur[0] is not None \
            else (None, None, None)

        if self.smelt_stage is None:
            self.smelt_stage, self.smelt_ok = "AIM", 0
            self.smelt_try, self.smelt_pending, self.smelt_steps = 0, False, 0
            print(f"[SMELT] step={self.step} 开始：熔炉={self.furnace_pos} "
                  f"铁矿={inv.get('iron_ore', 0)} 木板={inv.get('planks', 0)} "
                  f"燃料={self.smelt_burn_ticks(inv)}tick", flush=True)

        # 段内步数上限：不设上限会像上一局那样空转到局末（[我] 2026-11-17）
        self.smelt_steps = getattr(self, "smelt_steps", 0) + 1
        if self.smelt_steps > 300:
            return self._smelt_give_up("熔炼段超过 300 步没做完")

        tgt = self.furnace_pos

        # ---- 0 · 每次熔炼后核对：铁锭有没有真的多出来 ----
        if self.smelt_pending:
            self.smelt_pending = False
            got = inv.get("iron_ingot", 0)
            if got > self.smelt_ok:
                self.smelt_ok = got
                print(f"[SMELT] step={self.step} 熔炼成功 → 铁锭 {got}/{self.SMELT_NEED}"
                      f"（铁矿剩 {inv.get('iron_ore', 0)}，燃料剩 "
                      f"{self.smelt_burn_ticks(inv)}tick）", flush=True)
            else:
                self.smelt_try += 1
                print(f"[SMELT] step={self.step} 熔炼没生效（铁锭仍 {got}，第 "
                      f"{self.smelt_try} 次）", flush=True)
                if self.smelt_try >= 4:
                    return self._smelt_give_up("连续熔炼无效")

        # ---- 1 · AIM：把准心对准熔炉（附近 + 在视野 是环境认这张炉子的条件）----
        if self.smelt_stage == "AIM":
            if tgt is None:
                return self._smelt_give_up("没有熔炉坐标")
            yb, pb = EnvPerception.aim_at(observation, *tgt)
            if (yb != 0 or pb != 12) and self.smelt_try < 12:
                self.smelt_try += 1
                return self.aim(yb, pb)
            self.smelt_try = 0
            if cur != tgt or name != "furnace":
                print(f"[SMELT] step={self.step} 准心不在熔炉上（{name}{cur} 期望 {tgt}）"
                      f" → 继续瞄", flush=True)
                act = self._tun_face(observation, observation["orientation"]["yaw"], 0.0)
                return act if act is not None else list(NOOP)
            print(f"[SMELT] step={self.step} 已对准熔炉 {tgt}", flush=True)
            # 工作台还在背包 → 先放它（否则会被当燃料烧掉）；已放好就直接熔炼
            if self.slot_of(observation, "crafting_table") is not None \
                    and SMELT_PREPLACE_TABLE and not self.smelt_skip_preplace:
                print(f"[SMELT] step={self.step} 先把工作台放好再熔炼", flush=True)
                self.smelt_stage, self.smelt_try = "TABLE_PRE", 0
                # 工作台落点状态机（[我] 2026-11-18）：熔炉占矿格，台子放空腔另一格
                self.tblpre_i, self.tblpre_face = 0, 0
                self.tblpre_aim, self.tblpre_pending = 0, False
                self.tblpre_dig, self.tblpre_mine = None, 0
            else:
                self.smelt_stage, self.smelt_try = "ORDER", 0
            return list(NOOP)

        # ---- 1c2 · TABLE_PRE：把工作台放进空腔的另一格（原先没有实现 → 会死转）----
        if self.smelt_stage == "TABLE_PRE":
            act = self._smelt_table_pre(observation, cur, name, tgt)
            if act is not None:
                return act

        # ---- 1d · FINDTABLE：工作台离开背包后用准心实测它落在哪一格 ----        # （[我] 2026-11-17：放置的目标格是按坐标猜的，实测会偏一格；只信准心）
        if self.smelt_stage == "FINDTABLE":
            if cur[0] is not None and name == "crafting_table":
                self.table_at = tuple(cur)
                print(f"[SMELT] step={self.step} 准心实测到工作台在 {self.table_at}"
                      f" → 回熔炉继续", flush=True)
                self.smelt_stage, self.smelt_try = "AIM", 0
                return list(NOOP)
            fx, fy, fz = tgt
            scan = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1, 2):
                    for dz in (-1, 0, 1):
                        scan.append((fx + dx, fy + dy, fz + dz))
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    scan.append((int(math.floor(observation["position"][0])) + dx,
                                 int(math.floor(observation["position"][1])) + 1,
                                 int(math.floor(observation["position"][2])) + dz))
            i = self.smelt_try
            if i < len(scan):
                self.smelt_try = i + 1
                yb, pb = EnvPerception.aim_at(observation, *scan[i])
                return self.aim(yb, pb)
            print(f"[SMELT] step={self.step} 扫完周围没找到工作台 → 退出熔炼段",
                  flush=True)
            return self._smelt_give_up("找不到工作台")


        # ---- 1c · ORDER：只把「木板」换到最前（[我] 2026-11-17）----
        # 燃料只用木板：3 块 = 900 tick，熔 3 铁（600）+ 烧木炭（200）都够，
        # 木镐/木棍/原木一律不动。equip 会与「当前手持格」互换，
        # 木板换进去后原木自然被挤到后面（只要木板原本不在原木后面就会换过来）。
        if self.smelt_stage == "ORDER":
            if self.smelt_try == 0:
                order = [(x.get("slot"), x.get("item_id"))
                         for x in (observation.get("inventory") or [])]
                print(f"[SMELT] step={self.step} 熔炼前背包顺序 {order}", flush=True)
                self.smelt_try = 1
            ps = self.slot_of(observation, "planks")
            if ps is None:
                print(f"[SMELT] step={self.step} 没有木板 → 直接熔炼（燃料只能烧别的）",
                      flush=True)
                self.smelt_stage, self.smelt_try = "BURN", 0
                return list(NOOP)
            ls = self.slot_of(observation, "log")
            if ls is None:
                ls = self.slot_of(observation, "log2")
            if ps > 0:
                print(f"[SMELT] step={self.step} equip 木板（{ps} 号格）→ 让它排最前当燃料"
                      f"（原木在 {ls} 号格）", flush=True)
                return [0, 0, 0, 12, 12, 5, 0, int(ps)]
            print(f"[SMELT] step={self.step} 木板已在手持格（原木在 {ls} 号格）"
                  f" → 开始熔炼", flush=True)
            self.smelt_stage, self.smelt_try = "BURN", 0
            return list(NOOP)

        # ---- 2 · BURN：每次只发一次 craft[239]（一次性动作，绝不能连发）----
        if self.smelt_stage == "BURN":
            if inv.get("iron_ingot", 0) >= self.SMELT_NEED:
                print(f"[SMELT] step={self.step} 铁锭够了 "
                      f"{inv.get('iron_ingot', 0)}/{self.SMELT_NEED} → 破坏熔炉回收",
                      flush=True)
                self.smelt_stage, self.smelt_try = "STICK", 0
                return list(NOOP)
            if inv.get("iron_ore", 0) < 1:
                print(f"[SMELT] step={self.step} 铁矿用完（铁锭 "
                      f"{inv.get('iron_ingot', 0)}/{self.SMELT_NEED}）→ 转破坏熔炉",
                      flush=True)
                self.smelt_stage, self.smelt_try = "STICK", 0
                return list(NOOP)
            if self.smelt_burn_ticks(inv) < self.SMELT_COOK_TICKS:
                print(f"[SMELT] step={self.step} 燃料不够（{self.smelt_burn_ticks(inv)} "
                      f"< {self.SMELT_COOK_TICKS} tick）→ 转破坏熔炉", flush=True)
                self.smelt_stage, self.smelt_try = "STICK", 0
                return list(NOOP)
            self.smelt_pending = True
            print(f"[SMELT] step={self.step} 发一次熔炼 craft[239]", flush=True)
            return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["iron_ingot"], 0]

        # ---- 3 · BREAK：破坏熔炉回收（同一格马上要放工作台）----
        if self.smelt_stage == "BREAK":
            if cur == tgt and name == "furnace":
                self.smelt_try += 1
                if self.smelt_try > 120:
                    print(f"[SMELT] step={self.step} 熔炉打不掉 → 直接去放工作台",
                          flush=True)
                    self.smelt_stage, self.smelt_try = "TABLE", 0
                    return list(NOOP)
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[SMELT] step={self.step} 熔炉已回收（背包熔炉="
                  f"{inv.get('furnace', 0)}）→ 工作台在 {self.table_at}，合木棍/铁镐",
                  flush=True)
            self.smelt_stage, self.smelt_try = "STICK", 0
            return list(NOOP)

        # ---- 3b · TABLE_CRAFT：背包没有工作台就自己合一张（2×2，不需要台子）----
        if self.smelt_stage == "TABLE_CRAFT":
            if self.slot_of(observation, "crafting_table") is not None:
                self.smelt_stage, self.smelt_try = "TABLE", 0
                return list(NOOP)
            if inv.get("planks", 0) >= 4:
                self.smelt_try += 1
                if self.smelt_try > 4:
                    return self._smelt_give_up("工作台合不出来")
                print(f"[SMELT] step={self.step} 发合成工作台 craft[7]"
                      f"（第 {self.smelt_try} 次）", flush=True)
                return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["crafting_table"], 0]
            if (inv.get("log", 0) + inv.get("log2", 0)) >= 1:
                print(f"[SMELT] step={self.step} 木板不够 → 先把原木解成木板 craft[29]",
                      flush=True)
                return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["planks"], 0]
            return self._smelt_give_up("木板不够，做不出工作台")

        # ---- 4 · TABLE：把工作台放到熔炉原来的位置 ----
        if self.smelt_stage == "TABLE":
            slot = self.slot_of(observation, "crafting_table")
            if slot is None:
                if self.smelt_try == 0:
                    # [我] 2026-12-05：没台子不许直接放弃 —— 先去"自己做一张"（TABLE_CRAFT）
                    print(f"[SMELT] step={self.step} 背包里没有工作台 → 先自己做一张"
                          f"（木板/原木兜底）", flush=True)
                    self.smelt_stage, self.smelt_try = "TABLE_CRAFT", 0
                    return list(NOOP)
                print(f"[SMELT] step={self.step} 工作台已放下（背包已无工作台）"
                      f" → 合木棍 → 合铁镐", flush=True)
                self.smelt_stage, self.smelt_try = "STICK", 0
                return list(NOOP)
            if self.table_at is None:
                self.table_at = tgt
            tx, ty, tz = self.table_at
            faces = [(tx, ty - 1, tz), (tx, ty + 1, tz),
                     (tx + 1, ty, tz), (tx - 1, ty, tz),
                     (tx, ty, tz + 1), (tx, ty, tz - 1)]
            i = self.smelt_try
            while i < len(faces):
                f = faces[i]
                yb, pb = EnvPerception.aim_at(observation, *f)
                if (yb != 0 or pb != 12):
                    self.smelt_try = i
                    return self.aim(yb, pb)
                if cur != f or name in NOT_PLACE_ON or name in (None, "lava", "water"):
                    i += 1
                    self.smelt_try = i
                    continue
                self.smelt_try = i + 1
                print(f"[SMELT] step={self.step} 对准 {name}{f} → 放置工作台"
                      f"（目标格 {self.table_at}）", flush=True)
                return [0, 0, 0, 12, 12, 6, 0, int(slot)]
            return self._smelt_give_up("工作台放不下")

        # ---- 5 · STICK：先合木棍（2 木板 → 4 木棍），3×3 之前把料备齐 ----
        if self.smelt_stage == "STICK":
            if inv.get("stick", 0) >= 2:
                print(f"[SMELT] step={self.step} 木棍够（{inv.get('stick', 0)}）"
                      f" → 先过火把门，再合铁镐", flush=True)
                self.smelt_stage, self.smelt_try = "TOCHK", 0
                return list(NOOP)
            if inv.get("planks", 0) < 2:
                # [我] 2026-12-03：木板不够但背包还有原木 → 先解一根（1 原木 = 4 板）。
                # 上一局 world-_q1bq5th 铁锭都熔够了（3/3），却因为"木板 1 块、原木 3 根"
                # 直接放弃，差一步没合出铁镐。
                if (inv.get("log", 0) + inv.get("log2", 0)) >= 1:
                    n = getattr(self, "smelt_plank_try", 0) + 1
                    self.smelt_plank_try = n
                    if n > 4:
                        return self._smelt_give_up("原木解不出木板")
                    print(f"[SMELT] step={self.step} 木板不够但还有原木 → 先解一根"
                          f"（第 {n} 次）", flush=True)
                    return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["planks"], 0]
                return self._smelt_give_up("木板不足，做不出木棍")
            self.smelt_plank_try = 0
            self.smelt_try += 1
            if self.smelt_try > 4:
                return self._smelt_give_up("木棍合成多次无效")
            print(f"[SMELT] step={self.step} 发合成木棍 craft[41]（第 {self.smelt_try} 次）",
                  flush=True)
            return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["stick"], 0]

        # ---- 6 · PICK：合成铁镐（3 锭 + 2 木棍，3×3 需工作台，先瞄准）----
        if self.smelt_stage == "PICK":
            if inv.get("iron_pickaxe", 0) >= 1:
                print(f"[SMELT] step={self.step} ★ 铁镐到手 → 主线完成", flush=True)
                self.smelt_stage = "DONE"
                self.phase = "CRAFT"
                return list(NOOP)
            if inv.get("iron_ingot", 0) < self.SMELT_NEED:
                return self._smelt_give_up("铁锭不足，无法合成铁镐")
            if inv.get("stick", 0) < 2:
                return self._smelt_give_up("木棍不足，无法合成铁镐")
            # [我] 2026-12-03：铁镐是 3×3，**没台子就先放台子**，不许空发合成。
            # （world-mjnt9xsx 就是没台子还连发 8 次 craft[146]，铁镐一步之差没了。）
            if self.slot_of(observation, "crafting_table") is not None:
                print(f"[SMELT] step={self.step} 合铁镐前先把工作台放好", flush=True)
                self.smelt_stage, self.smelt_try = "TABLE_PRE", 0
                self.tblpre_i, self.tblpre_face = 0, 0
                self.tblpre_aim, self.tblpre_pending = 0, False
                self.tblpre_dig, self.tblpre_mine = None, 0
                return list(NOOP)
            if self.table_at is None:
                return self._smelt_give_up("没有可用的工作台，合不了铁镐")
            if self.table_at is not None:
                # [我] 2026-11-18：台子在熔炉正下方时，瞄中心会被上方熔炉擦挡 →
                # 用「绝对角度 + 压低偏移」逐步压低，且每步都保持住（不被拉回中心）。
                low_ok = (self.furnace_pos is not None
                          and self.table_at[0] == self.furnace_pos[0]
                          and self.table_at[2] == self.furnace_pos[2]
                          and self.table_at[1] == self.furnace_pos[1] - 1)
                act = self._aim_at_cell_offset(
                    observation, self.table_at,
                    self.table_aim_extra if low_ok else 0)
                if act is not None:
                    return act
                if cur == self.table_at and name == "crafting_table":
                    self.table_aim_extra = 0
                # 只信准心实测：必须真的命中工作台才算「环境认这张台」
                if cur != self.table_at or name != "crafting_table":
                    if low_ok and self.table_aim_extra < 6:
                        self.table_aim_extra += 1
                        print(f"[SMELT] step={self.step} 合铁镐前瞄不准工作台"
                              f"（准心={name}{cur}）→ 压低 15°（第 "
                              f"{self.table_aim_extra}/6 档）", flush=True)
                        return list(NOOP)
                    self.smelt_try += 1
                    if self.smelt_try > 20:
                        return self._smelt_give_up(
                            f"准心对不上工作台（准心={name}{cur} 期望={self.table_at}）")
                    return list(self.turn(1))
            self.smelt_try += 1
            if self.smelt_try > 8:
                return self._smelt_give_up("铁镐合成多次无效")
            print(f"[SMELT] step={self.step} 发合成 craft[146]（第 {self.smelt_try} 次）",
                  flush=True)
            return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["iron_pickaxe"], 0]

        # ---- 7 · TOCHK：合铁镐之前先确保火把做过了（铁镐一到手本局即结束）----
        if self.smelt_stage == "TOCHK":
            if inv.get("torch", 0) >= 1:
                print(f"[SMELT] step={self.step} 火把已经有了 → 直接合铁镐", flush=True)
                self.smelt_stage, self.smelt_try = "PICK", 0
                return list(NOOP)
            if inv.get("coal", 0) >= 1:
                print(f"[SMELT] step={self.step} 有煤 {inv.get('coal')} 个 → 直接合火把",
                      flush=True)
                self.smelt_stage, self.smelt_try = "TORCH", 0
                return list(NOOP)
            if (inv.get("log", 0) + inv.get("log2", 0)) >= 1:
                print(f"[SMELT] step={self.step} 没煤、有原木 → 先烧木炭", flush=True)
                self.smelt_stage, self.smelt_try = "CHARCOAL", 0
                return list(NOOP)
            print(f"[SMELT] step={self.step} 没煤也没原木 → 跳过火把，直接合铁镐",
                  flush=True)
            self.smelt_stage, self.smelt_try = "PICK", 0
            return list(NOOP)

        # ---- 7b · CHARCOAL：烧原木得木炭（物品名是 coal）----
        if self.smelt_stage == "CHARCOAL":
            if inv.get("coal", 0) >= 1:
                print(f"[SMELT] step={self.step} 木炭烧出来了（coal×{inv.get('coal')}）",
                      flush=True)
                self.smelt_stage, self.smelt_try = "TORCH", 0
                return list(NOOP)
            if self.smelt_try < 4:
                self.smelt_try += 1
                print(f"[SMELT] step={self.step} 发一次熔炼 craft[227]（烧原木→木炭）",
                      flush=True)
                return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["coal"], 0]
            print(f"[SMELT] step={self.step} 木炭没烧出来 → 放弃火把，直接合铁镐",
                  flush=True)
            self.smelt_stage, self.smelt_try = "PICK", 0
            return list(NOOP)

        # ---- 7c · TORCH：煤/木炭 + 木棍 → 4 火把 ----
        if self.smelt_stage == "TORCH":
            if inv.get("torch", 0) >= 1:
                print(f"[SMELT] step={self.step} 火把到手（{inv.get('torch')} 支）",
                      flush=True)
                self.smelt_stage, self.smelt_try = "TORCH_PLACE", 0
                return list(NOOP)
            if self.smelt_try > 3:
                print(f"[SMELT] step={self.step} 火把合不出来 → 直接合铁镐", flush=True)
                self.smelt_stage, self.smelt_try = "PICK", 0
                return list(NOOP)
            self.smelt_try += 1
            print(f"[SMELT] step={self.step} 发合成火把 craft[48]（第 {self.smelt_try} 次）",
                  flush=True)
            return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["torch"], 0]

        # ---- 7d · TORCH_PLACE：在脚下放一根火把 ----
        if self.smelt_stage == "TORCH_PLACE":
            slot = self.slot_of(observation, "torch")
            if slot is None:
                self.smelt_stage, self.smelt_try = "PICK", 0
                return list(NOOP)
            px, py, pz = observation["position"]
            floor = (int(math.floor(px)), int(math.floor(py)) - 1, int(math.floor(pz)))
            yb, pb = EnvPerception.aim_at(observation, *floor)
            if yb != 0 or pb != 12:
                return self.aim(yb, pb)
            if cur != floor:
                self.smelt_try += 1
                if self.smelt_try > 12:
                    self.smelt_stage, self.smelt_try = "PICK", 0
                    return list(NOOP)
                return list(self.turn(1))
            print(f"[SMELT] step={self.step} 脚下放一根火把 {floor} → 回去合铁镐",
                  flush=True)
            self.smelt_stage, self.smelt_try = "PICK", 0
            return [0, 0, 0, 12, 12, 6, 0, int(slot)]

        return list(NOOP)
    def _smelt_give_up(self, why):
        print(f"[SMELT] step={self.step} {why} → 熔炼段结束，回 S0", flush=True)
        self.smelt_stage = "DONE"
        self.phase = "S0"
        return list(NOOP)

    # ==================================================================
    # 熔炼前「把工作台放进空腔另一格」（[我] 2026-11-18 定；原先是空状态会死转）
    #
    #   PAIR/矿脉留下的是一段有空腔的坑道：熔炉占「矿格」，
    #   工作台就放「空腔的另一格」—— 候选顺序：熔炉正上方 → 熔炉正下方。
    #   两格都放不进（比如熔炉是 CAP_NICHE 挖进墙里的）→ 兜底：
    #   破坏熔炉正下方那一格，再把工作台放进刚挖出来的那一格。
    #   全都失败 → 放弃熔炼段（打日志，绝不空转）。
    # ==================================================================
    def _aim_at_cell_offset(self, observation, cell, low_bins=0):
        """对准某一格；low_bins>0 时**整体压低** low_bins×15°（并保持住）。

        [我] 2026-11-18：为什么需要它 —— 目标格的格子中心方向常被上方方块擦挡
        （实测边界高度 53.08 vs 台子顶 53.00，差 0.08）。直接用 aim_at 会把俯仰
        拉回中心，所以"再低头一档"永远累计不上、来回震荡。这里按**绝对目标角**算，
        每步都把俯仰维持在"中心角 + 偏移"上。
        返回动作；None = 已经对准（调用方自己去读准心）。
        """
        px, py, pz = observation["position"]
        eye = py + EYE_H
        bx, by, bz = cell
        dx, dz = (bx + 0.5) - px, (bz + 0.5) - pz
        horiz = max(0.3, math.hypot(dx, dz))
        want_yaw = math.degrees(math.atan2(-dx, dz)) % 360
        base_pitch = math.degrees(math.atan2(eye - (by + 0.5), horiz))
        want_pitch = min(90.0, base_pitch + 15.0 * int(low_bins))
        cur = observation["orientation"]
        dyaw = (want_yaw - cur["yaw"] + 540) % 360 - 180
        yb = 0 if abs(dyaw) <= 8 else max(-12, min(12, int(round(dyaw / 15))))
        pb = self.pitch_action(observation, want_pitch)
        if yb == 0 and pb == 12:
            return None
        return self.aim(yb, pb)

    def _smelt_table_pre(self, observation, cur, name, tgt):
        if tgt is None:
            return self._smelt_give_up("不知道熔炉在哪一格，工作台没处放")
        slot = self.slot_of(observation, "crafting_table")

        # 放置结果核对：工作台从背包消失 = 放成功了（一贯判据）
        if self.tblpre_pending:
            self.tblpre_pending = False
            if slot is None:
                print(f"[SMELT] step={self.step} 工作台已放下（背包已无）→ 实测它落在哪格",
                      flush=True)
                self.smelt_stage, self.smelt_try = "FINDTABLE", 0
                return list(NOOP)
            print(f"[SMELT] step={self.step} 放置没生效 → 换下一个面", flush=True)
            self.tblpre_face += 1
            self.tblpre_aim = 0

        if slot is None:                     # 背包里已经没有台子 → 直接去找
            self.smelt_stage, self.smelt_try = "FINDTABLE", 0
            return list(NOOP)

        # ---- 兜底挖格：破坏熔炉正下方那一格，让它成为工作台落点 ----
        # [我] 2026-11-18 修：判据必须和破矿脉一致 —— 先瞄到位、真打过、
        # 且准心**连续 2 步**不再是这一格，才算挖开（原来"cur != 格"就当天已挖开，
        # 结果石头还在就宣布成功，白跑一局）。
        if self.tblpre_dig is not None:
            cell = self.tblpre_dig
            act = self._aim_at_cell_offset(observation, cell,
                                           getattr(self, "tblpre_aimlow", 0))
            if act is not None:
                return act
            if cur == cell:
                self.tblpre_gone = 0
                if self.tblpre_mine < 200:
                    self.tblpre_mine += 1
                    return [0, 0, 0, 12, 12, 3, 0, 0]
                return self._smelt_give_up(f"兜底格 {cell} 打不掉")
            # 瞄到位了但准心还是打在别的方块上（多半是上方熔炉挡住）→ 再压低 15°
            if self.tblpre_mine == 0 and getattr(self, "tblpre_aimlow", 0) < 6:
                self.tblpre_aimlow = getattr(self, "tblpre_aimlow", 0) + 1
                print(f"[SMELT] step={self.step} 兜底格 {cell} 被上方方块挡住 → "
                      f"压低 15°（第 {self.tblpre_aimlow}/6 档）", flush=True)
                return list(NOOP)
            self.tblpre_gone = getattr(self, "tblpre_gone", 0) + 1
            if self.tblpre_mine == 0 or self.tblpre_gone < TUN_STABLE:
                return list(NOOP)          # 没打过 / 还没稳定 → 再看一步
            print(f"[SMELT] step={self.step} 兜底格 {cell} 已挖开（{self.tblpre_mine} 步）"
                  f" → 把工作台放进去", flush=True)
            self.tblpre_mine, self.tblpre_gone = 0, 0
            self.tblpre_aimlow = 0
            self.tblpre_cands = [cell]
            self.tblpre_i, self.tblpre_face, self.tblpre_aim = 0, 0, 0
            self.tblpre_dig = None

        fx, fy, fz = tgt
        body = self.body_cells(observation)
        if not getattr(self, "tblpre_cands", None):
            cands = [(fx, fy + 1, fz), (fx, fy - 1, fz)]
            self.tblpre_cands = [c for c in cands if c not in body]
            self.tblpre_i, self.tblpre_face, self.tblpre_aim = 0, 0, 0
        cands = self.tblpre_cands
        if not cands:
            return self._smelt_give_up("熔炉上下两格都被自己身体占着，工作台放不进去")
        if self.tblpre_i >= len(cands):
            # 主路两个候选都失败 → 兜底：挖熔炉正下方一格再放（只做一次）
            if getattr(self, "tblpre_dug", False):
                return self._smelt_give_up("工作台放不进空腔（上/下都试过）")
            self.tblpre_dug = True
            self.tblpre_dig = (fx, fy - 1, fz)
            self.tblpre_cands = None
            print(f"[SMELT] step={self.step} 上/下两格都放不进 → 兜底：破坏熔炉正下方 "
                  f"{(fx, fy - 1, fz)} 再放", flush=True)
            return list(NOOP)

        cand = cands[self.tblpre_i]
        faces = [f for f, _n in self.place_face_order(observation, cand)]
        while self.tblpre_face < len(faces):
            f = faces[self.tblpre_face]
            yb, pb = EnvPerception.aim_at(observation, *f)
            if (yb != 0 or pb != 12) and self.tblpre_aim < 10:
                self.tblpre_aim += 1
                return self.aim(yb, pb)
            self.tblpre_aim = 0
            if cur != f or name in NOT_PLACE_ON or name in (None, "lava", "water"):
                self.tblpre_face += 1
                continue
            nrm = self.hit_face_normal(observation, f)
            land = None if nrm is None else (f[0] + nrm[0], f[1] + nrm[1], f[2] + nrm[2])
            if land != cand:
                self.tblpre_face += 1
                continue
            print(f"[SMELT] step={self.step} 瞄 {name}{f}（法线 {nrm}）→ 工作台必落 {cand}",
                  flush=True)
            self.tblpre_pending = True
            return [0, 0, 0, 12, 12, 6, 0, int(slot)]

        self.tblpre_i += 1
        self.tblpre_face, self.tblpre_aim = 0, 0
        return list(NOOP)

    # ======================================================================
    #  ⑨ TABLE 事务 —— 井里放工作台的正确做法（下方是原说明）
    # ======================================================================
    #   ① ALIGN   沿交界站好（a 格中心）
    #   ② FACE    转头朝相邻那一格（另一格），准备把工作台放到那里
    #   ③ AIM     用 aim_at 按坐标对准「邻格下面的地面块」，并核对准心真的命中它
    #             —— 绝不用"埋头 50° 往脚前地面放"：井里脚前就是自己站的格，必败
    #   ④ PLACE   发放置（[5]=6），下一回合用「工作台从背包消失」核对
    #   ⑤ 合成由 CRAFT 阶段按背包推配方完成（3 圆石石镐 / 8 圆石熔炉）
    #   ⑥ BREAK   合成完把工作台打掉（不拆就堵住下挖：那格永远挖不穿）
    #   ⑦ RESTORE 走回原位、恢复朝向与俯仰，交给 PAIR 继续下降
    # ======================================================================
    # ============ 工作台事务「矿道模式」（[我] 2026-12-03 批准）============
    def _table_tunnel(self, observation):
        """在 1 格宽的水平矿道里补合成：台子放到**身后第 2 格**（放不下再退第 3 格），
        合完拆掉捡回背包再继续挖。

        为什么必须这样：矿道只有 1 格宽、2 格高，PAIR 那套「人站 a 格、台放旁边 b 格」
        里的 b 一定是实心墙 → 放置必失败。身后那一格的地板实心、上方是空的，
        正好是「命中格 + 朝上法线」的合法落点；放远两格是为了离自己的身体够远
        （碰撞箱半宽 0.30，放相邻格时只要站偏 0.30 就会被判"目标格有实体"而拒绝）。
        """
        inv = self.inv_counts(observation)
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        raw = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        cur = tuple(int(v) for v in raw) if raw[0] is not None else (None, None, None)
        px, py, pz = observation["position"]
        yaw = observation["orientation"]["yaw"]

        # ---------- 0 · 初始化：候选落点（[我] 2026-12-03：放远一点） ----------
        # 一律放「身后第 2 格」，放不下再退到第 3 格 —— 身体离目标 ≥1.5 格，绝不会被自己挡住。
        # 不能放相邻那格：玩家碰撞箱半宽 0.30，站偏过 0.30 就探进邻格，
        # 环境判「目标格有实体」直接拒绝（world-4ien5jb1 步 2463：z=302.26 探进去 0.04 格，
        # 同位置重试 4 次全失败）。
        if self.tt_cell is None and self.tbl_stage != "BREAK":
            cx, cz = int(math.floor(px)), int(math.floor(pz))
            ux, uz = self.tun_hdir or (0, 1)
            fy = int(math.floor(py)) - 1
            # [我] 2026-12-03：候选只用**真实走过的格**（tun_path 记的），不按朝向硬算 ——
            # 矿道刚转过弯时"身后 2 格"可能还是没挖过的岩层，射线被实心块挡住，
            # 永远瞄不到地板（world-xyb49p8i 步 3028：准心打到自己侧后方的石头）。
            back = [c for c in reversed(self.tun_path) if tuple(c) != (cx, cz)][:2]
            # 先试更靠后那一格（离身体远，不会被自己的碰撞箱挡住），不行再试最近那格
            self.tt_cands = [(int(c[0]), fy, int(c[1])) for c in reversed(back)]
            if not self.tt_cands:                       # 还没走过任何格 → 退回归几何算法
                self.tt_cands = [(cx - ux, fy, cz - uz)]
            self.tt_i = 0
            self.tt_yaw0 = yaw
            self.tt_tries, self.tt_break = 0, 0
            self.tt_aim_i = 0
            self._tt_pick_cand(px, pz)

        # ---------- A · 拆台（合成完的收尾；auto_phase 用 tbl_stage=BREAK 叫进来） ----------
        if self.tbl_stage == "BREAK":
            t = self.tt_table
            if t is None:
                cx, cz = int(math.floor(px)), int(math.floor(pz))
                ux, uz = self.tun_hdir or (0, 1)
                t = (cx - ux, int(math.floor(py)), cz - uz)
                self.tt_table = t
            # [我] 2026-12-03 批准：整段加**步数硬预算**，超了就收手回掘进。
            _brk0 = getattr(self, "tt_brk_step", None)
            if _brk0 is None:
                self.tt_brk_step, _brk0 = self.step, self.step
            if self.step - _brk0 > TBL_BREAK_BUDGET:
                print(f"[TABLE2] step={self.step} 拆台超时（{self.step - _brk0} 步没捡回台子，"
                      f"准心={name}{cur}）→ 收手回掘进", flush=True)
                self.tbl_stage, self.tt_stage = None, "RESTORE"
                return list(NOOP)
            # [我] 2026-12-03：判据是「捡到」—— 背包里的台子涨回来才算拆完。
            if inv.get("crafting_table", 0) >= max(1, self.tt_before):
                print(f"[TABLE2] step={self.step} 身后台子已拆并捡回（{self.tt_break} 步）"
                      f"→ 转回掘进方向", flush=True)
                self.tbl_stage = None
                self.tt_stage = "RESTORE"
                return list(NOOP)
            if cur == tuple(t) and name == "crafting_table":
                self.tt_break += 1
                self.tt_wait, self.tt_nudge = 0, 0
                self.tt_looked = False
                if self.tt_break > TBL_BREAK_MAX:
                    print(f"[TABLE2] step={self.step} 身后台子打不破（{self.tt_break} 步）"
                          f"→ 清标记走人", flush=True)
                    self.tbl_stage, self.tt_stage = None, "RESTORE"
                    return list(NOOP)
                return [0, 0, 0, 12, 12, 3, 0, 0]
            # ---- 准心不在台子上：分两种情形处理 ----
            if self.tt_break <= 0:
                # 还没打中过它（台子多半还在）→ 保持原来的「±1 档轮换」瞄准去够到它，
                # 但**每次尝试都计数**：原来靠「偏移被完全抵消 (0,12)」判已对准，
                # 而 7 档偏移里相邻两档永远不相等 → 计数永远不涨、超时全是死代码。
                self.tt_aim_n = getattr(self, "tt_aim_n", 0) + 1
                if self.tt_aim_n > TBL_BREAK_AIM_MAX:
                    print(f"[TABLE2] step={self.step} 一直瞄不到台子（准心={name}{cur}，"
                          f"目标 {tuple(t)}）→ 清标记走人", flush=True)
                    self.tbl_stage, self.tt_stage = None, "RESTORE"
                    return list(NOOP)
                yb, pb = EnvPerception.aim_at(observation, *t)
                offs = [(0, 0), (0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, -1)]
                _ai = getattr(self, "tt_aim_i", 0)
                dy, dp = offs[_ai % len(offs)]
                self.tt_aim_i = (_ai + 1) % len(offs)
                yb2 = max(-12, min(12, (yb or 0) + dy))
                pb2 = max(0, min(24, (pb if pb is not None else 12) + dp))
                if (yb2, pb2) != (0, 12):
                    return [0, 0, 0, pb2, 12 + yb2, 0, 0, 0]
                return list(NOOP)
            # 已经打中过它（tt_break>0）→ 先算距离：没到位就**只管走**，别先瞄
            # （走路的辅助会先把镜头摆平，跟"低头瞄那一格"会互相拉锯，一步都走不了）
            d = math.hypot(t[0] + 0.5 - px, t[2] + 0.5 - pz)
            if d > TBL_PICK_TOL:
                # 走不动就低头核对一次：多半是「台子其实还在、就挡在那一格」
                # （tt_break>0 只说明"打过它"，不代表已经打掉），核对到是台子 → 下一拍接着打。
                _ld = getattr(self, "tt_last_d", None)
                self.tt_last_d = d
                if _ld is not None and d > _ld - 0.05:
                    self.tt_stuck_n = getattr(self, "tt_stuck_n", 0) + 1
                else:
                    self.tt_stuck_n = 0
                if self.tt_stuck_n >= 8:
                    self.tt_stuck_n = 0
                    yb, pb = EnvPerception.aim_at(observation, *t)
                    if yb != 0 or pb != 12:
                        return [0, 0, 0, max(0, min(24, pb)),
                                12 + max(-12, min(12, yb)), 0, 0, 0]
                    self.tt_looked = True
                    return list(NOOP)
                act = self._walk_to_xz(observation, t[0] + 0.5, t[2] + 0.5, tol=0.3)
                if act is not None:
                    return act
                self.tt_aim_n = getattr(self, "tt_aim_n", 0) + 1
                if self.tt_aim_n > TBL_BREAK_AIM_MAX:
                    print(f"[TABLE2] step={self.step} 走不到掉落物那格（还差 {d:.2f} 格）"
                          f"→ 收手回掘进", flush=True)
                    self.tbl_stage, self.tt_stage = None, "RESTORE"
                    return list(NOOP)
                return list(NOOP)
            # 已经站进 0.5 格：先低头核对一次「台子到底还在不在」（还在就打它，见本段开头）
            if not getattr(self, "tt_looked", False):
                yb, pb = EnvPerception.aim_at(observation, *t)
                if yb != 0 or pb != 12:
                    return [0, 0, 0, max(0, min(24, pb)),
                            12 + max(-12, min(12, yb)), 0, 0, 0]
                self.tt_looked = True
                return list(NOOP)
            # [我] 2026-12-03 批准：核对过了 → 站着等自动入包（掉落物 1 格内才吸），
            # 每 TBL_PICK_WAIT 拍换一次位；world-j7gl7mob 停在 0.68 格、从没再靠近过。
            self.tt_wait = getattr(self, "tt_wait", 0) + 1
            if self.tt_wait == TBL_PICK_WAIT:
                print(f"[TABLE2] step={self.step} 站在 {d:.2f} 格等 {TBL_PICK_WAIT} 拍没吸到"
                      f"→ 后退 1 拍换位", flush=True)
                return [2, 0, 0, 12, 12, 0, 0, 0]
            if self.tt_wait == TBL_PICK_WAIT * 2:
                print(f"[TABLE2] step={self.step} 后退过了 → 前进 1 拍回原位继续等",
                      flush=True)
                return [1, 0, 0, 12, 12, 0, 0, 0]
            if self.tt_wait > TBL_PICK_WAIT * 3:
                print(f"[TABLE2] step={self.step} 前后挪位也没吸到台子（{d:.2f} 格，"
                      f"准心={name}{cur}）→ 收手回掘进", flush=True)
                self.tbl_stage, self.tt_stage = None, "RESTORE"
                return list(NOOP)
            return list(NOOP)

        # ---------- 1 · FACE：转身朝身后那一格 ----------
        if self.tt_stage == "FACE":
            bx, _, bz = self.tt_cell
            want = math.degrees(math.atan2(-(bx + 0.5 - px), (bz + 0.5 - pz))) % 360
            dyaw = (want - yaw + 540) % 360 - 180
            if abs(dyaw) > 8:
                return self.turn(max(-12, min(12, int(round(dyaw / 15)))))
            self.tt_stage = "AIM"
            return list(NOOP)

        # ---------- 2 · AIM：瞄「身后地板格的顶面中心」（60° 档正好落在那一格） ----------
        if self.tt_stage == "AIM":
            fx, fy, fz = self.tt_cell
            yb, pb = EnvPerception.aim_at_point(observation, fx + 0.5, fy + 1.0, fz + 0.5)
            if yb != 0 or pb != 12:
                return [0, 0, 0, pb, 12 + yb, 0, 0, 0]
            ok = (cur == self.tt_cell and name not in NO_HIT
                  and name not in ("lava", "water"))
            if not ok:
                self.tt_tries += 1
                if self.tt_tries > 8:
                    print(f"[TABLE2] step={self.step} 瞄不到这一格的地板 {self.tt_cell}"
                          f"（准心={name}{cur}）→ 换下一格", flush=True)
                    self._tt_next_cand(px, pz)
                    return list(NOOP)
                return list(NOOP)
            self.tt_stage = "PLACE"
            return list(NOOP)

        # ---------- 3 · PLACE ----------
        if self.tt_stage == "PLACE":
            slot = self.slot_of(observation, "crafting_table")
            if slot is None:
                # [我] 2026-12-05：没台子先**现场合一张**（台子是 2×2 配方，不需要台子），
                #   木板不够就用原木解木板；做不出来才回掘进。
                _try = getattr(self, "tt_craft_try", 0)
                if _try < 4:
                    if inv.get("planks", 0) >= 4:
                        self.tt_craft_try = _try + 1
                        print(f"[TABLE2] step={self.step} 背包没台子 → 现场合一张 "
                              f"craft[7]（第 {self.tt_craft_try}/4 次）", flush=True)
                        return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["crafting_table"], 0]
                    if (inv.get("log", 0) + inv.get("log2", 0)) >= 1:
                        self.tt_craft_try = _try + 1
                        print(f"[TABLE2] step={self.step} 背包没台子且木板不够 → "
                              f"先把原木解成木板 craft[29]", flush=True)
                        return [0, 0, 0, 12, 12, 4, CRAFT_INDEX["planks"], 0]
                print(f"[TABLE2] step={self.step} 背包里没有工作台、也做不出来 → 回掘进",
                      flush=True)
                self._tt_fail("背包没台子")
                return list(NOOP)
            self.tt_before = inv.get("crafting_table", 0)
            self.tt_stage = "VERIFY"
            print(f"[TABLE2] step={self.step} 已对准身后地板 → 放置工作台"
                  f"（落点 {self.tt_table}）", flush=True)
            return [0, 0, 0, 12, 12, 6, 0, int(slot)]

        # ---------- 4 · VERIFY：成功判据 = 背包里的台子少了 1 张 ----------
        if self.tt_stage == "VERIFY":
            if inv.get("crafting_table", 0) < self.tt_before:
                self.placed_table = True
                self.need_teardown = True
                self.table_pos = tuple(self.tt_table)
                self.tbl_stage, self.tbl_a = None, None
                self.tt_stage = None
                self.phase = "CRAFT"
                print(f"[TABLE2] step={self.step} 身后台子已落地 {self.tt_table}"
                      f"→ 交给合成，合完拆", flush=True)
                return list(NOOP)
            self.tt_tries += 1
            if self.tt_tries > 3:
                print(f"[TABLE2] step={self.step} 放置没生效（台子还在背包，"
                      f"这一格多半有掉落物）→ 换下一格", flush=True)
                self._tt_next_cand(px, pz)
                return list(NOOP)
            self.tt_stage = "AIM"
            return list(NOOP)

        # ---------- 5 · RESTORE：转回掘进方向，交回矿道 ----------
        if self.tt_stage == "RESTORE":
            act = self._tun_face(observation, self._tun_yaw_of(self.tun_hdir), 0.0)
            if act is not None:
                return act
            self.placed_table = False
            self.need_teardown = False
            self.tbl_stage, self.tbl_a, self.tbl_home = None, None, None
            self.tbl_home_yaw = None
            self.tt_stage, self.tt_cell, self.tt_yaw0 = None, None, None
            self.tt_cands, self.tt_i = None, 0
            self.tt_tries, self.tt_break = 0, 0
            self.tt_brk_step, self.tt_aim_n = None, 0
            self.tt_wait, self.tt_nudge = 0, 0
            self.phase = "TUNNEL"
            print(f"[TABLE2] step={self.step} 事务完成 → 转回矿道继续挖", flush=True)
            return list(NOOP)

        # 意外状态：清干净回矿道，绝不死循环
        print(f"[TABLE2] step={self.step} 未知子状态 {self.tt_stage} → 退出事务", flush=True)
        self._tt_fail("未知状态")
        return list(NOOP)

    def _tt_pick_cand(self, px, pz):
        """选当前候选落点，进入 FACE。"""
        cell = self.tt_cands[self.tt_i]
        self.tt_cell = cell
        self.tt_table = (cell[0], cell[1] + 1, cell[2])
        self.tt_tries = 0
        self.tt_craft_try = 0          # [我] 2026-12-05：每次放台子事务都重新给"现场合台子"额度
        self.tt_stage = "FACE"
        print(f"[TABLE2] step={self.step} 矿道补合成：候选 {self.tt_i + 1}/"
              f"{len(self.tt_cands)} → 台子放 {self.tt_table}（地板 {cell}）"
              f"原位=({px:.2f},{pz:.2f})", flush=True)

    def _tt_next_cand(self, px, pz):
        """当前候选放不下 → 换下一格；都试完就放弃这次事务。"""
        self.tt_i += 1
        if self.tt_i >= len(self.tt_cands):
            self._tt_fail("身后几格都放不下台子")
            return
        print(f"[TABLE2] step={self.step} 这一格放不下 → 换更后面一格", flush=True)
        self._tt_pick_cand(px, pz)

    def _tbl_gave_up(self):
        """[我] 2026-12-05 定：**不许整局禁用** —— 失败只冷却 200 拍，过后继续按顺序重试。"""
        return int(self.step) < int(getattr(self, "tbl_cool_until", -1))

    def _tt_fail(self, why):
        """矿道模式事务失败：记一次、必要时永久关掉放台子，然后回矿道。"""
        self.tbl_fail += 1
        print(f"[TABLE2] step={self.step} 事务失败（{why}，累计 {self.tbl_fail} 次）"
              f"→ 回矿道", flush=True)
        if self.tbl_fail >= 3:
            self.tbl_cool_until = self.step + 200
            print(f"[TABLE2] step={self.step} 矿道里连续 {self.tbl_fail} 次放不下台子"
                  f"→ 本局不再放工作台", flush=True)
        self.tt_stage, self.tt_cell, self.tt_table = None, None, None
        self.tt_cands, self.tt_i = None, 0
        self.tt_yaw0 = None
        self.tt_tries, self.tt_break = 0, 0
        self.tt_brk_step, self.tt_aim_n = None, 0
        self.tt_wait, self.tt_nudge = 0, 0
        self.tbl_stage, self.tbl_a, self.tbl_home = None, None, None
        self.tbl_home_yaw = None
        self.placed_table = False
        self.need_teardown = False
        self.phase = "TUNNEL"

    def table_task(self, observation):
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        dist = hit.get("block_distance")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        px, py, pz = observation["position"]
        yaw = observation["orientation"]["yaw"]
        inv = self.inv_counts(observation)

        # 【矿道模式】[我] 2026-12-03 批准：水平矿道是 1 格宽，PAIR 那套「台子放旁边一格」
        # 在这里必然失败（旁边是墙）。矿道里的所有台子事务（放 / 拆）都走「放身后那一格」。
        if self.tun_v2_stage is not None:
            return self._table_tunnel(observation)

        # [我] 2026-12-05 定：**放台子之前先上岸** —— 人还站在水里时，准心只会打到水面、
        #   任何放置面都"对不准"（tree54/world-opr0uisk 就是这样在水边磨了 5000 步）。
        #   判定方式是**低头 90° 看自己脚下那一列是不是水**（不是看准心打到什么）；
        #   每次进台子事务都判一次。
        act_land = self.land_step(observation)
        if act_land is not None:
            return act_land

        # ---------- 初始化：确定 a / b 两格 ----------
        if self.tbl_stage in (None, "ALIGN") and self.tbl_a is None:
            self.land_done = False          # 新的一次台子事务 → 重新查一次"是不是在水里"
            gx, gz = self.pair_frac(observation["position"])
            self.tbl_axis = 0 if abs(gx) <= abs(gz) else 1
            coord = px if self.tbl_axis == 0 else pz
            # a = 人**实际所在**的那一格（floor）。不能用 round：
            # 人在 -5.31 时 round 给 -5，但他实际在 -6 格，之后要平移的目标格就错了 0.8 格。
            c0 = int(math.floor(coord))
            # 站到 c0 这一格的正中心；邻格先取 c0-1，放不下再换 c0+1（见 AIM 的换侧）
            self.tbl_a, self.tbl_b = c0, c0 + self.tbl_side
            base = int(math.floor(py))
            self.tbl_floor_y = base - 1
            self.tbl_home = (px, pz)
            self.tbl_home_yaw = yaw
            self.tbl_tries, self.tbl_break, self.tbl_restore = 0, 0, 0
            self.tbl_mine = 0
            print(f"[TABLE] step={self.step} 开事务 axis={'x' if self.tbl_axis == 0 else 'z'} "
                  f"站格 a={self.tbl_a} 放格 b={self.tbl_b} b 的地面 y={self.tbl_floor_y} "
                  f"原位=({px:.2f},{pz:.2f}) yaw={yaw:.0f}°", flush=True)

        if self.tbl_stage is None:
            self.tbl_stage = "ALIGN"

        # ---------- ① ALIGN：先把朝向摆成「垂直于交界轴」，再平移到 a 格正中心 ----------
        # 朝向必须垂直于交界轴：左右平移是按当前朝向解释的，朝向要是沿着交界轴，
        # 平移就会跑到另一条轴上，残差永远不变（实测死循环到步数上限）。
        if self.tbl_stage == "ALIGN":
            cand = (0.0, 180.0) if self.tbl_axis == 0 else (90.0, 270.0)
            want_yaw = min(cand, key=lambda c: abs((c - yaw + 540) % 360 - 180))
            dyaw = (want_yaw - yaw + 540) % 360 - 180
            if abs(dyaw) > 8:
                yb = max(-12, min(12, int(round(dyaw / 15))))
                print(f"[TABLE] step={self.step} 摆正朝向（垂直于交界轴）yaw {yaw:.0f}° → "
                      f"{want_yaw:.0f}°", flush=True)
                return self.turn(yb)
            coord = px if self.tbl_axis == 0 else pz
            gap = coord - (self.tbl_a + 0.5)
            # 平移被地形挡住时残差永远不变。此时**绝不能硬放**——人不在 a 格上，
            # b 格就会推成自己脚底下那格，放置必然失败（实测无限重试）。
            cur_gap = round(gap, 2)
            if self.tbl_last_gap == cur_gap:
                self.tbl_stuck += 1
            else:
                self.tbl_stuck = 0
            self.tbl_last_gap = cur_gap
            if self.tbl_stuck >= 3:
                print(f"[TABLE] step={self.step} 站不到 a 格中心（残差={gap:+.2f} 不变）"
                      f"→ 放弃这次事务", flush=True)
                self.tbl_stuck = 0
                self.tbl_fail += 1
                if self.tbl_fail >= 3:
                    self.tbl_cool_until = self.step + 200
                    print(f"[TABLE] step={self.step} 连续 {self.tbl_fail} 次失败 → 本局不再放工作台",
                          flush=True)
                self.tbl_stage, self.tbl_a, self.tbl_home = None, None, None
                self.tbl_home_yaw = None
                self.phase = "CRAFT"
                return list(NOOP)
            if abs(gap) <= PAIR_ALIGN_TOL or self.tbl_tries >= 14:
                print(f"[TABLE] step={self.step} 已站 a 格中心 coord={coord:.2f} → 转头朝 b",
                      flush=True)
                self.tbl_tries = 0
                self.tbl_stuck = 0
                self.tbl_last_gap = None
                self.tbl_stage = "FACE"
                return list(NOOP)
            self.tbl_tries += 1
            print(f"[TABLE] step={self.step} 平移站到 a 格中心 残差={gap:+.2f}", flush=True)
            return self.pair_strafe(observation, self.tbl_axis, gap)

        # ---------- ② FACE：转头朝 b 格 ----------
        if self.tbl_stage == "FACE":
            if self.tbl_axis == 0:
                dx, dz = (self.tbl_b + 0.5) - px, 0.0
            else:
                dx, dz = 0.0, (self.tbl_b + 0.5) - pz
            want_yaw = math.degrees(math.atan2(-dx, dz)) % 360
            dyaw = (want_yaw - yaw + 540) % 360 - 180
            if abs(dyaw) > 8:
                yb = max(-12, min(12, int(round(dyaw / 15))))
                print(f"[TABLE] step={self.step} 转头朝 b：yaw {yaw:.0f}° → {want_yaw:.0f}°",
                      flush=True)
                return self.turn(yb)
            self.tbl_stage = "AIM"
            return list(NOOP)

        # ---------- ③ AIM：按坐标对准 b 格下方的地面块 ----------
        if self.tbl_stage == "AIM":
            # 草 / 花 / 藤蔓会先把射线吃掉（地表实测：准心打到的是一株 grass，不是地面）
            if name in PASSABLE:
                print(f"[TABLE] step={self.step} 挡视线的 {name} → 先打掉", flush=True)
                return [0, 0, 0, 12, 12, 3, 0, 0]
            tgt = ((self.tbl_b, self.tbl_floor_y, int(math.floor(pz))) if self.tbl_axis == 0
                   else (int(math.floor(px)), self.tbl_floor_y, self.tbl_b))
            # 用户方案的前提是「另一格是空的」。若 b 格同层有实体挡着，
            # 射线根本照不到它下面的地面，必须先把它挖空（否则永远对不准）。
            b_same = ((self.tbl_b, self.tbl_floor_y + 1, int(math.floor(pz)))
                      if self.tbl_axis == 0
                      else (int(math.floor(px)), self.tbl_floor_y + 1, self.tbl_b))
            if cur == b_same and self.tbl_mine < 30:
                # [我] 2026-12-05 定：**落点被占就换下一个候选，不许挖**（周围有空间就放）
                print(f"[TABLE] step={self.step} 落点 {b_same} 被占（{name}）→ 换下一个候选",
                      flush=True)
                self.tbl_stage = None
                self.tbl_a = None
                self.tbl_tries = 0
                self.tbl_mine = 0
                self.tbl_side = -self.tbl_side
                self.tbl_fail += 1
                if self.tbl_fail % 2 == 0:
                    self.tbl_axis = 1 - int(getattr(self, "tbl_axis", 0))
                if self.tbl_fail % 4 == 0:
                    self.tbl_up = 1 - int(getattr(self, "tbl_up", 0))
                return list(NOOP)
            # [我] 2026-11-29 定：**放置统一用"落点 + 命中面"这套**（plan_place_target），
            #   不再"瞄地面块中心、只要准心是那块地面就放"——
            #   从人眼往地面块中心瞄，射线常从**朝向自己那个侧面**进，
            #   法线指向人 → 落点 = 自己站的格子 → 环境拒绝 → "工作台还在背包"。
            # [我] 2026-12-05：**落点可以在 b 格，也可以在 b 上面那一格**
            target = (b_same[0], b_same[1] + int(getattr(self, "tbl_up", 0)), b_same[2])
            face, ok = self.plan_place_target(observation, target, cur, name)
            if not ok:
                # 还没对准"能落进 target 的那一面"→ 瞄「地面上方那一格的顶面中心」
                # （从斜上方往下打，法线朝上，落点必然是 target）
                yb, pb = EnvPerception.aim_at_point(
                    observation, tgt[0] + 0.5, tgt[1] + 1.0, tgt[2] + 0.5)
                if yb != 0 or pb != 12:
                    return [0, 0, 0, pb, 12 + yb, 0, 0, 0]
                # [我] 2026-12-05 定：**对不准时先把挡着的这格挖掉**（他：草方块就破坏它），
                #   挖一次再重新瞄；挖过两次才算这次失败。
                #   ms44 两侧都"对不准" → 整局禁放台子 → 木镐永远合不出 → CRAFT↔PAIR 死锁。
                _blk = (cur is not None and name not in (None, "lava", "water")
                        and name not in NO_HIT
                        and dist is not None and float(dist) <= REACH)
                if _blk and int(getattr(self, "tbl_clear_n", 0)) < 2:
                    self.tbl_clear_n = int(getattr(self, "tbl_clear_n", 0)) + 1
                    print(f"[TABLE] step={self.step} 对不准放置面（准心={name}@{dist} "
                          f"落点={target}）→ 先挖掉挡着的这格 {cur}"
                          f"（第 {self.tbl_clear_n}/2 次）", flush=True)
                    return self._lock_mine(tuple(cur))
                self.tbl_tries += 1
                if self.tbl_tries > 12:
                    self.tbl_clear_n = 0
                    print(f"[TABLE] step={self.step} 对不准放置面（准心={name}@{dist} "
                          f"落点={target}）→ 换一侧再试", flush=True)
                    self.tbl_stage = None
                    self.tbl_a = None
                    self.tbl_tries = 0
                    self.tbl_mine = 0
                    self.tbl_side = -self.tbl_side     # a-1 放不下就换 a+1
                    self.tbl_fail += 1
                    # [我] 2026-12-05：**候选不止两侧** —— 两侧都不行就换轴（前后），
                    #   再来一轮"抬高一层"（放在 b 上面那一格），共 4 个方向 × 2 层。
                    if self.tbl_fail % 2 == 0:
                        self.tbl_axis = 1 - int(getattr(self, "tbl_axis", 0))
                    if self.tbl_fail % 4 == 0:
                        self.tbl_up = 1 - int(getattr(self, "tbl_up", 0))
                    if self.tbl_fail >= 4:
                        self.tbl_cool_until = self.step + 200
                        print(f"[TABLE] step={self.step} 连续 {self.tbl_fail} 次事务失败 "
                              f"→ 本局不再放工作台", flush=True)
                    self.phase = "CRAFT"
                    return list(NOOP)
                return list(NOOP)
            slot = self.slot_of(observation, "crafting_table")
            if slot is None:
                print(f"[TABLE] step={self.step} 背包里没有工作台 → 停", flush=True)
                self.tbl_stage, self.tbl_a = None, None
                self.phase = "CRAFT"
                return list(NOOP)
            self.tbl_tries = 0
            self.tbl_stage = "PLACE"
            self.tbl_ground = tgt          # 记下「被对准的地面格」，工作台落在它正上方一格
            self.tables_before = inv.get("crafting_table", 0)
            self.place_pending = True
            print(f"[TABLE] step={self.step} 已对准放置面 {face}（准心={name}@{dist:.2f}）"
                  f"→ 落点 {target}，放置 slot={slot}", flush=True)
            return [0, 0, 0, 12, 12, 6, 0, slot]

        # ---------- ④ VERIFY：工作台真的从背包消失了才算放好 ----------
        if self.tbl_stage == "PLACE":
            self.tbl_stage = "VERIFY"
            return list(NOOP)

        if self.tbl_stage == "VERIFY":
            if inv.get("crafting_table", 0) < self.tables_before:
                self.placed_table = True
                # 工作台=「被对准的那一格的正上方一格」。
                # 不能用人脚高度反推：井里 b 列地面常常比 a 列高一格，
                # 用 floor(py) 会算到地面那一格 → 对准的是地面而不是工作台 →
                # 俯仰差 40° 以上 → 环境不认这张台 → craftable 里 3x3 全消失。
                if self.tbl_ground is not None:
                    self.table_pos = (self.tbl_ground[0], self.tbl_ground[1] + 1,
                                      self.tbl_ground[2])
                else:
                    base = int(math.floor(py)) + 1
                    if self.tbl_axis == 0:
                        self.table_pos = (self.tbl_b, base, int(math.floor(pz)))
                    else:
                        self.table_pos = (int(math.floor(px)), base, self.tbl_b)
                # 用户定死：工作台**所有情况下**都是「合成完后破坏回收」。
                self.need_teardown = True
                self.place_pending = False
                print(f"[TABLE] step={self.step} 工作台已落地（背包 "
                      f"{self.tables_before}→{inv.get('crafting_table', 0)}）"
                      f"→ 交给合成，合成完再拆", flush=True)
                self.tbl_stage, self.tbl_a = None, None
                self.phase = "CRAFT"
                return list(NOOP)
            print(f"[TABLE] step={self.step} 放置没生效（工作台还在背包）→ 重试", flush=True)
            self.tbl_fail += 1
            if self.tbl_fail >= 3:
                self.tbl_cool_until = self.step + 200
                print(f"[TABLE] step={self.step} 放置连续 {self.tbl_fail} 次无效 → 本局不再放工作台",
                      flush=True)
                self.tbl_stage, self.tbl_a, self.tbl_home = None, None, None
                self.tbl_home_yaw = None
                self.phase = "CRAFT"
                return list(NOOP)
            self.tbl_stage = "AIM"
            return list(NOOP)

        # ---------- ⑥ BREAK：把工作台打掉（不拆会堵死下挖） ----------
        if self.tbl_stage == "BREAK":
            # [我] 2026-12-03 批准：这条老路径也加**步数硬预算**（和 TABLE2 一样 240 步）。
            #   依据 world-4sx05lne（seed46e）：步 1743 进拆台，一直「够近却吸不到」，
            #   到步 2242 才放弃 —— 白等 499 拍，占整局五分之一。
            _b0 = getattr(self, "tbl_brk_step", None)
            if _b0 is None:
                self.tbl_brk_step, _b0 = self.step, self.step
                self.tbl_wait = 0
            if self.step - _b0 > TBL_BREAK_BUDGET:
                print(f"[TABLE] step={self.step} 拆台超时（{self.step - _b0} 步没捡回台子，"
                      f"准心={name}{cur}）→ 收手，清掉「有台子」标记", flush=True)
                self.placed_table = False
                self.tbl_stage, self.tbl_a = None, None
                self.need_teardown = False
                self.tbl_brk_step = None
                self.phase = "PAIR"
                return list(NOOP)
            # 目标格必须沿用「放置时」记下的 b —— 拆的时候人已经站在 a 格中心，
            # 用 round(px) 重新推导会得到隔壁一格（实测把 b 从 -7 推成了 -6）。
            if self.tbl_b is None or self.tbl_axis is None:
                gx, gz = self.pair_frac(observation["position"])
                self.tbl_axis = 0 if abs(gx) <= abs(gz) else 1
                c0 = int(math.floor(px if self.tbl_axis == 0 else pz))
                self.tbl_a, self.tbl_b = c0, c0 + self.tbl_side
            if self.tbl_home is None:
                self.tbl_home = (px, pz)
            if self.tbl_home_yaw is None:
                self.tbl_home_yaw = yaw
            self.tbl_break = self.tbl_break or 0
            # [我] 2026-12-05 定：拆台的目标格**直接用放置时记下的台子坐标**，
            #   不许用"人当前脚层"重算 —— 台子是放在头顶那一层（y+1）的，
            #   用 floor(py) 会差一层：f11/world-* 步 3638~3791 人 y=53、台子在 y=54，
            #   它一直朝 y=53 那格走、撞在下方石头上，40 拍不动被看门狗踢回，241 步丢掉台子。
            if self.table_pos is not None:
                tgt = tuple(self.table_pos)
            else:
                tgt = ((self.tbl_b, int(math.floor(py)), int(math.floor(pz)))
                       if self.tbl_axis == 0
                       else (int(math.floor(px)), int(math.floor(py)), self.tbl_b))
            # 背包里已经没有工作台 = 之前放的那张没落住/已被拆 → 收尾
            # [我] 2026-12-05 定：**打掉之后只走不瞄** —— 台子没了那一格就是空气，掉落物不是方块，
            #   再"瞄准那一格"只会和目标角来回掰：world-5q8pzvlr 步 3045~3204 俯仰 0°↔45° 抖了 160 拍，
            #   人一步没挪，141 步预算到点收手、台子留在地里（后面补合成因此永远推不出配方）。
            #   所以只有"还没打过"（tbl_break == 0，台子还在/还没对上）时才瞄准；打过之后只管走到掉落点。
            if self.tbl_break == 0:
                yb, pb = EnvPerception.aim_at(observation, *tgt)
                if yb != 0 or pb != 12:
                    return [0, 0, 0, pb, 12 + yb, 0, 0, 0]
            # [我] 2026-12-03：**判据改成「捡到」** —— 背包里的工作台数量涨回来才算拆完。
            # 原来「准心不在台子上」就直接判已拆，world-full8 里就这样 0 步判拆、
            # 台子还立在世界里、背包是 0 张 → 后面合铁镐连发 8 次全废。
            if inv.get("crafting_table", 0) >= max(1, self.tables_before):
                print(f"[TABLE] step={self.step} 工作台已拆并捡回（{self.tbl_break} 步，"
                      f"背包 {inv.get('crafting_table', 0)} 张）→ 复位", flush=True)
                self.tbl_stage = "RESTORE"
                self.tbl_brk_step = None
                return list(NOOP)
            if cur == tuple(tgt) and name == "crafting_table":
                self.tbl_break += 1
                if self.tbl_break > TBL_BREAK_MAX:
                    # [我] 2026-11-18：工作台必须回收 —— 真的打不破时，
                    # 「身边有台子」的标记也必须清掉（原来保持 True，
                    # 导致后面 60 格地下一直以为有台子、合成连败）。
                    print(f"[TABLE] step={self.step} 工作台打不破（{self.tbl_break} 步）"
                          f"→ 放弃拆卸，但清掉「有台子」标记", flush=True)
                    self.placed_table = False
                    self.tbl_stage, self.tbl_a = None, None
                    self.need_teardown = False
                    self.tbl_brk_step = None
                    self.phase = "PAIR"
                    return list(NOOP)
                return [0, 0, 0, 12, 12, 3, 0, 0]
            # 准心还没落到台子上（或掉在地上没捡到）→ 继续瞄/等捡，不许判「已拆」
            self.tbl_break += 1
            if self.tbl_break > TBL_BREAK_MAX * 2:
                print(f"[TABLE] step={self.step} 一直没捡回工作台（准心={name}{cur} "
                      f"期望={tgt}）→ 放弃拆卸，清掉「有台子」标记", flush=True)
                self.placed_table = False
                self.tbl_stage, self.tbl_a = None, None
                self.need_teardown = False
                self.tbl_brk_step = None
                self.phase = "PAIR"
                return list(NOOP)
            # 台子被打掉了但还没入包 → 走到掉落点去捡（掉落物要 1 格内才自动入包）
            # [我] 2026-12-05 定：**只有「石镐 / 熔炉」这一批拆台不走去捡** ——
            #   台子打掉就算拆完，掉落物后面 PAIR 继续下挖时会顺手捡到；
            #   其它（木镐、木棍…）照旧走到掉落点捡回来（后面还要用台子）。
            if (getattr(self, "table_from", None) == "PAIR"   # [我] 2026-12-05：PAIR 那条不捡
                    and self.tbl_break > 0
                    and not (cur == tuple(tgt) and name == "crafting_table")):
                print(f"[TABLE] step={self.step} 台子已打掉（{self.tbl_break} 步；"
                      f"刚合的是 {self.last_craft_item}）→ 不捡，先复位", flush=True)
                self.tbl_stage = "RESTORE"
                self.tbl_brk_step = None
                return list(NOOP)
            if self.tbl_break > 0:
                d = math.hypot(tgt[0] + 0.5 - px, tgt[2] + 0.5 - pz)
                # [我] 2026-12-03 批准：门槛 1.0 → TBL_PICK_TOL(0.5)。
                #   依据 world-4sx05lne：人站 0.86 格，被判"够近不用走过去"，
                #   结果 499 拍一次都没吸到（实际要更近才捡得起来）。
                # [我] 2026-12-05：**再收紧到 0.35，并且卡住时跳一下** ——
                #   f11/world-* 拆台 241 步超时（准心 stone 说明人没走到掉落点上）。
                if d > 0.35:
                    act = self._walk_to_xz(observation, tgt[0] + 0.5, tgt[2] + 0.5, tol=0.35)
                    if act is not None:
                        return act
                # 已经够近却还是没吸到 → 站 TBL_PICK_WAIT 拍后跳一下再等（掉落物可能卡在台阶上）
                self.tbl_wait = getattr(self, "tbl_wait", 0) + 1
                if self.tbl_wait > TBL_PICK_WAIT:
                    self.tbl_wait = 0
                    _back = getattr(self, "tbl_nudge_back", True)
                    self.tbl_nudge_back = not _back
                    print(f"[TABLE] step={self.step} 站在 {d:.2f} 格等 {TBL_PICK_WAIT} 拍没吸到"
                          f" → 跳一下 + {'后退' if _back else '前进'}挪一下再等", flush=True)
                    act = list(NOOP)
                    act[0] = 2 if _back else 1
                    act[2] = 1
                    return act
            return list(NOOP)

        # ---------- ⑦ RESTORE：先转回原朝向，再走回原位 ----------
        # 顺序不能反：左右平移是按**当前朝向**解释的，朝向不先回正，
        # 平移就会跑到另一条轴上（实测把人从 z=242 挪到 z=200）。
        if self.tbl_stage == "RESTORE":
            want = self.tbl_home_yaw if self.tbl_home_yaw is not None else yaw
            dyaw = (want - yaw + 540) % 360 - 180
            if abs(dyaw) > 8:
                yb = max(-12, min(12, int(round(dyaw / 15))))
                print(f"[TABLE] step={self.step} 复位：朝向 {yaw:.0f}° → {want:.0f}°", flush=True)
                return self.turn(yb)
            # [我] 2026-12-05 改（B）：**复位到「a 格正中心」**，不是最初记下的那个坐标 ——
            #   放置过程人没动（只对齐时挪了零点几格），回原始坐标没意义，
            #   还可能把人挪回格子边缘/水边。
            if self.tbl_a is not None:
                _center = float(self.tbl_a) + 0.5
                coord = px if self.tbl_axis == 0 else pz
                home_c = _center
                gap = coord - home_c
                if abs(gap) > PAIR_ALIGN_TOL:
                    self.tbl_restore += 1
                    if self.tbl_restore <= 20:
                        print(f"[TABLE] step={self.step} 复位：平移回原位 残差={gap:+.2f}",
                              flush=True)
                        return self.pair_strafe(observation, self.tbl_axis, gap)
                    # 复位被地形挡住（1 格台阶没有自动跳跃）→ 不死磕，交给 PAIR 重新对齐
                    print(f"[TABLE] step={self.step} 复位被挡住 残差={gap:+.2f} → 放弃精确复位",
                          flush=True)
            print(f"[TABLE] step={self.step} 已复位 ({px:.2f},{pz:.2f}) yaw={yaw:.0f}° "
                  f"→ 继续下挖", flush=True)
            self.placed_table = False
            self.need_teardown = False
            self.tbl_stage, self.tbl_a, self.tbl_home = None, None, None
            self.tbl_home_yaw = None
            self.phase = "PAIR"
            return list(NOOP)

        print(f"[TABLE] step={self.step} 未知子状态 {self.tbl_stage} → 退出事务", flush=True)
        self.tbl_stage, self.tbl_a = None, None
        self.phase = "CRAFT"
        return list(NOOP)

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
