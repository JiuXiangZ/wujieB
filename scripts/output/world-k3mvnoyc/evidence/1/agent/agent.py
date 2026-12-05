"""自动跳跃判定探针 v2：精确折返到 turnprobe 那条 1 格落差上（0 次模型调用）。

先验事实（turnprobe，同 seed 42）：
  起步 [-258.5, 72.0, -145.5]，沿 z=-145.50 朝 **-X** 走，在 x≈-263.6 处从 y=72 自由落体到 y=71。

本探针：
  1) 先原地转到 yaw=+90（6 步 × +15°）→ 朝 -X
  2) 走 30 步 → 越过落差，落到 y=71
  3) 原地转 180°（12 步 × -15°）→ yaw=-90，朝 **+X**
  4) 走 25 步 → 迎面撞上那 1 格台阶
     · y 从 71 自己升回 72 且继续前进 = 有自动跳跃
     · 水平位移归零、y 一直 71        = 没有自动跳跃
  5) 再发 20 步「前进+跳」→ 对照验证
"""
NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FORWARD = [1, 0, 0, 12, 12, 0, 0, 0]
FORWARD_JUMP = [1, 0, 1, 12, 12, 0, 0, 0]


def turn(yaw_delta=0):
    action = list(NOOP)
    action[4] = 12 + yaw_delta
    return action


def plan():
    steps = []

    def add(count, action):
        steps.extend([list(action)] * count)

    add(3, NOOP)                    # 0-2    基线
    add(6, turn(yaw_delta=1))       # 3-8    转 +90° → 朝 -X
    add(2, NOOP)                    # 9-10
    add(30, FORWARD)                # 11-40  走 -X，越过落差到 y=71
    add(2, NOOP)                    # 41-42
    add(12, turn(yaw_delta=-1))     # 43-54  转 -180° → 朝 +X
    add(2, NOOP)                    # 55-56
    add(25, FORWARD)                # 57-81  迎面撞 1 格台阶，全程不按跳
    add(20, FORWARD_JUMP)           # 82-101 对照：前进+跳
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
