"""第⑥步实验 · 开局找树砍原木：把「游戏说明书」写进提示词，让模型自己找树→靠近→破坏 log。

基线是上一层的 agent/agent.py（第③步，model_interval=20、不发图、无兜底），本目录只做实验，不覆盖基线。

与基线的四点差别
  1. 每步都发第一人称截图（模型靠画面判断树在哪一侧）
  2. model_interval = 5（20 步太迟钝：撞墙要等 20 步才换动作）
  3. 提示词给动作语义 + 6 条判断顺序，不只给格式
  4. 模型返回 {"thought": ..., "action": [...]}，thought 留下当样本；
     解析失败 / 动作非法 → 退回 noop 并打印（第④步的最小兜底）

框架契约（见 game-reference.md §6）
  框架每一步都调用 act()；转头（下标 3/4）与一次性操作（下标 5 ∈ {2,4,5,6,7}）
  只在决策步生效，非决策步必须归零。

本文件结构（从上到下）
  ① 常量区       NOOP / LIMITS / ONESHOT_OPS
  ② 提示词区     INSTRUCTIONS（动作说明书 + 判断顺序）
  ③ Agent 类
       configure / reset   框架接口
       act                 主入口：先算「连续几步没位移」，再按节奏决策
       decide              问模型、解析、校验；坏输出退回 noop
       checked             照官方示例校验 8 整数动作
       build_prompt        说明书 + 当前状态（不含图片字段，图片单独传）
"""
import json

from model_api import ModelClient

# ---- ① 常量区 ----
NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
LIMITS = [3, 3, 4, 25, 25, 8, 244, 36]
ONESHOT_OPS = (2, 4, 5, 6, 7)   # 只生效一次，非决策步必须归零
# 下标 5 的 4/5/6/7 都依赖背包第 7 格有物品：空背包会直接让整局崩掉
# （MineDojo 源码 nn_action_space_wrapper.py L142：Trying to destroy air）。
# 7 号「销毁」是销毁背包里的物品，不是挖方块；挖方块用 3 号「攻击」。
FORBIDDEN_OPS = {7: 3, 4: 0, 5: 0, 6: 0}


# ---- ② 提示词区 ----
INSTRUCTIONS = """你在 Minecraft 1.11.2 里控制一个角色。背包一开始是空的。
唯一目标：把原木（树干方块）挖进背包。图片是你此刻第一人称看到的画面。

动作 = 8 个整数：
[0] 前后：0=不动 1=前进 2=后退
[1] 平移：0=不动 1=左 2=右
[2] 0=不动 1=跳 2=潜行 3=疾跑
[3] 俯仰：12=不变；数值变大=低头；每格 15°
[4] 转头：12=不变；数值变大=向右转；每格 15°；左转写 11
[5] 操作：0=不做 1=使用 2=丢弃 3=攻击（对准方块连按就是挖）
[6] 合成编号：一律填 0
[7] 背包格子：一律填 0

规则：
- 移动类（0/1/2）会连续重复 5 步；转头（3/4）和操作（5）只生效一次。
- 挖方块用下标5=3（攻击），不是 7；7 是丢背包物品，空背包会崩，绝对不要用。
- crosshair_hit.block_name 是准心正对的方块，block_distance 是准心到它的米数。
- 树干方块名是 wood（有些树是 log / log2）；block_distance < 4.5 才够得着。
- 徒手挖一个原木要连按约 60 步（约 12 次决策），挖的时候人别动，一直发下标5=3。
- 挖断后原木会直接进背包，看 inventory 里出现 wood/log 就成功了。

判断顺序（命中一条就照做）：
1. 准心是 wood/log/log2 且 block_distance < 4.5 → 只发 [0,0,0,12,12,3,0,0]，一直挖到背包出现原木。
2. 准心是 wood/log/log2 但距离 >= 4.5 → 前进靠近，别转头。
3. 画面能看到树干（棕色竖条、上方有绿叶）但没对准 → 树在画面右侧发 [0,0,0,12,13,0,0,0]，在左侧发 [0,0,0,12,11,0,0,0]，一次 15°。
4. crosshair_hit 是 none_in_range → 前进，找树。
5. stuck_steps >= 3（被挡住）→ 前进+跳 [1,0,1,12,12,0,0,0]；再不动就转头 30°。
6. 只有真的无路可走才输出 noop。

只输出一个 JSON 对象，不要 markdown：
{"thought": "一句话说你现在看到什么、准备做什么", "action": [8个整数]}"""


# ---- ③ Agent 类 ----
class Agent:
    def configure(self, config):
        self.settings = config["agent"]
        self.interval = self.settings.get("model_interval", 5)
        self.client = ModelClient(config=config,
                                  max_output_tokens=self.settings.get("max_output_tokens", 192))

    def reset(self, goal):
        self.goal = goal
        self.step = 0
        self.calls = 0
        self.failures = 0
        self.action = None
        self.last_pos = None
        self.stuck = 0
        self.thoughts = []

    def act(self, observation):
        # 每步先算「连续几步没位移」，模型据此判断自己是不是被挡住了
        pos = observation["position"]
        moved = 999.0
        if self.last_pos is not None:
            moved = ((pos[0] - self.last_pos[0]) ** 2
                     + (pos[2] - self.last_pos[2]) ** 2) ** 0.5
        self.last_pos = list(pos)
        self.stuck = self.stuck + 1 if moved < 0.03 else 0

        new_decision = self.step % self.interval == 0
        if new_decision:
            self.action = self.decide(observation)
        self.step += 1
        action = list(self.action or observation["noop_action"])
        if not new_decision:
            # 转头与一次性操作只生效一次，非决策步必须归零
            action[3] = action[4] = 12
            if action[5] in ONESHOT_OPS:
                action[5] = 0
        return action

    def decide(self, observation):
        image = observation.get("image_jpeg_base64") or ""
        self.calls += 1
        text = self.client.chat(self.build_prompt(observation),
                                images=[image] if image else ())
        try:
            data = json.loads(text)
            thought = data.get("thought", "") if isinstance(data, dict) else ""
            action = self.sanitize(self.checked(data["action"] if isinstance(data, dict) else data))
            self.thoughts.append(thought)
            print(f"[TREE] call #{self.calls} thought={thought} action={action}", flush=True)
            return action
        except (ValueError, KeyError, TypeError) as error:   # 第④步最小兜底：坏输出不中断整局
            self.failures += 1
            print(f"[TREE] call #{self.calls} 坏输出 {error!r} -> noop", flush=True)
            return list(NOOP)

    def sanitize(self, action):
        # 空背包时 4/5/6/7 都会让 MineDojo 直接抛错（整局崩），必须挡在进环境之前
        action = list(action)
        if action[5] in FORBIDDEN_OPS:
            print(f"[TREE] call #{self.calls} 拦截危险操作 5={action[5]} -> {FORBIDDEN_OPS[action[5]]}",
                  flush=True)
            action[5] = FORBIDDEN_OPS[action[5]]
        return action

    def checked(self, action):
        # 照官方 model_agent.py L43-47：必须恰好 8 个整数，且每项在范围内
        if (not isinstance(action, list) or len(action) != 8
                or any(type(value) is not int or not 0 <= value < limit
                       for value, limit in zip(action, LIMITS))):
            raise ValueError("model must return a valid eight-integer MineDojo action")
        return action

    def build_prompt(self, observation):
        # 图片字段单独通过 images 传，塞进文本会浪费几十万字符
        state = {key: value for key, value in observation.items() if key != "image_jpeg_base64"}
        state["stuck_steps"] = self.stuck
        state["recent_thoughts"] = self.thoughts[-3:]
        return INSTRUCTIONS + "\n\n当前状态：\n" + json.dumps(state, ensure_ascii=False)
