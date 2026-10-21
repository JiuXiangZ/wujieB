"""后退原语标定探针：动作全部写死，0 次模型调用。

要回答的一个问题：
  「后退」是动作空间里的一个原生参数（index 0 取某个值），
  还是必须靠「原地转 180° + 前进」绕出来？

已知（来自前 3 次探针）：
  · index 0 = 1 已由多次实跑确认会平移（稳态 0.216 格/步）；
  · index 0 = 0 在 5dyz_m7z 的 31 步基线里位移恒为 0.000
    —— 但那一局朝向正对一堵 2 格墙，**可能是被墙堵住，而不是「0 就是不动」**；
  · index 0 = 2 从未跑过。

所以本探针在同一局里，**双向各测一遍**（原朝向 + 转 180° 后），
只要其中一遍前方是空的，就能定死这三个取值的语义。

顺带（同一局跑掉，省一次 4 分钟）：
  pitch bin 18 是否一步 +90°（抬头）、yaw bin 0 是否一步 −180°（掉头）。

结果不用写文件：框架的 steps.jsonl 每步都记了 action / after.position / after.orientation。
"""
NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FORWARD = [1, 0, 0, 12, 12, 0, 0, 0]
CAND_A2 = [2, 0, 0, 12, 12, 0, 0, 0]   # 待测：index 0 = 2
CAND_A0 = [0, 0, 0, 12, 12, 0, 0, 0]   # 待测：index 0 = 0


def turn(yaw_delta=0, pitch_delta=0):
    action = list(NOOP)
    action[4] = 12 + yaw_delta    # 下标 4 = yaw
    action[3] = 12 + pitch_delta  # 下标 3 = pitch
    return action


def plan():
    steps = []

    def add(count, action):
        steps.extend([list(action)] * count)

    # ---- 第一轮：原朝向下测三个取值 ----
    add(3, NOOP)                       # 0-2    基线
    add(6, FORWARD)                    # 3-8    参考：前进（已知会动）
    add(2, NOOP)                       # 9-10
    add(6, CAND_A2)                    # 11-16  待测 2
    add(2, NOOP)                       # 17-18
    add(6, CAND_A0)                    # 19-24  待测 0

    # ---- 转 180°，第二轮：再测一遍（避开「正前方是墙」的干扰）----
    add(2, NOOP)                       # 25-26
    add(12, turn(yaw_delta=-1))        # 27-38  连发 12 格 = 180°
    add(2, NOOP)                       # 39-40
    add(6, FORWARD)                    # 41-46  参考：转后前进
    add(2, NOOP)                       # 47-48
    add(6, CAND_A2)                    # 49-54  待测 2（转后）
    add(2, NOOP)                       # 55-56
    add(6, CAND_A0)                    # 57-62  待测 0（转后）

    # ---- 转回原朝向 ----
    add(2, NOOP)                       # 63-64
    add(12, turn(yaw_delta=1))         # 65-76  转回

    # ---- 附带：转向能否一步到位（2 步就能定，不另开一局）----
    add(2, NOOP)                       # 77-78
    add(1, turn(pitch_delta=6))        # 79     pitch 12->18：一步抬头 90°？
    add(2, NOOP)                       # 80-81
    add(1, turn(yaw_delta=-12))        # 82     yaw 12->0：一步掉头 180°？
    add(2, NOOP)                       # 83-84
    add(1, turn(pitch_delta=-6))       # 85     pitch 复位
    add(2, NOOP)                       # 86-87
    add(6, FORWARD)                    # 88-93  收尾：看朝向是否已复位
    return steps


PLAN = plan()

assert len(PLAN) <= 100, len(PLAN)


class Agent:
    def configure(self, config):
        self.length = len(PLAN)

    def reset(self, goal):
        pass

    def act(self, observation):
        step = observation["step"]
        return list(PLAN[step]) if step < self.length else list(NOOP)
