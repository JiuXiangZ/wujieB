# 实验与进度记录

> 用途：**答辩与 README 的素材库**

## 2026-10-16（环境搭建）

- 装好 WSL2 + Ubuntu（WSL 3.0.3，用手动下载 MSI 安装，绕开 wsl --install 下载超时）
- 建工作区 ~/wujie，创建 Linux venv（Python 3.14.4），装 requests
- probe.py 跑通 requests → JSON：请求 GitHub API
  - 状态码 200，解析出 microsoft/WSL，stars 34108
- Git 仓库初始化：git init → 分支改 main
  - 配置 user.name / user.email
  - 建 .gitignore（.venv/、__pycache__/、*.pyc）
  - 首次提交 7d7223f「首次提交：requests→JSON 探针跑通」（2 个文件）
- 推送到 GitHub：仓库 JiuXiangZ/wujie，git push -u origin main 成功，main 已跟踪 origin/main
  - 注：推送实际在 10.17 凌晨完成
- 踩坑记录
  - wsl --install 下载超时 → 改用手动下载 WSL MSI 安装包
  - 官方学习指导：MineDojo 不支持 Windows，推荐 WSL2 + Ubuntu

## 2026-10-17

- 环境：WSL2 + Ubuntu，venv 激活成功（cd ~/wujie && source .venv/bin/activate）
- **第①步 · 调通 LLM API**：用 DeepSeek（deepseek-chat）拿到结构化动作 JSON
  - 模型原文：{"name":"move","args":{"direction":"forward","distance":1}}
  - 验收：连跑 3 次，json.loads() 均成功
  - 脚本：call_llm.py
- **对比实验**（样本各 5 次，仅观察不下结论）

  | 组别 | 解析成功 | 说明 |
  | --- | --- | --- |
  | 带 response_format | 5/5 | 脚本：compare_json.py |
  | 不带 response_format | 5/5 | 同样 5/5，未见差别 |

  - 观察：提示词本身的约束已足够，response_format 在这 5 次里没有带来额外收益（样本仅 5 次，不足以定论）
- 踩坑记录
  - 新开终端忘记激活 venv → pip 报 externally-managed-environment
  - 解决：先 source .venv/bin/activate，且统一用 python -m pip install <包名>
  - VS Code 命令面板搜不到 Python 命令 → 扩展未装在 WSL 侧（不影响终端运行，暂跳过）

## 2026-10-18（环境管理工具 + 环境机制实测）

- [AI] 下载 Miniconda（清华镜像 `miniconda.sh`，207MB）
- [AI] 首次安装踩坑：命令里的 `$HOME` 被 Windows 侧 PowerShell 抢先展开，装到畸形路径 `/home/jiuxiangz/C:UsersJiuXiangZ`
  - 症状：conda 报 `libmamba.so.4` 找不到、`.bashrc` 被写入错误路径、安装脚本退出码 2
  - 解决：删畸形目录 → 备份并删除 `.bashrc` 中错误的 conda init 块（备份 `~/.bashrc.bak.conda`）→ 改为写成 `.sh` 脚本、路径硬编码 `/home/jiuxiangz/miniconda3` 重装
- [AI] 重装结果：`PREFIX=/home/jiuxiangz/miniconda3`，无 libmamba 报错，`.bashrc` 中畸形路径 0 行
- [AI] 回归检查：老 venv 未受影响，`requests` 可导入
- [AI] 用 `wsl bash -lc 'conda --version'` 验证 → 报 `command not found`；改用脚本（内部 `bash -ic`）复验 → `conda 26.9.3`、`auto_activate_base -> False`
- [我] 新终端敲 `conda --version` → `conda 26.9.3`；`echo "CONDA_PREFIX=[$CONDA_PREFIX]"` → `CONDA_PREFIX=[]`（空，未自动激活 base）
- [我] 激活 / 退出 venv，观察提示符 `(.venv)` 与 `which python` 的对应：激活时指向 `~/wujie/.venv/bin/python`，`deactivate` 后 `which python` 无输出（系统只有 `python3`）
- [我] 实测 `-c` / `-lc` / `-ic` / `-lic` 四种组合下的 `type conda`：前两条报"文件路径"、后两条报"函数" → 说明只有 `-i` 会让 `.bashrc` 被读到底
- [我] 用 `env -i` 清空环境做对照，四条结果与预期一致（只有 `-i` 才有 conda 函数）
- [AI] 更新 `固定启动提示词.md`：第 7 节新增"记录必须区分谁在操作"一条，并同步到 `~/wujie`

## 2026-10-18（MineDojo 安装 + Minecraft 启动排障：把三层报错剥到根因）

- [AI] 创建 conda 环境 `minedojo`（Python 3.9）并安装 MineDojo 本体
- **第 1 层坑 · 依赖源已失效**
  - 症状：`Could not find com.github.SpongePowered:MixinGradle:dcfaf61`
  - 实测：该 commit 在 jitpack 的构建状态为 `Error`、POM 返回 404；旧脚本还依赖已于 2021 年关停的 `jcenter()`
  - 解决：[AI] 按官方未合并的 PR #137，给 `minedojo/sim/Malmo/Minecraft/build.gradle` 加 `repo.spongepowered.org` 仓库、坐标换成正式版 `org.spongepowered:mixingradle:0.6-SNAPSHOT`
  - 结果：构建通过（14m55s，27 个任务全绿）
- **第 2 层坑 · 游戏启动崩溃（报错与真因隔了三层）**
  - 症状：`OpenGL: ~~ERROR~~ RuntimeException: No OpenGL context found in the current thread.`；崩溃报告里 `Caused by: java.lang.ArrayIndexOutOfBoundsException: 0` @ `LinuxDisplay.getAvailableDisplayModes`
  - 判断一（只治了症状）：以为是 WSLg 给不了 GL → [我] 装 `xvfb` / `x11-utils` / `mesa-utils`；[AI] 预检 `glxinfo` 在 Xvfb 下正常（llvmpipe，OpenGL 4.5），但**报错一字未变**
  - 判断二（同样只治症状）：以为 Gradle daemon 缓存了旧环境 → [AI] 实测 daemon（PID 308121，19:02 启动）环境为 `DISPLAY=:0`；kill daemon 重跑后新 daemon 确为 `DISPLAY=:99` + `GALLIUM_DRIVER=llvmpipe`，但**报错仍完全相同**
  - 转折点：[AI] 写了 **40 秒最小 Java 探针**，直接调 LWJGL `Display.getAvailableDisplayModes()`，在三种 X 服务器（WSLg `:0`、手动 Xvfb `:99`、`xvfb-run` `:100`）下**全部返回空数组** → 证明与 X 服务器无关，并把 4 分钟一次的试错循环压成 40 秒
  - 根因（[Mojira MC-111217](https://bugs.mojang.com/browse/MC-111217)）：**LWJGL 2.9.4 是通过调用外部命令 `xrandr` 来枚举显示模式的**，不是调库函数；系统里没有 `xrandr` 时 `XRandR.process()` 失败 → 空数组 → 崩。与 DISPLAY、GLX、显卡均无关
  - 解决：[我] 安装 `x11-xserver-utils`（提供 `/usr/bin/xrandr`）
  - 复测（探针）：WSLg `:0` → **35 个模式**；Xvfb `:99` → 1 个（1024x768）→ 修复确认
- 环境新增依赖（均由 [我] 用 sudo apt 安装）：
  - **运行必需**：`xvfb`（虚拟显示器）、`x11-xserver-utils`（提供 `xrandr` 命令，本次真正的解药）
  - **排障工具（非运行必需）**：`x11-utils`（提供 `xdpyinfo`）、`mesa-utils`（提供 `glxinfo`）
- **结果 · 七步第②步完成（接上环境打印一次观测）**
  - 运行命令：`xvfb-run -a -s "-screen 0 1024x768x24" python minedojo_observe.py`
  - [AI] 20:28:08 启动 → 20:30:10 结束，耗时 2m02s（依赖与资源均已缓存），`observe exit=0`
  - 观测顶层 9 个字段：`rgb` shape=(3,160,256) uint8｜`inventory`｜`equipment`｜`life_stats`｜`location_stats`｜`nearby_tools`｜`damage_source`｜`masks`｜`delta_inv`
  - reset 首帧：`pos=[46.5, 71.0, 88.5]`，life=20 / food=20，光照等级 15，背包 36 格全空（全 `air`）
  - 连续 5 次「前进」动作：z 坐标 88.598 → 89.332 单调递增，reward 恒 0，done 恒 False
  - 产物：`frame_reset.png`(37719 B)、`frame_step5.png`(37918 B)
- 对比：第 1 次完整构建 14m55s → 修复后单次运行 2m02s（Gradle 依赖与 Minecraft 资源已缓存）

## 2026-10-18（收尾：Git 流程修正 + 记下一个想法）

- [我] Git 修正三步：
  - 提交 `2b6a7de` 后**忘记 push**（核对：本地领先远程 1 个提交）→ 补 push
  - `git add .` 误把 `logs/` 下 7 个运行日志提交进仓库 → `git rm -r --cached logs/` + `.gitignore` 增加 `logs/`（提交 `9542b7f`）
  - 核对结果：本地 = 远程 = `9542b7f`，工作区干净，`.env` 未被跟踪
- [AI] `LearningLog.md` 新增「Git 提交流程」与「MineDojo 打通（环境层知识）」两节
- **记下一个想法（未验证）**：环境观测字段目前固定 9 个。若后续某一步反复缺关键信息，可考虑「按任务需要扩充观测字段」（如把最近 N 步的状态变化、目标物的相对方位直接做成环境输出），以减少每步推理负担。属改环境配置的进阶内容，可行性待确认，当前不影响主线。
  - [AI] 已同步记入 README「探索方向 · 已记录的想法（2026-10-18）」

## 2026-10-19（官方 Docker 路线打通 + 工作区迁移）

- [我] 安装并启动 Docker Desktop（WSL2 后端）
- [AI] 拉取官方镜像 `docker.io/streetartist/uestc-minecraft-controller`（约 4.2GB）
  - 多次失败：免费公共镜像源分时段限流，卡在 `Pulling fs layer`、无层数据传输
  - 中途重启过一次 Docker Desktop → 已下载的层缓存被清空、进度归零
  - [AI] 定位问题（免费镜像源分时段限流）；[我] 改用代理 `127.0.0.1:7897` 直连 `docker.io`，拉取成功
  - [我] 全程反复要求 [AI] 每步报告拉取进度
- [AI] 打包 `agent.zip`（根目录 `agent.py` + `config.json`）
- [AI] 跑通最小验证：`docker run ... --only woodcraft` → **exit 0，耗时约 4 分钟**，产物落 `practice-output/world-*/`
  - [我] 核查验证结果
- [我] 重新规划环境：把工作区正本从 WSL `~/wujie` 迁到 `E:\Competition\AI edgeless cup\B\`（`docs\` / `archive\` / `wujie-world-starter\`），Docker 挂载路径不变
- [我] 新建 GitHub 私有仓库 `JiuXiangZ/wujieB`，并 [我] 亲手 `push`（首次提交 `d819838`）；`.gitignore` 覆盖 `.env` / `.venv` / `practice-output` / `agent.zip`
- [AI] 依 [我] 要求建 Windows venv（Python 3.11.9）并装 `requests`、`python-dotenv`（仅供本机调 API 实验）
- [AI] 认全官方观测 12 字段 + 动作 8 数字（下标 / 范围见开发包代码）

### 结论与数字（供答辩引用）

- [AI] 实测 **一步前进 ≈ 0.1515 格**（读 `steps.jsonl`：第 1→2 步 z 差 0.1515，x / y 不变）→ 走 1 格约 6~7 步；一次决策（重复 20 步）约走 3 格
- [AI] 动作**每 20 步重复一次**；转头（下标 3、4）与一次性操作（下标 5 ∈ {2,4,5,6,7}）**只生效一次**，非决策步需归零
  - 澄清：这个 20 是官方示例 `model_agent.py` **自身**的节奏 —— 配置项 `model_interval`（默认 20，**任意正整数均可**，`configure()` 里校验）；**框架每一步都会调用 `act()`**（`evaluation_adapters/minecraft_contestant.py:86`），**并非环境强制**。自写 `agent.py` 时该间隔可按需调整
- [AI] 准心：10 米内、只命中**最近的第一个**方块、穿不过墙；命中空气 → `block_name = "none_in_range"`
- [AI] 游戏版本（**已确认**）：底层 **Minecraft 1.11.2**（证据：本机 MineDojo 的 `Malmo/Minecraft/build.gradle` 第 71 行 `version = "1.11.2-13.20.1.2588"` → MC 1.11.2 + Forge 13.20.1.2588）；与 `log` / `log2` 老命名相符，官方镜像同源
- [AI] 重读官方原文（WJ-OW-001）修正 3 条：① 正式测评为**多个隐藏随机种子** ② **效率 40 分按「环境步数」**，LLM / Token 不计步、不直接计分 ③ 提交 = 代码 ZIP + 网页说明 + 技术报告 PDF（网页说明不能替代 PDF）

### 踩坑记录

- 大镜像（4~5GB）拉取：免费公共镜像源**分时段限流**；**拉取期间重启 Docker Desktop 会清空层缓存**（教训）
- 口径修正：此前"世界用固定种子"有误 → 以官方原文为准（正式测评为**多个隐藏随机种子**）

## 2026-10-20（第③步最小闭环：两局实跑 + 识图验证 + 零成本核算）

- [我] 为控成本把第③步场景缩到 **200 步**（`scenes-step3.json`，`max_steps=200`）→ 每局 10 次模型调用
- [我] 亲手在终端执行 Docker 命令（[AI] 只提供**分块可复制**的命令，不代跑）
- **第 1 局 · `world-t_60uff1`**（未加动作校验）
  - calls=10、tokens=4880、fault=null、200 步、invalid=0、deaths=0、21.5s
  - 行为：10 次决策中 9 次返回 `[0,0,0,12,12,0,0,0]`，1 次返回 `attack`（下标 5=3）→ 连续 20 步攻击
  - 位移 **0 格**；目标 0/5
- [我] 追问「原来的 agent.py 是一直向前，叠加大模型后为什么变成攻击？」；[AI] 给对照：官方 `model_agent.py` 是每 20 步才问一次模型，中间步沿用上一次动作
- [AI] 读 `result.json` / `steps.jsonl` 定位成因：模型照抄提示词里给出的 `noop_action`；`attack` 属**持续生效**类（框架归零集合仅 {2,4,5,6,7}），故 20 步连打、空手挥空、无收益
- [AI] 修 `agent.py` 的结构缺陷（**改动前先展示代码、经 [我] 确认**）：补 `checked()` 动作校验（照官方 L43-47，不合法直接抛错）、非决策步把一次性操作归零、修正模型调用计数
- **第 2 局 · `world-7f3e5cem`**（校验版；[AI] 实测实跑源码哈希与磁盘一致）
  - calls=10、tokens=4921、18.3s；出现 **5 种动作**（攻击 20 步 / 前进 60 / noop 60 / 后退 40 / 前进+右移 20）
  - 位置首 `[-258.5, 72.0, -145.5]` → 末 `[-261.43, 69.0, -131.77]`（位移 ≈14.4 格，y −3 = 掉下沙丘）
  - 背包仍空、health 恒 20、目标 0/5
- **识图能力验证**（[AI] 写探针脚本，[我] 亲手执行）
  - 3 次调用共 670 token；带图 `prompt_tokens=215` vs 无图 `15` → **差 200 即图片开销**
  - 带图回答「蓝色、沙黄色、红色」与画面吻合 → DeepSeek 能收图；官方 `model_agent.py` 本就发图
  - 响应体自报 `model: deepseek-flash`（与配置的 `deepseek-chat` 名不符，待核）
- [AI] 零成本核查（只读 `steps.jsonl`，不调模型）
  - `crosshair_hit` 197/200 为 `none_in_range`；仅第 198–200 步命中 `leaves`（2.77–3.08 m，`is_tool_not_required: true`）
  - `inventory` 全程空、`health` 恒 20、共 **104 个不同位置**
- [AI] 调用累计 ≈ **10,471 token**（4880+4921+430+222+18），远低于单局 5M 上限
- [AI] 排查框架采样参数：`model_api.py` 请求体仅 `model / messages / max_tokens / stream`，**无 temperature / seed** → 正式 agent **无法固定随机种子**
- [AI] 主动更正自己 3 处错误结论（详见 `LearningLog.md` 2026-10-20）
- [AI] 应 [我] 要求整理三份文档

## 2026-10-20（物理规则标定：3 次真机探针，0 次模型调用）

> 说明：本节的 3 次 Docker 均由 **[AI] 在工具里代跑**（非 [我] 亲手在终端执行）。

- [AI] 新增标定探针目录 `B\probes\`：探针 agent 的动作**全部写死**、`--network none` 离线运行，**全程 0 次模型调用**（`api_tokens` 恒为 0），专测环境物理规则；不额外记日志，直接复用框架产出的 `steps.jsonl`
- [AI] **探针 1 · 转向标定**（`world-5dyz_m7z`，130 步，invalid 0）
  - 下标 3 / 4 **每格精确 15.00°**，且是**累加式**（连发 5 格 = 75°，不是设绝对值）
  - **6 格 = 90°、12 格 = 180°**；下标 4 变大 = 往右手边（顺时针）转，下标 3 变大 = 低头
  - 朝向对照（连走一步看 x / z 实际位移，与公式 `(-sinθ, 0, cosθ)` 吻合）：yaw 0 = **+Z**、90 = **−X**、±180 = **−Z**、−90 = **+X**
  - 副产品：连按前进 80 步 → 稳态 **0.216 格/步**；**起步要 8 步才到稳态**（0.098 → 0.152 → 0.181 → 0.197 → 0.205 → 0.210 → 0.213 → 0.216）
- [AI] **探针 2 · 撞墙行为**（`world-0ml6uy7m`，100 步）
  - 撞墙后**完全瘫住**：不自动绕行、不自动跳
  - 意外确认 `action[2] = 1` 确实是跳：起跳最高 **+1.25 格**
  - 该次转向角度写错（−180° 转到了 −Z 而非 +X）→ 促成第 3 次精确折返
- [AI] **探针 3 · 自动跳跃判定**（`world-k3mvnoyc`，105 步，决定性）
  - 只发「前进」迎面撞 1 格台阶：第 65 步起水平位移**永久归零**（`dHz` 恒为 `0.000`）、y 恒为 **71.00** → **没有自动跳跃**（卡死在离墙 0.3 m 处）
  - 改发「前进 + 跳」：第 83 步起跳，y 71.00 → 最高 **72.25**，第 91 步落在 **y = 72.00**（登顶成功）后继续前进
  - 跳的滞空约 **10 步（0.5 s）**；**空中水平推进力很弱**（每步 0.02~0.05 格，地面是 0.216）→ 跳越远必须提前起跳
- [AI] 由 0.216 格/步 ÷ 4.317 m/s 推得：**1 环境步 = 1 tick = 0.05 秒**；连续前进 200 步理论上限 ≈ **43 格**（对照第③步第 2 局实测仅 14.4 格）
- [AI] 上述结论已回写 `game-reference.md`（§1 补充、§2 表格、§7 待实测、新增 §8）
- 踩坑记录
  - 转向探针一开始只从「坐标在变」就下结论，**没先核对 yaw 对应的世界方向** → 第 2 次把 −180° 转成了 −Z，白跑一局约 4 分钟
  - 教训：转向类探针必须**先走一步看 x / z 实际变化**来定朝向，不能只看 yaw 数值

### 本次使用 / 新增的脚本（各自作用）

| 脚本 | 类别 | 作用 |
|---|---|---|
| `lab_call_api.py` | 本机探索 | 用 **1 次模型调用**验证 API 能通、返回格式是否可解析 |
| `lab_action_json.py` | 本机探索 | 预检模型能否稳定吐出**合法的 8 整数动作**，避免带着坏格式去跑 4 分钟 Docker |
| `lab_image_probe.py` / `lab_image_control.py` | 本机探索 | 识图能力**正反对照**（带图 / 不带图各问一次，比对回答是否与画面吻合） |
| `probe_image_support.py` | 本机探索 | 用 **token 差值**判定图片是否真的作为图像进入（带图 215 vs 无图 15 → 差 200 = 图片开销） |
| `selfcheck_act.py` | 零成本自检 | 用**假客户端替真模型**，验证 `agent.py` 三条框架契约：仅决策步调用模型 / 非决策步一次性操作归零 / 非法动作抛异常。改完 agent.py 几秒出结果，不用等 4 分钟 |
| `probes\agent-turnprobe`、`probes\agent-stepprobe`、`probes\agent-stepprobe2` | 真机标定探针 | 动作全部写死、**0 次模型调用**，专测环境物理常数（转向 / 移动 / 跳跃 / 撞墙）；产物白嫖框架 `steps.jsonl` |

## 2026-10-21（行走模块：后退标定 + 联调两轮 + 设计文档）

### 探针 4 · 后退与一步转向（[AI] 代跑）
- [AI] `world-pl2koq_3`：100 步、`invalid 0`、**0 次模型调用**、约 4 分钟
- [AI] 结论：`index0` **0 = 不动 / 1 = 前进 / 2 = 后退**；后退 ramp `0.133 → 0.171 → 0.191 → 0.202 → 0.208`，与前进同量级
- [AI] 转向一步到位：`yaw` 位 0 → 一步 −180°；`pitch` 位 18 → 一步 +90°（**低头**）；`pitch` 位 6 → 一步 −90°（抬头）
- [AI] 低头方向证据：`pitch=90` 时准心读数 **1.620** 米 = 眼高
- [AI] 惯性：松开前进后滑行约 **7 步、0.25 米**；反转首步只走 0.064
- [AI] 准心距离 = `0.3 + 实际间距`（间距 0.204 → 读数 0.504）
- [我] 审阅 `review.html`、`replay.mp4`、`agent.log`

### 探针 5 v1 · 行走状态机首次联调（[AI] 代跑）
- [AI] `world-x_rtuvml`：300 步、`invalid 0`、0 次调用
- [AI] 开局转 180° 避水，1 步到位；第 2–3 步撞墙（0.300）→ 后退 3 步 + 转 90°，脱离
- [AI] **bug**：第 13–15 步遇 1 格台阶，读数 `1.2999999`，被 `<= 1.3` 判成 B 类而绕行
- [AI] 第 19–218 步走 30 格，y 72 → 57；第 219–300 步掉进水里原地打转 80 步
- [我] 决定：阈值改 **0.8** 且不写死；取消后退

### 探针 5 v2 · 改参后联调（[AI] 代跑）
- [AI] 改动：`ATTACHED_D` 1.3 → **0.8**、`<=` → **严格 `<`**、取消 `BACK_STEPS`
- [AI] `world-g_kdpmiz`：300 步、`invalid 0`、0 次调用
- [AI] **A 类首次验证通过**：第 12 / 27 / 42 / 57 步四次试跳，每次 y **+1.02**，y 72 → 76
- [AI] 取消后退后**未再出现误判受阻**（v1 后退会制造 `0.016 / 0.009 / 0.005` 的假不动）
- [AI] 第 72 步贴墙（0.300）→ 转 90° → 第 **79–89** 步 **4 格自由落体**（Δy `−0.08 → −0.66`，10 步）
- [AI] 血量 20 → **19**（第 91 步，落地后 2 步）→ **20**（第 100 步）
- [AI] 第 277 步遇水（`water 0.300`），涉水读数 0.512~0.933
- [我] 决定：水的问题单独处理，暂不改模块

### 文档与代码（[AI]）
- [AI] `game-reference.md` §9 新增「半砖 / 楼梯方块忽略」约定；§10 新增「准心距离判别（参数，不写死）」
- [AI] 新建 `行走模块设计.md`：文件分工、实验清单、参数表、逻辑链、探针结果、FallGuard 设计、Climb 技能设计
- [AI] `probes/agent-walkprobe/agent.py` 加「本文件结构」索引与区块注释（逻辑未改，`ast.parse` 通过）
- [我] 决定：甲（连续台阶）、丁（限高）、半砖三项**不测** —— 世界生成不可控
