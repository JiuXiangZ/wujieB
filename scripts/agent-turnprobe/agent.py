"""转向标定探针：动作全部写死，0 次模型调用。

要测的三件事：
  1) action[3]（pitch）/ action[4]（yaw）每格实际转多少度；
  2) 小于 12 与大于 12 分别往哪个方向转；
  3) 连发同一个转向，是「每步累加」还是「被设成某个绝对值」。

副产品：最后 80 步只发「前进」（不按跳），记录 y 是否升高 —— 自动跳跃的旁证。

结果不需要写文件：框架的 steps.jsonl 每一步都记了 after.orientation / after.position。
"""
NOOP = [0, 0, 0, 12, 12, 0, 0, 0]


def turn(yaw_delta=0, pitch_delta=0):
    action = list(NOOP)
    action[4] = 12 + yaw_delta    # 下标 4 = yaw
    action[3] = 12 + pitch_delta  # 下标 3 = pitch
    return action


def plan():
    steps = []

    def add(count, action):
        steps.extend([list(action)] * count)

    add(3, NOOP)                            # 0-2   基线
    add(1, turn(yaw_delta=1))               # 3     yaw 12->13
    add(2, NOOP)                            # 4-5
    add(1, turn(yaw_delta=1))               # 6     yaw 再 +1（判断累加 / 绝对值）
    add(2, NOOP)                            # 7-8
    add(1, turn(yaw_delta=-1))              # 9     yaw 12->11
    add(2, NOOP)                            # 10-11
    add(5, turn(yaw_delta=1))               # 12-16 连发 5 次，看每步增量
    add(2, NOOP)                            # 17-18
    add(1, turn(pitch_delta=1))             # 19    pitch 12->13
    add(2, NOOP)                            # 20-21
    add(1, turn(pitch_delta=-1))            # 22    pitch 12->11
    add(2, NOOP)                            # 23-24
    add(5, turn(pitch_delta=1))             # 25-29 连发 5 次
    add(2, NOOP)                            # 30-31
    add(80, [1, 0, 0, 12, 12, 0, 0, 0])     # 32-111 只前进，不按跳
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
