"""第③步 · 最小闭环：框架每步发观测 → 问模型要动作 → 返回 8 个整数。

与官方离线示例的区别：示例里 act() 只有一行「永远前进」（没有 AI），
这里换成「每 model_interval 步问一次模型」。

本版**不加兜底**：模型返回不合法直接抛错（照官方 model_agent.py），
留作第④步「加兜底」的对比基线；本步不发截图。
"""
import json

from model_api import ModelClient


class Agent:
    def configure(self, config):
        self.settings = config["agent"]
        self.interval = self.settings.get("model_interval", 20)
        self.client = ModelClient(config=config,
                                  max_output_tokens=self.settings.get("max_output_tokens", 256))

    def reset(self, goal):
        self.goal = goal
        self.step = 0
        self.action = None
        self.calls = 0  # M2 · 本局模型调用次数（框架另有一份权威账在 budget.json）

    def act(self, observation):
        new_decision = self.step % self.interval == 0
        if new_decision:
            text = self.client.chat(self.build_prompt(observation))
            self.calls += 1
            print(f"[M2] model call #{self.calls}: {text[:200]}", flush=True)
            self.action = self.checked(json.loads(text))
        self.step += 1
        action = list(self.action or observation["noop_action"])
        if not new_decision:
            # 转头与一次性操作只生效一次，非决策步必须归零
            action[3] = action[4] = 12
            if action[5] in (2, 4, 5, 6, 7):
                action[5] = 0
        return action

    def checked(self, action):
        # 照官方 model_agent.py L43-47：不合法直接抛错，作为第④步"不加兜底"的基线
        limits = [3, 3, 4, 25, 25, 8, 244, 36]
        if (not isinstance(action, list) or len(action) != 8
                or any(type(value) is not int or not 0 <= value < limit
                       for value, limit in zip(action, limits))):
            raise ValueError("model must return a valid eight-integer MineDojo action")
        return action

    def build_prompt(self, observation):
        # 观测里带一张 400x640 的真实 JPEG（base64），本步不发图，只拼数值字段
        state = {key: value for key, value in observation.items() if key != "image_jpeg_base64"}
        return (
            "You control Minecraft. Return ONLY a JSON array of 8 integers, no markdown. "
            "Dimensions: forward/back 0..2, left/right 0..2, jump/sneak/sprint 0..3, "
            "pitch/yaw each 0..24 (12 means no rotation), operation 0..7, craft item 0..243, "
            "inventory slot 0..35. Operation 0=noop,1=use,2=drop,3=attack,4=craft,5=equip,6=place,7=destroy. "
            "Use the supplied noop as a starting point. Your action will repeat for "
            + str(self.interval) + " steps; rotation and craft/equip/place/drop/destroy execute only once. "
            "Inventory contains exact slot records. crosshair_hit sees only the first local block, not through walls. "
            "craftable is a hint; verify inventory changes after crafting.\n"
            + json.dumps({"goals": self.goal, **state}, ensure_ascii=False)
        )
