# 无界探索 · 赛题 B

> 本文件是**提交用**的技术路线说明。
> 过程记录见 `DailyProgress.md`，学习笔记见 `LearningLog.md`。

## 进度速览

- 10.16 环境就绪：WSL2 + Ubuntu(jiuxiangz) + `~/wujie` + `.venv`（Python 3.14.4）+ requests -> JSON + git 本地仓库
- 10.17 代码仓库推送至 GitHub 成功 + DeepSeek 返回可解析的动作 JSON
- 10.18 装上 Miniconda（Python 环境管理工具）
- 10.18 打通 MineDojo：修复 2 处环境阻塞后跑通一次观测（`rgb` 3×160×256、前进 5 步坐标单调递增），七步第②步完成
- 10.19 Docker 路线打通：拉取官方镜像、打包 agent.zip、跑通最小验证（woodcraft，exit 0，约 4 分钟）；工作区迁至 E 盘正本并推送到 GitHub
- 10.20 **第③步最小闭环跑通**：两局各 200 步 / 各 10 次模型调用，动作校验 0 非法；**已验证模型可接收图像输入**；定位到「随机性不可控」（框架未暴露 temperature / seed）

## 一、方案与关键设计（待填写）

评分占比约 30%。写清：任务规划怎么做、代码/技能怎么执行、记忆与反馈怎么处理。

### 探索方向 · 已记录的想法（2026-10-18）

- 环境返回的观测字段目前固定为 9 个（`rgb` / `inventory` / `equipment` / `life_stats` / `location_stats` / `nearby_tools` / `damage_source` / `masks` / `delta_inv`）。
- **想法**：若能按任务需要**自行扩充观测字段**（例如把「最近 N 步的状态变化」或「目标物的相对方位」直接做成环境输出），或许能减少 Agent 每一步的推理负担。
- 状态：**待验证**。属改环境配置的进阶内容，可行性待官方文档与后续实验确认，当前不影响主线进度。

### 已确认机制 · 决策节奏与版本（2026-10-19）

- **游戏版本**：底层 **Minecraft 1.11.2**（证据：本机 MineDojo 的 `Malmo/Minecraft/build.gradle` 第 71 行 `version = "1.11.2-13.20.1.2588"` → MC 1.11.2 + Forge 13.20.1.2588；与 `log` / `log2` 老命名相符，官方镜像同源）。
- **决策节奏**：框架**每一步**都会调用 `agent.act(observation)`（`evaluation_adapters/minecraft_contestant.py`）；「每 20 步重新决策一次」是官方示例 `model_agent.py` **自己的节奏**（配置项 `model_interval`，默认 20、**任意正整数均可**），**不是环境强制** —— 自写 `agent.py` 时该间隔可按需调整。

### 待实测参数 · 下次实验清单（2026-10-19）

- **① 转向标定（最高优先）**：动作下标 3（pitch 俯仰）/ 4（yaw 转头）取 0~24、`12` = 不转，但**「1 格 = 多少度」和「小于 12 / 大于 12 分别往哪边转（顺时针 / 逆时针）」官方均未写明**，必须实测。
  - 实验：分别设 `pitch=11` 与 `pitch=13` 各跑一步，读 `orientation.pitch` 的变化**方向和幅度**；yaw 同理。
- **② 准心对流体**：水 / 岩浆能否被 `crosshair_hit` 正常识别（返回 `water` / `lava`），还是会被「穿透」（返回 `none_in_range`）——**未验证**。
  - 依据：`evaluation_adapters/minecraft_state.py` 的 `crosshair_hit` 只把 `""/"air"/"none"` 判为 miss，**未排除水 / 岩浆**；是否命中取决于底层射线是否返回流体方块。
  - 重要性：若射线会穿过水面，则水面会报 `none_in_range`，会被误当成「悬崖 / 空」而踩进水里。
- **③ 准心能否区分树种**：`crosshair_hit.block_name` 只给 `log` / `log2`（1.13 之前的命名），**不含 `variant`**，故从准心**分不出**橡木 / 白桦 / 丛林等具体树种，「矮树 / 高树」无法从名字直接判断。
- **④ 游戏版本 / 群系**：底层 **Minecraft 1.11.2**（**已确认**：本机 MineDojo 的 `Malmo/Minecraft/build.gradle` 第 71 行 `version = "1.11.2-13.20.1.2588"` → MC **1.11.2** + Forge 13.20.1.2588；与 `log` / `log2` 命名相符，官方镜像同源）。群系依赖世界种子：练习用 seed 42 / 43 / 44，**正式测评为隐藏随机种子**。
- **⑤ 自动跳跃（auto-jump）**：环境是否开启自动跳跃**未确认**（在开发包全目录搜 `autoJump / auto_jump / auto-jump`，**0 结果**；`jump` 仅出现在动作说明里）。实测：站在**只高 1 格**的台阶前、连续几步**只发"前进"**（`action[2]=0` 不按跳），看 `position[1]`（y）是否升高 —— **升高 = 有自动跳跃；不变 / 卡住 = 没有，须显式 `action[2]=1`**。注意：即便有，也只管 1 格台阶，2 格以上落差与沟壑仍须自行处理。

## 二、实现与复现（待填写）

评分占比约 30%。写清：环境与依赖、运行步骤、别人照着能否跑出同样结果。

### 环境与依赖

- **正式测评路线（当前使用）**：官方**智能体开发包 + Docker 比赛镜像**
  - 宿主：Windows + Docker Desktop（WSL2 后端）
  - 镜像：`docker.io/streetartist/uestc-minecraft-controller`（**拉取期间勿重启 Docker Desktop**，否则已下载层缓存会被清空）
  - 工作区正本：`E:\Competition\AI edgeless cup\B\`（`docs\` / `archive\` / `wujie-world-starter\`）
  - 运行要点：
    - 挂载：`--mount type=bind,source=<开发包目录>,target=/workspace`（容器与宿主机是**同一份**文件）
    - `-e PYTHONPATH=/workspace`；`--entrypoint xvfb-run`
    - `--package /workspace/agent.zip`、`--scenes /workspace/practice-scenes.json`、`--output /workspace/practice-output`
    - 离线练习加 `--network none`；**要调模型时必须去掉**
  - 产物：`practice-output/world-xxxx/`（`review.html` / `replay.mp4` / `steps.jsonl` / `result.json`）
  - 提交包：`agent.zip`（根目录放 `agent.py` + `config.json`；≤20MiB / ≤256 文件 / 解压 ≤64MB）
- **`agent.py` 结构**：`configure` 读配置 → `reset` 初始化 → `act(observation)` 被框架**每一步**调用；每 `model_interval` 步问一次模型，中间步沿用上次动作并把一次生效项（转向、craft / equip / place / drop / destroy）归零
- **动作合法性**：8 个整数，`limits=[3,3,4,25,25,8,244,36]`；当前采用**不合法直接抛错**（与官方示例一致），暂不加兜底
- **成本实测**：第③步单局 10 次调用 ≈ 4.9k token；带图比不带图每次多约 200 token
- **本机 API 实验环境**：Windows venv（Python 3.11.9）+ `requests`、`python-dotenv`
  - 复现：`python -m venv .venv` → `.\.venv\Scripts\Activate.ps1` → `python -m pip install requests python-dotenv`
- **密钥**：`.env` 存 `DS_API_KEY`，已写入 `.gitignore`（不进仓库）
- **代码仓库**：GitHub `JiuXiangZ/wujieB`
- **历史尝试（已弃用）**：早期按官方入门资料在 WSL2 手工搭建 MineDojo 原生环境 —— WSL2 + Ubuntu、Miniconda 管理 Python、修复 `build.gradle` 的 MixinGradle 依赖源失效、装 `xvfb` / `x11-xserver-utils`（真因是缺 `xrandr` 命令导致 LWJGL 枚举显示模式崩溃），并用 `minedojo_observe.py` 跑通一次观测（`rgb` 3×160×256）。后按**官方指定路线改用 Docker 镜像**，该原生环境不再使用；完整排障细节见 `DailyProgress.md` / `LearningLog.md`。

## 三、结果与局限分析（待填写）

评分占比约 30%。写清：测试结果、改动前后对比数据、失败原因与目前仍存在的问题。

### 已读官方正式赛题原文（WJ-OW-001）的关键口径

- 目标：空背包 → 木制 → 石器 → 铁器，**首次合法获得 `iron_pickaxe` 即结束**
- 正式测评：**多个隐藏随机种子**，每局独立运行、独立计分，多世界得分取算术平均
- **效率 40 分按「环境步数」**（每次底层 `env.step` 计一步）；**LLM 推理 / 模型调用 / Token 不计步、也不直接计分**
- 单局上限：3600 秒、5M Token、4CPU / 2GiB（独立环境 4GiB）、无 GPU
- 提交材料：代码 ZIP + 网页作品说明 + **技术报告 PDF**（**网页说明不能替代 PDF**）；平台侧"运行 3 次"
- **不要求官网自测 / 绑定试运行记录**

### 已观察到的局限（2026-10-20）

- **模型输出有随机性、且无法固定**：框架请求体不含 temperature / seed，同一输入多次询问结果可能不同 → **单局结果不构成规律**，策略对比必须看多局分布
- **官方示例提示词会被照抄**：提示词里明确给出 `noop_action` 后，模型倾向直接返回该安全动作（第 1 局 9/10 次照抄）→ 后续实验需在提示词里给出**任务目的**，而不只是动作格式

## 四、引用与团队分工（待填写）

评分占比约 10%。写清：参考资料来源、团队成员各自负责的部分。
