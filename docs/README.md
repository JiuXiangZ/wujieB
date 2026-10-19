# 无界探索 · 赛题 B

> 本文件是**提交用**的技术路线说明。
> 过程记录见 `DailyProgress.md`，学习笔记见 `LearningLog.md`。

## 进度速览

- 10.16 环境就绪：WSL2 + Ubuntu(jiuxiangz) + `~/wujie` + `.venv`（Python 3.14.4）+ requests -> JSON + git 本地仓库
- 10.17 代码仓库推送至 GitHub 成功 + DeepSeek 返回可解析的动作 JSON
- 10.18 装上 Miniconda（Python 环境管理工具）
- 10.18 打通 MineDojo：修复 2 处环境阻塞后跑通一次观测（`rgb` 3×160×256、前进 5 步坐标单调递增），七步第②步完成
- 10.19 Docker 路线打通：拉取官方镜像、打包 agent.zip、跑通最小验证（woodcraft，exit 0，约 4 分钟）；工作区迁至 E 盘正本并推送到 GitHub

## 一、方案与关键设计（待填写）

评分占比约 30%。写清：任务规划怎么做、代码/技能怎么执行、记忆与反馈怎么处理。

### 探索方向 · 已记录的想法（2026-10-18）

- 环境返回的观测字段目前固定为 9 个（`rgb` / `inventory` / `equipment` / `life_stats` / `location_stats` / `nearby_tools` / `damage_source` / `masks` / `delta_inv`）。
- **想法**：若能按任务需要**自行扩充观测字段**（例如把「最近 N 步的状态变化」或「目标物的相对方位」直接做成环境输出），或许能减少 Agent 每一步的推理负担。
- 状态：**待验证**。属改环境配置的进阶内容，可行性待官方文档与后续实验确认，当前不影响主线进度。

### 待实测参数 · 下次实验清单（2026-10-19）

- **① 转向标定（最高优先）**：动作下标 3（pitch 俯仰）/ 4（yaw 转头）取 0~24、`12` = 不转，但**「1 格 = 多少度」和「小于 12 / 大于 12 分别往哪边转（顺时针 / 逆时针）」官方均未写明**，必须实测。
  - 实验：分别设 `pitch=11` 与 `pitch=13` 各跑一步，读 `orientation.pitch` 的变化**方向和幅度**；yaw 同理。
- **② 准心对流体**：水 / 岩浆能否被 `crosshair_hit` 正常识别（返回 `water` / `lava`），还是会被「穿透」（返回 `none_in_range`）——**未验证**。
  - 依据：`evaluation_adapters/minecraft_state.py` 的 `crosshair_hit` 只把 `""/"air"/"none"` 判为 miss，**未排除水 / 岩浆**；是否命中取决于底层射线是否返回流体方块。
  - 重要性：若射线会穿过水面，则水面会报 `none_in_range`，会被误当成「悬崖 / 空」而踩进水里。
- **③ 准心能否区分树种**：`crosshair_hit.block_name` 只给 `log` / `log2`（1.13 之前的命名），**不含 `variant`**，故从准心**分不出**橡木 / 白桦 / 丛林等具体树种，「矮树 / 高树」无法从名字直接判断。
- **④ 游戏版本 / 群系**：`log` / `log2` 这对命名为 1.13 之前版本（MineDojo 常用的 1.11.2 一类，**待确认**）；具体群系依赖世界种子（练习用 seed 42 / 43 / 44）。

## 二、实现与复现（待填写）

评分占比约 30%。写清：环境与依赖、运行步骤、别人照着能否跑出同样结果。

### 环境与依赖（已完成部分）

- 系统：Windows + WSL2（Ubuntu 26.04.1 LTS，用户 jiuxiangz）
- 工作区：`~/wujie`
- Python 环境：venv（Python 3.14.4），已装 `requests`、`python-dotenv`
- 环境管理：Miniconda 3（conda 26.9.3，路径 `/home/jiuxiangz/miniconda3`），为后续安装 MineDojo 准备
- 密钥：`.env` 存 `DS_API_KEY`，已写入 `.gitignore`（不进仓库）
- 代码仓库：GitHub `JiuXiangZ/wujie`
- 复现命令：`python -m venv .venv && source .venv/bin/activate && python -m pip install requests python-dotenv`
- MineDojo 环境：conda 环境 `minedojo`（Python 3.9）+ MineDojo 本体
- 系统依赖（**运行必需**）：`sudo apt install xvfb x11-xserver-utils`
  - `xvfb` —— 虚拟显示器，让无头环境能跑 Minecraft
  - `x11-xserver-utils` —— 提供 `xrandr` 命令（LWJGL 2.9.4 靠它枚举显示模式，缺了会直接崩）
- 无头运行方式：`xvfb-run -a -s "-screen 0 1024x768x24" python minedojo_observe.py`
- 已修复的上游问题：`Malmo/Minecraft/build.gradle` 的 MixinGradle 依赖源失效（jitpack 该 commit 构建为 `Error`）→ 改用 `repo.spongepowered.org` + `org.spongepowered:mixingradle:0.6-SNAPSHOT`
- 观测脚本：`minedojo_observe.py`（reset 打印首帧 + 前进 5 步，输出 `frame_reset.png` / `frame_step5.png`）
- 排障备用工具（**非运行必需**，仅用于定位问题，不影响复现）：
  - `glxinfo`（来自 `mesa-utils`）—— 检测「本环境到底有没有 OpenGL 能力、版本多少」。实测 Xvfb 下为 `llvmpipe` / OpenGL 4.5，据此**排除「显卡驱动缺失」**
  - `xdpyinfo`（来自 `x11-utils`）—— 检测「X 服务器提供哪些扩展与分辨率」。对比 WSLg 与 Xvfb 后确认两者都有 RANDR + GLX，据此**排除「X 服务器能力不足」**
  - 两者的作用是「排除法」：把显卡驱动、GL 能力、X 服务器扩展这三个方向逐个划掉，最后才锁定真因是**缺 `xrandr` 命令**

### 正式测评路线 · 官方 Docker 镜像（已完成部分）

- 官方指定路线：**智能体开发包 + Docker 比赛镜像**（不再使用手工搭建的 WSL 原生 MineDojo 环境）
- 镜像：`docker.io/streetartist/uestc-minecraft-controller`（**拉取期间勿重启 Docker Desktop**，否则已下载层缓存会被清空）
- 运行要点：
  - 开发包挂载：`--mount type=bind,source=<开发包目录>,target=/workspace`（容器与宿主机是**同一份**文件）
  - `-e PYTHONPATH=/workspace`
  - `--package /workspace/agent.zip`、`--scenes /workspace/practice-scenes.json`、`--output /workspace/practice-output`
  - `--entrypoint xvfb-run`（无头虚拟显示器）
  - 离线练习加 `--network none`；**要调模型时必须去掉它**
- 产物：`practice-output/world-xxxx/`（`review.html` / `replay.mp4` / `steps.jsonl` / `result.json`）
- 提交包：`agent.zip`（根目录放 `agent.py` + `config.json`；≤20MiB / ≤256 文件 / 解压 ≤64MB）
- 本机实验环境：Windows venv（Python 3.11.9）+ `requests`、`python-dotenv`

## 三、结果与局限分析（待填写）

评分占比约 30%。写清：测试结果、改动前后对比数据、失败原因与目前仍存在的问题。

### 已读官方正式赛题原文（WJ-OW-001）的关键口径

- 目标：空背包 → 木制 → 石器 → 铁器，**首次合法获得 `iron_pickaxe` 即结束**
- 正式测评：**多个隐藏随机种子**，每局独立运行、独立计分，多世界得分取算术平均
- **效率 40 分按「环境步数」**（每次底层 `env.step` 计一步）；**LLM 推理 / 模型调用 / Token 不计步、也不直接计分**
- 单局上限：3600 秒、5M Token、4CPU / 2GiB（独立环境 4GiB）、无 GPU
- 提交材料：代码 ZIP + 网页作品说明 + **技术报告 PDF**（**网页说明不能替代 PDF**）；平台侧"运行 3 次"
- **不要求官网自测 / 绑定试运行记录**

## 四、引用与团队分工（待填写）

评分占比约 10%。写清：参考资料来源、团队成员各自负责的部分。
