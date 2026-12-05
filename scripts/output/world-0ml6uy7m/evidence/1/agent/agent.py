"""自动跳跃判定探针（0 次模型调用）。

先验事实（来自 turnprobe，同一 seed 42 / 同一条 z=-145.50 直线）：
  起步 [-258.75, 72.0, -145.50]，朝 -X 走时在 x≈-263.6 处从 y=72 **自由落体** 到 y=71。

本探针做的事：
  1) 原地转 180°（yaw 每步 -15°，共 12 步）→ 改朝 +X
  2) 沿同一条线走回去 60 步，**全程不按跳** → 看能不能自己爬上那 1 格台阶
     · y 从 71 升回 72 且水平位移继续 = 有自动跳跃
     · 水平位移卡到 0、y 不动        = 没有自动跳跃（必须显式跳）
  3) 再发 20 步「前进+跳」（action[2]=1）→ 验证 jump 位是否真的能上台阶
"""
NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FORWARD = [1, 0, 0, 12, 12, 0, 0, 0]
FORWARD_JUMP = [1, 0, 1, 12, 12, 0, 0, 0]


def turn(yaw_delta=0, pitch_delta=0):
    action = list(NOOP)
    action[4] = 12 + yaw_delta
    action[3] = 12 + pitch_delta
    return action


def plan():
    steps = []

    def add(count, action):
        steps.extend([list(action)] * count)

    add(3, NOOP)                       # 0-2   基线
    add(12, turn(yaw_delta=-1))        # 3-14  转 180°（-15°/步）→ 改朝 +X
    add(2, NOOP)                       # 15-16 稳定
    add(60, FORWARD)                   # 17-76 走回台阶，全程不按跳
    add(20, FORWARD_JUMP)              # 77-96 前进+跳（验证 jump 位）
    return steps


PLAN = plan()


class Agent:
    def configure(self, config):
        self.length = len(PLAN)

    def reset(self, goal):
        pass

    def act(self, observation):
        step = observation["step"]
        return list(PLAN[step]) if step < self.length else list(NOOP)
