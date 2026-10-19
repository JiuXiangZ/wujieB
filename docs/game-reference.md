# 无界探索（B 赛道）· 参数速查

> 用途：写策略前必须记住的两张表（观测 12 字段 + 动作 8 数字）及配套机制。
> 来源：官方开发包 `wujie-world-starter` 内的 `evaluation_adapters/pdf_runner.py`、`model_agent.py`、`minecraft_actions.py`、`action_items.json`；以及本地实跑产物 `practice-output/`。
> 结论以官方代码为准，标注「待实测」的条目尚未验证。

---

## 1. 观测：每一步给你的 12 个字段

| # | 字段 | 含义 | 取值形态 |
|---|---|---|---|
| 1 | `image_jpeg_base64` | 第一人称屏幕画面 | Base64 编码的 JPEG 字符串（400×640，quality 90）；教学场景可能为空串 |
| 2 | `inventory` | 背包记录 | 槽位记录（名称 / 数量等并行数组） |
| 3 | `position` | 世界坐标 | `[x, y, z]` 浮点数 |
| 4 | `orientation` | 朝向 | `{"yaw": 水平转角, "pitch": 俯仰角}` |
| 5 | `health` | 生命值 | 浮点数，满血 `20.0` |
| 6 | `noop_action` | 「不动」的标准动作 | 8 个整数，通常为 `[0,0,0,12,12,0,0,0]` |
| 7 | `step` | 当前步数 | 整数 |
| 8 | `step_limit` | 步数上限 | 教学场景 `null`，计分场景为整数 |
| 9 | `crosshair_hit` | 准心正对的方块 | 字典：`block_name`、`block_distance`、`traced_block_x/y/z`、`harvest_level`、`is_tool_not_required`、`range_meters`(=10) |
| 10 | `craftable` | 当前可合成/熔炼的物品 | 名称列表（实时提示，合成后需自行核对背包） |
| 11 | `nearby_tools` | 附近可用的设施 | `{"table": 布尔, "furnace": 布尔}` |
| 12 | `last_action` | 上一步实际执行的动作 | 8 个整数或 `null` |

补充：准心探测距离为 **10 米**（环境用 `lidar_rays=[(0.,0.,10.)]`）；**准心只能看到最近的第一个方块，穿不过墙**。

---

## 2. 动作：你要返回的 8 个整数

数组顺序即下标，取值范围 `limits = [3, 3, 4, 25, 25, 8, 244, 36]`。

| 下标 | 管什么 | 范围 | 含义 |
|---|---|---|---|
| **0** | 前进 / 后退 | 0~2 | `1`=前进、`2`=后退、`0`=不动 |
| **1** | 左右平移 | 0~2 | `1`=左、`2`=右、`0`=不动 |
| **2** | 跳 / 潜行 / 疾跑 | 0~3 | `1`=跳、`2`=潜行、`3`=疾跑、`0`=不动（**按官方描述顺序推断，未实测**）|
| **3** | 上下看（俯仰） | 0~24 | **`12` = 不转** |
| **4** | 左右看（转头） | 0~24 | **`12` = 不转** |
| **5** | 操作 | 0~7 | `0`=不做、`1`=使用、`2`=丢弃、`3`=攻击、`4`=合成、`5`=装备、`6`=放置、`7`=销毁 |
| **6** | 合成哪个物品 | 0~243 | 编号查同目录 `action_items.json` 的 `craft_smelt_items` |
| **7** | 背包格子 | 0~35 | 配合 `1`/`5`/`6`/`7` 号操作使用 |

标准「不动」动作（`noop_action`）：`[0, 0, 0, 12, 12, 0, 0, 0]`。

**合法性**：必须恰好 8 个整数且每一项在范围内；**任一项越界或格式不对 → 该步动作被丢弃，自动改为「不动」并记为无效动作**。

---

## 3. 动作怎么生效（最容易踩坑的地方）

- **一个动作会连续重复执行**：默认每 **20 步**才重新决策一次，期间重复使用上一次的动作。
  - 澄清：这个 **20 是官方示例 `model_agent.py` 自己的 `model_interval`**（默认 20，**任意正整数均可**），**不是环境强制** —— 框架**每一步**都会调用 `agent.act()`；自写 `agent.py` 时该间隔可按需调整。
  - 写 `action[0] = 1` → 不是走 1 步，而是**连续前进 20 步**。
- **两类动作只生效一次，绝不能跟着重复**：
  1. **转头**（下标 3、4）：重复会一直转、转过头。
  2. **一次性操作**（下标 5 ∈ {2 丢弃, 4 合成, 5 装备, 6 放置, 7 销毁}）：重复会连做 20 次，把材料全用光。
- **官方示例的做法**：在「非决策步」把 `action[3] = action[4] = 12`（不转），并把属于上面那 5 种的操作号归零。
- 移动、跳跃这类**持续型**动作则不需要归零，让它们照常重复即可。

一句话记忆：**「走」是持续的，可以重复；「转头」和「动手」是一次性的，做完就归零。**

---

## 4. 运行方式（Docker）

- 镜像：`docker.io/streetartist/uestc-minecraft-controller`（容器内是 Ubuntu/MineDojo，宿主 Windows 即可）。
- 开发包通过挂载递给容器：宿主机 `...\B\wujie-world-starter` ↔ 容器内 `/workspace`（**同一份文件**）。
- 关键参数：
  - `--mount type=bind,source=<开发包目录>,target=/workspace`
  - `-e PYTHONPATH=/workspace`
  - `--package /workspace/agent.zip`、`--scenes /workspace/practice-scenes.json`、`--output /workspace/practice-output`
  - 本地离线练习加 `--network none`；**要调用模型时必须去掉它**
- 产物落在宿主机：`practice-output/world-xxxx/` 下有 `review.html`（报告）、`replay.mp4`（回放）、`steps.jsonl`（每步数据）、`result.json`。

---

## 5. 密钥与三个名字（红线）

| 名字 | 谁用 | 说明 |
|---|---|---|
| `DS_API_KEY` | 你自己的本机实验脚本 | 存在于本地 `.env`，**只给自己写的脚本读** |
| `UESTC_MODEL_API_KEY` / `UESTC_MODEL_API_URL` / `UESTC_MODEL_NAME` | 练习框架调模型时 | 练习时可用命令行环境变量传入 |
| `EVALUATION_API_TOKEN` / `EVALUATION_API_URL` | 框架发给 **agent** 的临时通行证 | agent 通过它间接用模型，**拿不到真密钥** |

红线：**`agent.zip` 里绝不允许出现密钥**（包括 `config.json` 的 `api_key` 字段）；`.env` 必须在 `.gitignore` 中。

---

## 6. agent.py 与 model_agent.py 的关系

- **框架只认 `agent.py`**：zip 根目录必须是 `agent.py`（+ `config.json`），框架运行时**只执行它**。
- `model_agent.py` 只是官方给的**参考样例**，框架**从不调用它**。
- 想用模型 → 把 `model_agent.py` 里的逻辑（`ModelClient`、每 20 步问一次、动作校验）**搬进 `agent.py`**，或让 `agent.py` 去 `import` 随 zip 一起打包的辅助模块。
- `agent.py` 必须提供 `Agent` 类，并实现 `configure(config)`、`reset(goal)`、`act(observation)`；`act` 每次返回一个 8 整数动作。

---

## 7. 待实测 / 未证实

- 下标 3（pitch）与 4（yaw）：**小于 12 与大于 12 分别往哪个方向转，官方未写明**，只能实测。
- 教学场景中 `image_jpeg_base64` 为空串的原因，未核实。
