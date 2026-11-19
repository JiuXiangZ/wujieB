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

from model_api import ModelClient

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
NEED_LOGS = 5                 # 木制全套 + 备一张带到矿井的工作台 = 4 个原木
CRAFT_INDEX = {               # 官方 action_items.json 的 craft_smelt_items 编号
    "planks": 29, "stick": 41, "crafting_table": 7,
    "wooden_pickaxe": 219, "stone_pickaxe": 207,
    "furnace": 119, "iron_ingot": 239, "iron_pickaxe": 146,
    "coal": 227, "torch": 48,
}
CRAFT_COOLDOWN = 3            # 发一次合成后等几步再读背包
PLACE_COOLDOWN = 3            # 放置工作台后等几步再看 nearby_tools
CRAFT_RETRY_MAX = 6           # 同一目标连续无进展几次就放弃
TABLES_WANTED = 2             # 工作台做 2 张：1 张地面用，1 张带到矿井下用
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
STONE_PICKS_WANTED = 2       # [我] 2026-11-17：带两把石镐下矿（一局要挖 ~130 格）
STICKS_WANTED = 12           # [我] 2026-11-17：木棍合 3 次（12 根）再下矿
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
TUN_MINE_MAX = 100       # 水平矿道：单个方块最多攻击步数
TUN_RETREAT_MAX = 4      # 回退循环最多几轮（每轮沿来路退 3 格）
TUN_RETREAT_CELLS = 3    # 每轮回退几格
TUN_NO_ORE_MAX = 20      # 连续挖多少格没见矿就换方向
TUN_MAX_STEPS = 6000     # 水平矿道总步数上限（2026-11-12 由 1500 提高：
                         # 1500 步只够挖 30 格，撞矿概率太低；正式局无步数上限，
                         # 受 3600 秒约束，6000 步 ≈ 130 格）
PICK_RANK = {"wooden_pickaxe": 1, "stone_pickaxe": 2, "iron_pickaxe": 3}
# 拆工作台「砍多少步算打不破」：工作台硬度 2.5，徒手/镐敲都约 75 tick = 75 步
# （石头 1.5 硬度实测 17~22 步就破，对得上「1 步 = 1 tick」）。
# 原来只给 80 步 —— 只比理论值多 5 步，实战必失败（world-pumz57ix 步 447 实测）。
TBL_BREAK_MAX = 240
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
TUN_FORCE_HDIR = (0, 1)
TUN_ADV_CLEARS_MAX = 12  # 同一处最多清几次（沙砾会连锁塌落，4 次不够）→ 超了才停手
TUN_STABLE = 2           # 「准心不再命中该格」要连续几步才算稳定（防读数抖动误判）
# 沙土类（沙砾/沙子）：镐对它没有加速，破一块照样约 18 步，但**照样扣 1 点耐久**。
# [我] 2026-11-18：清这种方块前先把手里换成泥土，破完再换回镐 —— 省耐久，速度不变。
TUN_GRAVEL = {"gravel", "sand"}
TUN_SWAP_ITEM = "dirt"   # 换手用的杂物（优先泥土，没有就跳过换手）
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
                "double_plant", "snow_layer", "air"}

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
        # ---- ⑦ 矿脉收尾（整局级，不能被「隧道重启」清掉）----
        self.vein_last_ore = None   # 最后打掉的那块矿（收尾时熔炉的目标格）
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
        self.pair_base_yaw = None   # 基准朝向（轴线按它定义，每层摆回它）
        self.pair_target = None     # 当前目标格（一律取自准心 traced_block）
        self.perc = EnvPerception()   # 独立感知模块：只给事实，不做决策
        self.spawn = None
        self.done = False

    # ---------- 主循环：环境每步调用一次 ----------
    def act(self, observation):
        self.step += 1
        # 累计获得口径：石镐数量取历史最大值（磨坏减少不影响它）
        try:
            _sp = sum(int(it.get("quantity", 0)) for it in (observation.get("inventory") or [])
                      if it.get("item_id") == "stone_pickaxe")
        except (TypeError, ValueError):
            _sp = 0
        if _sp > self.picks_peak:
            self.picks_peak = _sp
        pos = observation["position"]
        self.pos_hist.append((pos[0], pos[2]))
        if len(self.pos_hist) > 8:
            self.pos_hist.pop(0)
        if self.spawn is None:
            self.spawn = (pos[0], pos[2])

        if self.done:
            return list(NOOP)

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
            # v3.1：这里原来直接 return FORWARD，被地形卡住就永远前进且不打日志
            self.walk += 1
            if self.walk >= S3_MAX:
                self.walk, self.phase = 0, "S0"
                print(f"[NAV] step={self.step} S3 够不到树干且走不动 → 回 S0", flush=True)
                return list(NOOP)
            return list(FORWARD)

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

    def cobble_need(self, observation):
        """还差多少圆石：石镐 3 + 熔炉 8，已有则不重复计。"""
        inv = self.inv_counts(observation)
        need = 0
        picks = inv.get("stone_pickaxe", 0)
        if picks < STONE_PICKS_WANTED:          # 两把石镐（耐久不够一把用完整局）
            need += STONE_NEED * (STONE_PICKS_WANTED - picks)
        if inv.get("furnace", 0) < 1:
            need += FURNACE_NEED
        return need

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
    TUN_BRANCH = (6, -12, -6, 6, -12, -6)   # 分支循环的转向序列（±15° 档位）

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
        """把朝向摆到指定 yaw/pitch；已到位返回 None。"""
        cur = observation["orientation"]
        dyaw = (yaw_target - cur["yaw"] + 540) % 360 - 180
        yb = 0 if abs(dyaw) <= 7 else max(-12, min(12, int(round(dyaw / 15))))
        pb = max(0, min(24, 12 + int(round((pitch_target - cur["pitch"]) / 15))))
        if yb == 0 and pb == 12:
            return None
        return self.aim(yb, pb)

    def _tun_center_move(self, observation, cx, cz):
        """朝目标列中心挪；已居中返回 None。cx/cz 是目标列中心坐标。"""
        px, _, pz = observation["position"]
        for axis, target, cur in ((0, cx, px), (1, cz, pz)):
            if target is None:
                continue
            gap = cur - target
            if abs(gap) > 0.12:
                return self.pair_strafe(observation, axis, gap)
        return None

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

        # ⑨ 火把支线（[我] 2026-11-17 定）：矿道里一挖到煤，就插一段
        #   合成 1 次火把 → 在脚下放一根 → 切回石镐，然后继续原来的流程。
        #   （铁镐一到手本局就结束，所以火把必须在铁镐之前做完）
        if self.torch_stage != "DONE":
            act = self.torch_task(observation)
            if act is not None:
                return act

        # 背包已经实得够数（掉落物后到也算）→ 立刻收尾放熔炉（[我] 2026-11-17）。
        # 只在最后那块矿就在身边时接，走远了就先继续掘进（下次路过再收）。
        if self._vein_cap_ready(observation):
            ox, oy, oz = self.vein_last_ore
            if (abs(ox + 0.5 - px) <= 5.0 and abs(oy - py) <= 4.0
                    and abs(oz + 0.5 - pz) <= 5.0):
                self._vein_enter_cap(observation, self.vein_last_ore)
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
                self.tun_v2_stage = "MINE_U"
                return [0, 0, 0, 12, 12, 3, 0, 0]
            if cur == l:                       # 头格已经是空的
                self.tun_v2_stage = "AIM_L"
                return list(NOOP)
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
            self.tun_v2_stage = "BRANCH"
            return list(NOOP)

        # ---- 4 · 居中（两轴）----
        if self.tun_v2_stage == "CENTER":
            tgt = self.tun_target or (int(math.floor(px)), int(math.floor(pz)))
            move = self._tun_center_move(observation, tgt[0] + 0.5, tgt[1] + 0.5)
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
                self.tun_v2_stage = "RETREAT"
                return list(NOOP)
            bins = self.TUN_BRANCH[self.tun_branch_i]
            self.tun_hdir = self._tun_rot(self.tun_hdir, bins)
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
            if (int(math.floor(px)), int(math.floor(pz))) != tgt:
                return list(FORWARD)
            self.tun_path = self.tun_path[:-k]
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
                     "pending": []}
        print(f"[VEIN] step={self.step} 第一块矿 {cell} 规则={rule} u={u} "
              f"已挖 {self.vein_mined}/{self.VEIN_NEED}", flush=True)
        return True

    def _vein_pending_or_done(self, observation, why):
        """这段矿挖不下去 → 先改试本轮扫描到的其它矿；全都不行才回矿道。"""
        v = self.vein
        rest = list(v.get("pending") or [])
        while rest:
            slot, cell = rest.pop(0)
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
            yb, pb = EnvPerception.aim_at(observation, *t)
            if (yb != 0 or pb != 12) and v["aim"] < 12:
                v["aim"] += 1
                return self.aim(yb, pb)
            v["aim"] = 0
            if cur == t:
                v["atk"] = v.get("atk", 0) + 1
                return [0, 0, 0, 12, 12, 3, 0, 0]
            if not v.get("atk"):
                print(f"[VEIN] step={self.step} 铁矿 {t} 对不准（准心={name}{cur}）",
                      flush=True)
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
        if self.vein_cap_failed or self.furnace_ready or self.vein_last_ore is None:
            return False
        return self.inv_counts(observation).get("iron_ore", 0) >= self.VEIN_NEED

    def _vein_enter_cap(self, observation, cell):
        """建收尾状态：目标格 = 最后打掉的那块矿的坐标（熔炉放这里）。"""
        px, _, pz = observation["position"]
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
                    and not self.table_gave_up:
                if self.tbl_stage is None:
                    self.tbl_stage = "ALIGN"
                return "TABLE"
            return "CRAFT"

        # 木镐之后：圆石不够就去挖，够了就去合成石镐 / 熔炉
        # 挖矿停手不再是永久放弃：隔 DIG_RETRY_STEPS 步、且未超重试上限时，允许再挖
        can_dig = (not self.dig_failed) or (
            self.dig_fail_at is not None
            and self.step - self.dig_fail_at >= DIG_RETRY_STEPS
            and self.dig_retries < DIG_MAX_RETRIES)
        need = self.cobble_need(observation)
        cob = inv.get("cobblestone", 0)
        if need > 0 and cob < need and can_dig:
            if self.dig_failed:
                self.dig_failed = False        # 到达重试窗口 → 重新允许挖
                self.dig_probe = 0             # 让 dig_pair 从 ALIGN 重新开局，不继承上次的残状态
                print(f"[DIG] step={self.step} 重试挖矿（第 {self.dig_retries + 1} 轮）",
                      flush=True)
            return "PAIR"
        # 圆石够了但石镐/熔炉还没出来：3x3 合成必须先有工作台（木镐同理）。
        if self.table_needed(observation):
            if (not self.placed_table and inv.get("crafting_table", 0) >= 1
                    and not self.table_gave_up):
                if self.tbl_stage is None:
                    self.tbl_stage = "ALIGN"
                return "TABLE"
            return "CRAFT"
        # 已经不需要 3x3 了：放在那里的工作台按约定破坏回收（所有情况都拆）
        if self.placed_table and self.need_teardown:
            if self.tbl_stage is None:
                self.tbl_stage = "BREAK"
            return "TABLE"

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
                or (inv.get("furnace", 0) < 1 and cob >= FURNACE_NEED)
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
        furnace = inv.get("furnace", 0) >= 1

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
                and not self.table_gave_up:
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

        # 2.5) 木棍先备到 12 根（[我] 2026-11-17：多合一次，后面熔炼/火把/铁镐都够）
        if sticks < STICKS_WANTED:
            if planks < 2:
                if logs > 0:
                    return ("craft", "planks")
                return None
            return ("craft", "stick")

        # 3) 石镐 ×2（每把 3 圆石，不够就返回 None 交给 DIG）
        # [我] 2026-11-18：按「累计获得」判（含开局预设那把），磨坏一把不再补；
        # 但一把都不剩时必须能再合（否则没法干活）。
        if self.picks_peak < STONE_PICKS_WANTED or inv.get("stone_pickaxe", 0) < 1:
            if sticks < 2:
                if planks < 2:
                    return ("craft", "planks") if logs > 0 else None
                return ("craft", "stick")
            if cob < STONE_NEED:
                return None
            return ("craft", "stone_pickaxe")

        # 4) 熔炉（8 圆石）
        if not furnace:
            if cob < FURNACE_NEED:
                return None
            return ("craft", "furnace")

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
            if inv_now.get("wooden_pickaxe", 0) >= 1 and need_cob > 0:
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
            self.phase = "S0"
            self.tree_wp, self.walk = None, 0
            print(f"[NAV] step={self.step} 合成缺素材（圆石 {inv_now.get('cobblestone', 0)}"
                  f"/{need_cob}）→ 回 S0 继续砍树", flush=True)
            return list(NOOP)

        kind, name = plan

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
                      f"{self.table_pos}（yaw{'%+d' % yb} 俯仰{'%+d' % pb - 12}）", flush=True)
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

    def dig_pair(self, observation):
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
            if abs(dyaw) > 7:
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
                print(f"[PAIR] step={self.step} 第一格下方是 {name} → 停手（不往空洞/流体里降）",
                      flush=True)
                self.mark_dig_failed()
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
            if abs(dyaw) > 7 or pb != 12:
                yb = 0 if abs(dyaw) <= 7 else max(-12, min(12, int(round(dyaw / 15))))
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
                    return self._smelt_give_up("背包里没有工作台")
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
                return self._smelt_give_up("木板不足，做不出木棍")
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
        yb = 0 if abs(dyaw) <= 7 else max(-12, min(12, int(round(dyaw / 15))))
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
    def table_task(self, observation):
        hit = observation.get("crosshair_hit") or {}
        name = hit.get("block_name")
        dist = hit.get("block_distance")
        cur = (hit.get("traced_block_x"), hit.get("traced_block_y"),
               hit.get("traced_block_z"))
        px, py, pz = observation["position"]
        yaw = observation["orientation"]["yaw"]
        inv = self.inv_counts(observation)

        # ---------- 初始化：确定 a / b 两格 ----------
        if self.tbl_stage in (None, "ALIGN") and self.tbl_a is None:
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
            if abs(dyaw) > 7:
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
                    self.table_gave_up = True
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
            if abs(dyaw) > 7:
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
                self.tbl_mine += 1
                if self.tbl_mine == 1:
                    print(f"[TABLE] step={self.step} b 格 {b_same} 不是空的（{name}）"
                          f"→ 先挖空它", flush=True)
                return [0, 0, 0, 12, 12, 3, 0, 0]
            yb, pb = EnvPerception.aim_at(observation, *tgt)
            if yb != 0 or pb != 12:
                return [0, 0, 0, pb, 12 + yb, 0, 0, 0]
            if cur != tgt:
                self.tbl_tries += 1
                if self.tbl_tries > 12:
                    print(f"[TABLE] step={self.step} 对不准 b 的地面（准心={name}@{dist} "
                          f"目标={tgt}）→ 换一侧再试", flush=True)
                    self.tbl_stage = None
                    self.tbl_a = None
                    self.tbl_tries = 0
                    self.tbl_mine = 0
                    self.tbl_side = -self.tbl_side     # a-1 放不下就换 a+1
                    self.tbl_fail += 1
                    if self.tbl_fail >= 4:
                        self.table_gave_up = True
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
            print(f"[TABLE] step={self.step} 对准 b 的地面 {name}@{dist:.2f} 目标={tgt} → 放置 "
                  f"slot={slot}", flush=True)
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
                self.table_gave_up = True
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
            tgt = ((self.tbl_b, int(math.floor(py)), int(math.floor(pz)))
                   if self.tbl_axis == 0
                   else (int(math.floor(px)), int(math.floor(py)), self.tbl_b))
            # 背包里已经没有工作台 = 之前放的那张没落住/已被拆 → 收尾
            yb, pb = EnvPerception.aim_at(observation, *tgt)
            if yb != 0 or pb != 12:
                return [0, 0, 0, pb, 12 + yb, 0, 0, 0]
            if name == "crafting_table":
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
                    self.phase = "PAIR"
                    return list(NOOP)
                return [0, 0, 0, 12, 12, 3, 0, 0]
            print(f"[TABLE] step={self.step} 工作台已拆（{self.tbl_break} 步）→ 复位", flush=True)
            self.tbl_stage = "RESTORE"
            return list(NOOP)

        # ---------- ⑦ RESTORE：先转回原朝向，再走回原位 ----------
        # 顺序不能反：左右平移是按**当前朝向**解释的，朝向不先回正，
        # 平移就会跑到另一条轴上（实测把人从 z=242 挪到 z=200）。
        if self.tbl_stage == "RESTORE":
            want = self.tbl_home_yaw if self.tbl_home_yaw is not None else yaw
            dyaw = (want - yaw + 540) % 360 - 180
            if abs(dyaw) > 7:
                yb = max(-12, min(12, int(round(dyaw / 15))))
                print(f"[TABLE] step={self.step} 复位：朝向 {yaw:.0f}° → {want:.0f}°", flush=True)
                return self.turn(yb)
            if self.tbl_home is not None:
                coord = px if self.tbl_axis == 0 else pz
                home_c = self.tbl_home[0] if self.tbl_axis == 0 else self.tbl_home[1]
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
