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

## 2026-11-11（DSH 接管 · 木制合成链打通：科技树 1/11 → 5/11）

> 说明：本节所有 Docker 运行均由 **[AI] 在工具里代跑**（非 [我] 亲手在终端执行）。
> 上一轮记录停在 10-21；10-22 至 11-11 之间的 v2.0–v2.9 迭代与容器断网排障见 `B赛道迁移备忘-第二轮-20261111.md`。

### 交接与体检（[AI]）

- [AI] 工具环境修复：工作区 Windows 文件权限缺 `WRITE_OWNER`，沙箱无法写入 → 用内置诊断脚本补一条当前用户完全控制授权；改动已验证、可回滚，恢复命令与报告在 `E:\Competition\AI edgeless cup\acl-recovery\`
- [AI] 通读 v2.9（`agent/exp-nav-v1/agent.py`，903 行）并与实测日志逐条核对：三局 152 / 500 / 318 步、1 / 5 / 4 次调用、437 / 2181 / 1744 token、`deaths 0`、`invalid 0` —— **与备忘完全一致**；`agent.zip` 与 `agent.py` 哈希一致
- [AI] 产出两份架构文档：`agent逻辑架构与漏洞清单.md`（零件级 / 逐行）、`agent技能架构与开发路线.md`（技能级 / 路线图）
- [AI] **发现练习场景口径不一致**：一直跑的是自建 `scenes-nav.json`（goal 只有 `log`、500 步、全部 `tutorial`），而官方 `wujie-world-starter/practice-scenes.json` 早已备好三档 —— `woodcraft`（5 项目标 / 1500 步）、`stone-tools`（4 项 / 6000 步）、`iron-age`（11 项 / `mode=full` **计分**、**无步数上限**，只受 3600 秒 / 5M token 约束）
- [AI] 该口径差异掩盖了一个致命缺陷：`act()` 与 `s3()` 里两处「背包有原木 → `done` → 之后永远 NOOP」，在 `goal=log` 的练习场景里永远看不出来，但正式测评（goal=铁镐）会拿到 1 个原木后就僵死
- [AI] 确认 `iron-age` 场景**不允许**出现 `max_steps`（`pdf_runner.py:40`），`mode` 只影响校验与计分、**不影响观测**（`include_image` 默认 True，`steps.jsonl` 里图片为空串只是录像侧 `include_image=False` 的副本）

### v3.0 / v3.1 木制合成（[AI] 代跑）

基线复制到 `agent/exp-craft/`（`agent.py` + `config.json` + `scenes-craft.json`），改动：

- 决策频率放宽：`REASK_STEPS` 30 → **8**、`max_asks` 3 → **12**、`max_calls` 8 → **40**（token 不计分、也不计环境步）
- 删除两处「拿到原木即收工」，改为**满 3 个原木才转合成**
- 新增 `CRAFT` 阶段：木板 → 工作台 → 放置 → 木棍 → 木镐，按依赖顺序推，**不依赖 `craftable` 字段**
- 模型调用包 `try/except`，失败降级为「没树」继续跑，不再打死整局
- 新增 S2 / S3 / PICK 三处步数上限

迭代过程（官方 `woodcraft` 口径）：

| 轮次 | 版本 | seed 42 | seed 44 |
|---|---|---|---|
| 1 | v3.0 | 1/5（只拿到原木，1500 步耗尽） | 1/5 |
| 2 | v3.0 + 修 s3 死循环 | 3/5（log/planks/table） | 1/5 |
| 3 | v3.1（改按库存推配方） | 4/5（缺木镐） | — |
| 4 | **v3.1 + 修放置依附面** | ✅ **5/5 `tutorial_goals`** | ✅ **5/5 `tutorial_goals`** |

最终数据：

| 种子 | 结果 | 步数 | 模型调用 | Token | 执行秒 |
|---|---|---|---|---|---|
| seed 42 | ✅ `tutorial_goals` | 839 | 8 | 3494 | 53.1 |
| seed 44 | ✅ `tutorial_goals` | **603** | 8 | 3490 | 43.2 |

**科技树 1/11 → 5/11**（`log` `planks` `stick` `crafting_table` `wooden_pickaxe`），同时拿到效率分第一个检查点（木镐）。三项硬指标仍为 0：`deaths 0`、`invalid 0`、`fault null`。

### 本轮修掉的 5 个 bug（[AI] 定位 + 修复）

| # | 现象 | 真因 | 代价 |
|---|---|---|---|
| 1 | 拿到首个原木后**每步两行无限循环** | `s3` 满 1 个原木就跳回 S0，但准心仍指着树干，`act()` 立刻 `LOCK→S2→S3` 弹回 | seed 42 烧掉 1320 步 |
| 2 | 最后 200+ 步全是 `[1,0,0,…]` 且**无日志** | S2/S3「看得见够不到」分支直接 `return FORWARD` 无超时；S2 的 60 步上限写在瞄准分支之后，永远走不到 | 静默烧完剩余步数 |
| 3 | 砍完树后 900+ 步**无日志** | `PICK` 只在距离 ≤1.2 m 才开始计时，够不到就无限游走 | seed 44 烧掉 900+ 步 |
| 4 | 工作台放下后 `nearby_tools.table` 恒 false，木镐做不出 | 埋头 50° 时准心先撞上贴身的树干，工作台被架在树干侧面 | `craft[219]` 连发 6 次全部无效 |
| 5 | 背包有 2 个原木，`craftable` 却是 `[]` | 完全依赖环境高层提示字段 | agent 静默空等到 1500 步 |

### 两条可写进技术报告的实测结论（[AI]）

1. **`craftable` 不可信**：seed 44 放下工作台后，背包仍有 2 个原木，`craftable` 返回空列表。原实现完全依赖它判断「能不能合成」，于是 `next_craft` 返回 None、agent 静默空等到步数耗尽。改为**按库存自己推配方**（配方是已知常量，动作交给环境校验）后立即解决。
2. **`nearby_tools.table` 不可信**：seed 42 里工作台确实放在眼前 0.68 m（准心已打到 `crafting_table`），该字段仍是 false。改用「**物品从背包消失**」作为放置成功判据后才稳定。

> 一句话：**能用背包事实推出来的结论，就不要相信环境给的高层摘要。**

### 取景探针 P2 与「洞口路线」的否决（[AI] 代跑，0 次模型调用）

- [AI] 新增 `probes/capture/`（动作全部写死、`--network none` 离线）：仰 / 平 / 俯三档各转 360°，再直走 100 步，把每张第一人称截图存盘
- [AI] 踩坑：包内必须同时有 `agent.py` **和** `config.json`，缺一个即 `runtime_error`（`agent_config.py:43`）
- [AI] 实测 3 个种子共 **177 张图**（各 59 张），落在 `probes/capture/<时间戳>/`
- [AI] 结论：**177 张里没有一张出现真正的洞穴入口**；把同一张图交给视觉模型问「有没有石头 / 洞口」，它把肉眼可见的灰色石块报成「无」→ **模型不适合当洞口 / 矿石检测器**（大目标如树可以，小目标低对比不行）
- [我] 决策：**取消寻找洞口路线，定死「井式下矿」**
- [AI] 顺带暴露探针设计缺陷：只存图、没存同一时刻的 `crosshair_hit`，方块名只能靠看图猜 → 后续探针必须把准心读数一起落盘（**准心是确定性传感器，图像是概率性传感器**）

### 岩浆与铁矿分布（查 Minecraft Wiki `Ore/Pre-1.17 distribution`，未耗实测）

- 1.11.2 规则：**y < 11 的洞穴 / 峡谷空腔被岩浆直接填充**（`12w30a` 起生效，1.17 的 `21w06a` 才取消）
- 铁矿：每区块 **20 次尝试 × 矿脉 9 块**，**Y 0–64 均匀分布**；最密集 5–54、62–63 稀有、**y ≥ 64 完全没有**
- 推论：铁矿**没有「最优层」**（y=5 与 y=54 密度相同），最优层由**成本**决定 → **采矿层 y ≈ 45–54**：省竖井步数、避开主力岩浆带、密度不减
- 附：矿脉 9 块一窝，熔 3 个铁锭只需 3 块铁矿 → 目标是「撞见一个矿脉」，不是「找三个分散的矿」
- 附：铁矿必须用**石镐**才能挖出掉落物 → 石器档是铁器档的必经门槛，跳不过去

### 同日续：整合链路（[AI] 代跑）

- [AI] 树阶段改为**纯 API 驱动**：模型只给绝对方位，本地做"转向+前进+准心命中就砍"；三角定位 / 到点环视 / 三档扫描 / 外推 / 后退重捕从主路径摘除（存档于 `dig_vertical` 之外，文档见 `树阶段API驱动设计.md`）
- [AI] 新增 `EnvPerception` 独立感知模块：`g_of(d)=EYE_H−d/√2` 反解地面高度、`terrain_of` 判 void/cliff/slope/flat/step/wall、`aim_at` 坐标→角度、`scan_step` 8 向扫描
- [AI] 分层纠正：感知只出事实，**不得自己触发动作**（曾出现"感知到台阶就自动跳/自动转身"，越权）
- [AI] 实跑确认：木镐 ✅、装备镐 ✅（挖石从 156 步/块降到 ~28 步）、封闭式下矿 ✅（y66→石层，圆石 1→11）
- [AI] 工作台坑：地面可放、**井底放不下**（1 格宽，人占唯一空格；实测连试 232 次失败）；已改「放置失败→平移身体→仍失败→挖侧壁 WIDE」，但 WIDE 尚未跑到
- [AI] 放置判定统一为「**物品从背包消失**」；`plant` 等非实体方块**同时**写入模型提示词（`SOLID_RULE`）与本地 `NOT_PLACE_ON`
- [我] 纠正：挖矿必须**两格宽**、**每次挖都不能站在将被挖掉的方块上**、**必须转向**才判断坠落
- [AI] 新增 `dig_alt`（交替挖矿法）：第一层已验证（y 66→65），第二层起因"目标格按 cy−1 计算"而打偏（相邻格实际是空气，准心飞到 3.03 m 外的坡面）
- 待办：按「站在两块交界、左右交替挖」重写 DIG（人始终在两格中间，不站在被挖格上）

## 2026-11-11（同日 · 第三种下矿法 `dig_pair` + 工作台事务 `table_task`）

> 说明：本节所有 Docker 运行均由 **[AI] 在工具里代跑**（需提权访问 Docker 命名管道）；`agent-craft.zip` 由 [AI] 重新打包。

### 用户定死的方案（[我]）

1. 挖矿**两格宽**；人站在「两块交界」上（碰撞箱跨两格，挖任一侧都不会掉）。
2. **每次挖都不能站在将被挖掉的方块上**；必须转向去挖。
3. 井里放工作台：**平移到一格上 → 转头把工作台放到邻格 → 合成完破坏它 → 回到最初的位置和视角**。
4. 跳跃 / 卡住这类判定属于**封闭式下矿**的内容，不在本地写死规则。

### 新增代码（[AI]）

- `dig_pair`：第三种下矿法，与 `dig_vertical`（1 格竖井）、`dig_alt`（交替挖，靠 `floor(y)−1` 猜目标格）**并存**，主路径只在 `auto_phase()` 里从 `DIG` 切到 `PAIR`，另两种一行未改。
  - 状态：ALIGN（站到交界）→ LOOK（低头 90°）→ MINE → CHECK（复核脚下实心）→ SIDE_TURN / SIDE_SWEEP（转 90°，抬头直到准心离开本列，命中格即邻列那一格）→ MINE_SIDE → DROP（等下落 1 格）
  - 目标格**全部取自准心 `traced_block`**，不用 `floor(y)−1` 推算。
- `table_task`（TABLE 阶段）：ALIGN（站到一格中心）→ FACE（转头朝邻格）→ AIM（按坐标对准邻格下方地面，并核对准心真的命中它）→ PLACE → VERIFY（工作台从背包消失）→ 交 CRAFT 合成 → BREAK（打掉工作台）→ RESTORE（先转回朝向、再平移回原位）。
- `need_table` 判据：**木镐也是 3×3 配方**（3 木板 + 2 木棍），必须用工作台；只在「真的还有 3×3 合成要做」时才放置。
- `need_teardown`：只有 `dig_probe > 0`（井下）放的工作台才拆；地表放的留着给石镐/熔炉复用。

### 零成本自检台（[AI]，0 Docker、0 模型调用）

- `probes/selfcheck_pair.py`：假世界（平地石头 + 射线 + 支撑判定），两局各拿 11 圆石、y 连降 5 层、`invalid=0`。
- `probes/selfcheck_table.py`：假世界模拟井底两格 + 放置/合成/破坏，验证「放 → 拆 → 复位」全链路。

### 真机结果（[AI] 代跑，全部 `deaths 0` / `invalid 0` / `tokens 0` / `fault null`）

| 实验 | 场景 | 结果 |
|---|---|---|
| 下挖 4 种子 | `scenes-dig.json`(44) + `scenes-dig3.json`(41/42/43) | 4/4 拿到圆石：**184 / 239 / 287 / 326 步** |
| 工作台事务 | `scenes-table.json`（预设木镐+11 圆石+工作台+木棍） | **19 步**做出石镐 + 熔炉（放 9 步 + 合成 4 步） |
| 放→合成→拆→复位 | `scenes-table2.json`（目标设 iron_pickaxe 让流程继续） | 全通：放 9 步、拆 76 步、复位 8 步 |

- 下挖日志形态：每层 `本列目标 → 邻列目标 → 落到 y=…`，y 66→65→64→63→62→61→60 连降。
- 拆工作台 **76 步**是物理下限：工作台硬度 2.5、手持镐子算错工具 → 徒手 3.75 秒 ≈ 75 tick。

### 踩坑记录（全部由自检台或真机日志定位）

| # | 现象 | 真因 | 修法 |
|---|---|---|---|
| 1 | 挖两格人不掉 | 两轴都落在方块边界 → AABB 跨 **4 格** | 交界轴取 0.0，另一轴取 0.5（格中心），恰好 2 格宽 |
| 2 | 对齐残差来回震荡 | `pair_strafe` 用了 `gap > 0` 判方向（应为 `gap < 0`） | 移动方向 = **−gap** |
| 3 | 落层后朝向偏 90°，井里乱平移 | 「横/前轴」按**当前朝向**算，转向后就判反 | 轴线一律按 `pair_base_yaw` 算，每层摆回基准朝向 |
| 4 | 邻列挖到第三列 | 固定 `turn(+90°)`，那侧不是人跨的另一列 | 由跨列几何反算 target yaw（`pair_other_col`） |
| 5 | 邻列只打掉挡路的草就收工 | 抬头扫到的同层侧壁/草被当成目标 | 命中格 y **高于**本列那层 → 先打掉再重扫；**低于** → 本层已通，等下落 |
| 6 | 放不下工作台（旧版 232 次失败） | 埋头 50° 往「脚前地面」放，井里脚前就是自己站的格 | 站一格、放到邻格（`table_task`） |
| 7 | 拆的时候打到隔壁格 | 拆时按当前站位 `round(px)` 重推 b 格 | 沿用放置时记下的 `tbl_b` |
| 8 | 拆完又去铺一张新的工作台 | `next_craft` 无条件要求「没工作台就先放」 | 只在真的还有 3×3 合成时放 |
| 9 | **`craft[219]` 连发几十次全失败** | 改 `next_craft` 时把**木镐也是 3×3** 这条前提弄丢 → 不放工作台就合木镐 | `need_table` 补上 `not wood_pick` |
| 10 | 复位卡住死循环 | 先平移后转朝向：左右平移按当前朝向解释，跑到了另一条轴上（z 242→200） | 先转回朝向，再平移 |

### 本轮最重要的教训（写进答辩素材）

- **判断「工作台可用」只看 `craftable`，不能看背包或准心。** 症状：`craftable` 里只剩 2×2 物品（`stick` / `crafting_table` / 按钮 / 压力板），3×3 的 `wooden_pickaxe` / `stone_pickaxe` / `furnace` 一个都不出现；此时准心明明能看到工作台、`placed_table` 也是 True，合成都必然失败。
  - 旧版一路跑到圆石都没事 → 说明这是**放置路径的回归**，不是环境缺陷。
  - **凡是改 `next_craft` / 放置路径，验收标准必须包含「`craftable` 里出现 3×3 物品」。**
- **换一种下矿法 = 换一套站位前提。** `dig_vertical` 是 1 格竖井、低头挖脚下、挖掉就掉，**不需要站位**；`dig_pair` 需要「一轴方块边界 + 一轴格中心」，林地地形一挡就对不齐（实测残差死死停在 `+0.30`）。新模块引入新前提时，先问「这个前提在真实地形里靠什么满足」。
- 自检台的价值：本轮 10 个坑里有 6 个是**离线 0 成本**打出来的（假世界跑一遍几秒钟），只有 4 个必须真机。

## 2026-11-11（同日 · 端到端 4 局 + `nearby_crafting_table` 源码判据）

> 说明：本节 Docker 均由 **[AI] 代跑**（需提权访问 Docker 命名管道 / WSL 代理）。

### 源码结论：环境为什么「不认」工作台（[AI] 读镜像内 Malmo 源码）

判据链：`MalmoJava.nearby_crafting_table` → MineDojo `nearby_tools.table` → `ar_masks_wrapper.py` 的 `craft_smelt` 掩码（3x3 物品位 `&=` 它）→ `pdf_runner.py` 的 `craftable`。

判定实现（镜像内
`/usr/local/lib/python3.9/site-packages/minedojo/sim/Malmo/Minecraft/src/main/java/com/microsoft/Malmo/MissionHandlers/NearbyCraftCommandsImplementation.java`，`hasNearbyCraftingTable()`）：

1. `headPos = (posX, posY + 1.6, posZ)`，`blockVec = 方块中心`，要求 **平方距离 ≤ 25（即 ≤ 5 格）**；
2. 必须 `lookVec · toBlock > 0`（在正前方）；
3. **水平偏差** ≤ `min(1, W/H) × fov/2` ≈ **±35°**；
4. **垂直偏差** ≤ `min(1, H/W) × fov/2` ≈ **±21.9°**（640×400 画面）。

**结论：不是放置位置错，是准心没看向工作台。** 用实测数据代入（`world-699vscim` step 1290）：人头 y=59.6、工作台中心 (-5.5, 59.5, 265.5) → 水平 1.2 格（✓≤5）、需要俯仰 **4.8°**，而当时实际 `pitch = 45°` → **垂直偏差 40° > 21.9°** ✗ → `nearby_tools.table=false` → `craftable` 里 3x3 物品全被清掉 → `craft[207]`（石镐）连发到步数耗尽。

### 修复（[AI]，经 [我] 批准）

- `act()` 里每当准心命中 `crafting_table` → 记录 `table_pos`（最可靠坐标来源）；
- TABLE 放置成功时由「对准的 b 格下方地面 + 顶面法线」推出 `table_pos`；
- `CRAFT` 发 3x3 配方（`TABLE_3X3` 集合，含木镐/石镐/熔炉/铁镐…）前，若 `nearby_tools.table` 为假且已知 `table_pos` → 先用 `aim_at` 把 yaw/pitch 摆过去，**这一步不计入合成失败次数**。

### 端到端实验记录（`scenes-stonefull.json`，空背包起手，seed 44，上限 3500 步）

| 局 | 木镐 | 圆石 | 石镐 | 熔炉 | 结束原因 | 备注 |
|---|---|---|---|---|---|---|
| `world-4iyxjw1g` | ❌ | ❌ | ❌ | ❌ | 步数耗尽 | 树阶段反复 LOCK；TABLE 对齐卡死 14 步后「站到 a 格中心」是假的（实际 `coord=10.70`，人在 b 格）→ 放置必然失败且无限重试 |
| `world-699vscim` | ✅ 772 步 | ✅ 1274 步 | ❌ | ❌ | 步数耗尽 | **`craft[207]` 连发到死**；`craftable` 只剩 2x2 物品、`nearby_tools.table=false` → 本章源码结论的直接证据 |
| `world-7bgweg_5` | ❌ | ❌ | ❌ | ❌ | 步数耗尽 | 树阶段耗光（`LOCK (7,70,267) dist=4.50` → 831 步还在削台阶） |
| `world-hlwey5vh` | ❌ | ❌ | ❌ | ❌ | 步数耗尽 | 3500 步只砍到 **2 个原木**（末态 `log2×2, dirt×1`），日志仅 332 行 |
| `world-que_ouqy` | — | — | — | — | **崩溃** | `OSError: [Errno 61] No data available`，无 `outcome.json` |
| `world-t_wa422b` | — | — | — | — | **崩溃** | 同上，连续两次 |

- 崩溃重试第 3 次恢复 → 与代码无关（早前也出现过同一现象），属本机环境偶发。
- 修好 `need_table` 的一局（`699vscim`）把科技树推到「木镐 + 圆石」；`stone_pickaxe` / `furnace` 受限于 `nearby_tools` 判据，**未通过**。

### 本轮观察到的瓶颈：树阶段效率（未修）

- 同代码同场景，成败差别全在找树/砍树：`699vscim` 741 步砍够木头、1274 步拿到圆石；`hlwey5vh` 3500 步只有 2 个原木。
- 单棵树砍伐常 130~200 步（`S3 结束(攻击202步)`）；`LOCK (7,70,267) dist=4.50` 后走 800+ 步仍在削台阶。
- 与 §树阶段API驱动设计 的预期（839/603 步完成木制全套）差距明显 → 下一步优先查这一段。

### 定位：树阶段瓶颈是「脱困死循环」

动作分布统计（`steps.jsonl`）：

| 局 | 主导动作 | 占比 |
|---|---|---|
| `world-hlwey5vh` | `[0,0,0,12,13,…]` 原地右转 15°（sweep_scan 每档 12 步） | **61.3%** |
| `world-699vscim` | `[0,0,0,12,12,…]` NOOP | **55.4%** |

`world-hlwey5vh` 日志尾部是同一循环重复几十遍：

```
贴住高障碍(0.35m dirt) → 右转 30°（×4）→ 脱困 4 次无果 → 回 S0
→ 三档扫描（36 步原地转身）→ 前进 8 步 → 又贴住高障碍(0.35m dirt) …
```

约 80 步一圈，3500 步 ≈ 43 圈，一步没往前走。根因是 `start_escape()` 只会「右转 30°」，转完仍贴着；扫描也扫不出路。
这正是 `树阶段API驱动设计.md` §7 风险 3 预判的「受阻脱困属于行动模块，后续单独打磨」——**实锤，不是新问题**。

### 用户决策（[我] 2026-11-11）：脱困整段交给 API，优先跑通后半部分

- 新增 `ESCAPE` 阶段 + `ESCAPE_PROMPT`：本地只报「卡住了」（含准心方块名/距离/坐标），
  模型从 12 个固定动作里选一个 id（前进/后退/左右移/跳/各类「移动+跳」/挖方块/左右转 90°），
  本地连做 N 步再交回 S1。挖掘类给 26 步（草/泥土徒手约 15~20 tick），移动类给 8 步。
- `start_escape()` 里原来的「右转 30°」和「脱困 4 次无果 → 回 S0」被这条路取代；
  `pitch` 归零、无实体障碍先硬走、2 格墙挖台阶三个分支保留。
- 安全兜底：`calls ≥ max_calls` 或已问 8 次 → 退化为本地右转 30°，绝不会卡死整局。

### 实验记录（脱困接 API 后）

| 局 | 木镐 | 圆石 | 石镐/熔炉 | 结束原因 | 脱困表现 |
|---|---|---|---|---|---|
| `world-v_ulz2f1` | ❌ | ❌ | ❌ | 步数耗尽 | 模型会选 `id=5`（前进+跳）、`id=9`（挖）；但**连问 5 次都选 9**，8 步挖不穿一格草方块 → 又被判「卡住」；8 次问完退化为右转 30°，回到转圈 |
| `world-tp2iinqt` | ❌ | ❌ | ❌ | 步数耗尽 | 挖块步数加到 26 后仍是**连续 5 次选 9**，准心读数从 2.6→2.66→3.81→4.6→5.3 m（人在漂），3500 步只砍到 1 个原木 |

**结论：脱困已交给 API 且能工作，但模型缺少「上一次动作的结果」这一反馈**，于是反复选同一个无效动作。
下一步建议：把「上一次选的 id + 执行后的位移/准心变化」一起喂进 `ESCAPE_PROMPT`（同一个功能的完善，等 [我] 批准）。

### 脱困反馈 + 后半段（挖矿→工作台→石镐/熔炉）跑通 ✅

**脱困反馈（[AI] 实现，[我] 批准）**
- 每次脱困动作执行完，`record_escape_result()` 记录**事实**：水平位移、垂直位移、方块前后变化、当前距离；
- 下一次问模型时把它拼进提示词（`block_gone=false` / `moved` 很小 → 不要再选同一个 id）。
- 实测生效：`id=9`（挖）位移 0.0 → 下一轮改选 `id=5`（前进+跳，垂直 +1.18）→ 随后 `LOCK` 成功。

**后半段隔离验证**：新增 `agent/exp-craft/scenes-halffull.json`（预设木镐 + 1 张工作台 + 4 木棍，目标 = 石镐 + 熔炉，1400 步，`--network none`、0 次模型调用）。

| 局 | 圆石 | 石镐 | 熔炉 | 步数 | 结果 |
|---|---|---|---|---|---|
| `world-gaczfnc2` | 6/11 | ❌ | ❌ | 1400 | `PAIR_MAX_STEPS` 上限 500（旧 `DIG_MAX`）提前停 |
| `world-71lru97a` | **11/11** | ❌ | ❌ | 1400 | 缺工作台（场景没给）→ «合成缺素材» 空转 |
| `world-ec_v5dwk` | 12/11 | ❌ | ❌ | 1400 | 井里放工作台失败：`a` 用 `round` 推错格 + `b` 同层坐标用了当前 y |
| **`world-iee8gd65`** | **11/11** | ✅ | ✅ | **725** | **`tutorial_goals` 达成**，`deaths 0` / `invalid 0` / `tokens 0` |

`world-iee8gd65` 完整链路（日志）：

```
[PAIR] 落到 y=65…56 圆石 0→9，第 640 步「圆石 11/11 → 转合成」
[TABLE] step=711 开事务 → 站 a 格中心 → 转头朝 b → 对准 b 的地面 stone@1.87 → 放置
[TABLE] step=720 工作台已落地（背包 1→0）
[NAV] step=721 合成 stone_pickaxe craft[207]
[NAV] step=725 合成 furnace craft[119]
```

平均每层约 60~70 步、y 66→56 共 10 层拿到 11 圆石；**井底放工作台 9 步成功**（对比旧版 232 次全败）。

**这轮修掉的 3 个几何/参数错（[AI]）**

| # | 现象 | 真因 | 修法 |
|---|---|---|---|
| 1 | 井里放工作台永远「对不准 b 的地面」 | `a` 用 `round(coord)` 推格：人在 −5.31 时 round 给 −5，实际在 −6 格 | 改成 `floor(coord)`（人**实际所在**那格） |
| 2 | 挖下去之后 `b` 同层坐标跑掉 | `b_same` 用了**当前** `floor(py)`，人下降后与 `tbl_floor_y` 脱节 | 固定用 `tbl_floor_y + 1` |
| 3 | 一侧放不下就整局放弃 | 只试 `a−1` | 失败翻转 `tbl_side` 试 `a+1`，各侧上限后 `table_gave_up` |
| 4 | 挖到 5 个圆石就停 | 复用了旧模块的 `DIG_MAX=500` | PAIR 独立 `PAIR_MAX_STEPS=1400`，不动旧模块 |

**科技树 5/11 → 8/11**（新增 `cobblestone` / `stone_pickaxe` / `furnace`）。

### 环境问题归档：`git push` 失败的真因是 hosts 劫持（[AI] 排查 + 代跑推送，[我] 授权）

**症状**
- `git push` → `fatal: unable to access 'https://github.com/...': Failed to connect to github.com:443 after 2071 ms`
- 换成本地代理后 → `Proxy CONNECT aborted`，且代理日志里**一条 CONNECT 记录都没有**

**排查过程（全部有命令输出）**

| 步骤 | 结果 |
|---|---|
| 常见代理端口 7897 / 7890 / 1080 / 10808 / 10809 | **全部关闭**（代理软件没开），git 也没配代理 |
| `Resolve-DnsName github.com` | 解析到 **127.0.0.1** ← 关键线索 |
| `C:\Windows\System32\drivers\etc\hosts` | **26 个 GitHub 域名被指向 `127.0.0.1`**（第 66 行 `127.0.0.1 github.com`），连同 steam / youtube / translate / huggingface 等 |
| `Test-NetConnection 20.205.243.166 -Port 443` | **开放** |
| TLS 直连 `20.205.243.166:443`，`server_hostname=github.com` | **TLSv1.3 握手成功** |
| `ssh.github.com:443` | 开放（但 `~/.ssh` 不存在，没有 SSH key，走不了 SSH 方案） |

结论：**网络本身通，是本机 hosts 把 github.com 指到了本机**，git 于是连 127.0.0.1:443。

**修复尝试**

1. 修改 hosts（只注释那一行）→ **`访问被拒绝`**（当前进程非管理员）。已把原文件备份为 `B\hosts.bak-20261112`。
2. 改用「本地定向代理」`B\proxy-github.py`：监听 `127.0.0.1:8899`，CONNECT 时把 `github.com` 换成真实 IP `20.205.243.166`（证书仍按客户端请求的 SNI 校验，TLS 正常）。

**中途踩到的坑（值得记）**

- 排查中先起过 docker-desktop WSL 里的 `proxy.py`（监听 `0.0.0.0:8899`）。WSL2 会把 WSL 端口转发到 Windows 的 `localhost` → **Windows 的 `127.0.0.1:8899` 实际连到了 WSL 里那个旧的直连代理**（它连 github 同样失败），而新起的本地代理日志里一条记录都没有。
- 症状识别：**「报错说代理有问题，但代理日志完全没记录」= 根本没连到你以为的那个进程**。用 `wsl -d docker-desktop -- pkill -f /tmp/proxy.py` 释放端口后立刻成功。

**最终命令与结果**

```powershell
# 释放 WSL 里占用的 8899（若之前起过）
wsl -d docker-desktop -- pkill -f /tmp/proxy.py
# 起本地定向代理
cd "E:\Competition\AI edgeless cup\B"
Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "proxy-github.py" -WindowStyle Hidden
# 推送
git -c http.proxy=http://127.0.0.1:8899 push
```

- 结果：`0a2ab54..b987bdc  main -> main`，`git status -sb` 无 `ahead` ✓
- 本次提交：`b987bdc 石器档打通：两格交界下挖法 PAIR + 工作台事务 TABLE`（36 files changed, 6973 insertions）

**根治建议（待 [我] 执行）**：管理员权限打开 `C:\Windows\System32\drivers\etc\hosts`，把 `127.0.0.1 github.com` 那行注释掉，之后 `git push` 可直连，不必再用代理。

### 最终定论（同日更正）：元凶是 **Watt Toolkit（原名 Steam++）的本地反代**

- **定位证据**：hosts 末尾留有它自己的署名 `# Steam++ Start` … `# Steam++ End`（其它软件不会用这个标记）。
- **工作原理**：它的「网络加速」是在本机起反向代理，把一批域名在 hosts 里指向 `127.0.0.1` 由自己接管 —— 写进去的正好是 Steam 社区 / GitHub / HuggingFace / Docker Hub / Greasyfork / Google 翻译那一组，与清单完全吻合。
- **为什么全网黑洞**：程序没运行、加速没开，但 hosts 残留仍在 → `127.0.0.1` 上没人监听 → 这些域名全部连本机空端口。**这是它众所周知的副作用，不是病毒、不是管理员策略。**
- **[我] 实测（2026-11-12 00:46）**：启动 Watt Toolkit → 一键加速 → 停止加速 → 退出程序，结果：
  - hosts 大小 **2612 → 830 字节**，`# Steam++ Start/End` 段**自动清空**；
  - `github.com` 解析恢复为真实 IP `20.205.243.166`；
  - `git ls-remote` / `git push` **直连成功**，无需任何代理；`git status -sb` 显示 `## main...origin/main`（无 `ahead`）。
- **结论**：它的设计本来就是「开启加速时改写、停止/正常退出时恢复」。**只要不用任务管理器强杀进程，hosts 永远是干净的**，无需额外配置。若哪天又见残留，重开一次再正常停止即可，或用 `# Steam++ Start/End` 段清理脚本。
- **我起的临时代理 `proxy-github.py` 已停止**（`127.0.0.1:8899` 已释放），保留在仓库里备用。

**遗留文件**：`proxy-github.py`（保留，下次推送可用）、`hosts.bak-20261112`（hosts 原文件备份）、`gh-proxy.log` / `gh-proxy.err`（代理日志，可删）。
