# Learning Log

> 用途：**自己的学习笔记**（术语、命令、踩坑）。过程与实验数据记在 `DailyProgress.md`。

## 2026-10-16

### Goals

- [x] Goal 1 · install WSL2 + Ubuntu + python
- [x] Goal 2 · activate python venv
- [x] Goal 3 · run requests → JSON

### Where I place / what I name

- Workspace: ~/wujie
- home directory: /home/jiuxiangz

### What I learned

1. VS Code 左下角 "><" 可切换 "WSL: Ubuntu" 与 Windows 本地
2. PowerShell（右键 Windows 底部 → 管理员终端）
3. ctrl+shift+C/V 在 Linux 终端里复制/粘贴
4. venv = virtual environment（虚拟环境）
5. . = 隐藏文件/文件夹
6. ~ = 家目录
7. bin = 存放可执行命令的目录
8. source = 在当前 shell 里运行脚本
9. script = n 条命令的集合
10. source .venv/bin/activate 或 .venv/bin/python（激活后命令提示符前出现 (.venv) 标记）
11. pip = 安装第三方库的命令
12. pip install requests // 安装 requests 库
13. python probe.py // 用 python 解释器运行 probe.py

### Issues & Fixes

- Problem: 新开终端后装库报 `externally-managed-environment`
- Cause: 没有激活 venv，pip 落到了系统 Python 上（Ubuntu 禁止直接写入系统 Python）
- Solution: 先 `cd ~/wujie && source .venv/bin/activate`，再用 `python -m pip install <包名>`

### Takeaways

- ctrl+shift+C/V 在 Linux 终端里复制/粘贴
- 路径写法：Windows 用 "\"，Linux 用 "/"
- 新开终端 = 先激活 venv（两步：cd ~/wujie + source .venv/bin/activate）

## 2026-10-17

### Goals

- [x] Goal 1 · 调通 LLM API，拿到能被 json.loads() 解析的动作 JSON（七步第①步）
- [x] Goal 2 · 做一次「带 / 不带 response_format」的对比实验
- [x] Goal 3 · 整理三份文档（README 骨架 / 实验记录 / 本笔记）

### Where I place / what I name

- 代码：`call_llm.py`（调模型拿动作 JSON）、`compare_json.py`（对比实验）、`probe.py`（requests→JSON 探针）
- 配置：`.env`（存 DS_API_KEY，已被 .gitignore 忽略，不进仓库）
- 文档：`README.md`（交付物，精简）、`DailyProgress.md`（实验记录）、`LearningLog.md`（本笔记）

### What I learned

1. OpenAI 兼容接口：换厂商 / 换模型改 —— base_url、api_key、model
2. .env + load_dotenv()：把 key 和代码分开，代码可以公开，key 留在本地
3. response_format = {"type": "json_object"}：在 API 层强制模型输出 JSON
4. json.loads(text)：把模型输出的「文本」变成 Python 字典，Agent 才能直接取用
5. 解析成功率 = N 次调用中能解析成功的次数占比，衡量的是「稳定」，不是「某次成功」
6. Agent 主循环要跑几百步，每一步都解析一次 → 稳定性差会拖垮整体表现
7. `python -m pip install <包名>`：用「当前这个 python」的 pip 装包，避免装错环境
8. Error：externally-managed-environment 忘进 venv
9. `git status --short`：提交前先看哪些文件会上去（`.env` 绝不能出现）
10. 文档分工：README 给评委（精简 + 证据），DailyProgress 给自己（只增不删，答辩问答靠它）
11. 样本太小只能「观察」不能「下结论」（5 次 vs 5 次说明不了差别）

### Issues & Fixes

- Problem: 跑 `call_llm.py` 报 `ModuleNotFoundError: No module named 'dotenv'`
- Cause: 装库时没激活 venv，pip 装进了系统 Python，而脚本用的是 venv 里的 Python
- Solution: 激活 venv 后重装 `python -m pip install python-dotenv`，并用 `python -c "from dotenv import load_dotenv; print('ok')"` 验证

- Problem: VS Code 命令面板搜不到 `Python: Select Interpreter`
- Cause: Python 扩展没装在 WSL 侧（Remote-WSL 不会自动继承 Windows 侧的扩展）
- Solution: 暂时跳过 —— 终端里跑脚本不受影响；要补就在扩展面板点 "Install in WSL: Ubuntu"

### Takeaways

- 新终端第一件事：`cd ~/wujie && source .venv/bin/activate`
- 装库只认 `python -m pip install`
- 记实验一定要带数字（5/5 比「跑通了」有说服力）

## 2026-10-18

### Goals

- [x] Goal 1 · 安装 Miniconda（清掉一次畸形安装后重装并验证）
- [x] Goal 2 · 搞清 venv 与 conda 的分工、以及"激活"的机制
- [x] Goal 3 · 实测 `bash` 的 `-c` / `-l` / `-i` 三个开关对 `.bashrc` 的影响

### Where I place / what I name

- Miniconda 安装位置：`/home/jiuxiangz/miniconda3`
- 启动配置：`~/.bashrc` 末尾的 conda init 块（备份：`~/.bashrc.bak.conda`）
- 两套环境：`~/wujie/.venv`（跑 `call_llm.py`）｜ `/home/jiuxiangz/miniconda3`（后面装 MineDojo）
- 临时脚本：`/mnt/e/tmp/`（[AI] 为本次安装所写，属一次性工具，不进仓库）

### What I learned

1. conda 是「包管理器 + 环境管理器」；Miniconda 是它的精简发行版（Anaconda = conda + 几百个预装库的巨型版）
2. venv 只能给系统已有的 Python 建隔离外壳（换不了 Python 版本、装不了非 Python 依赖）；conda 能指定 Python 版本、还能装 JDK 等二进制依赖 → MineDojo 需要后者
3. `PATH` 是一串目录清单，敲命令时按顺序查找、命中第一个：conda init 把 `miniconda3/condabin` 加进 `PATH`（在交互式 shell 里生效），所以 `conda` 命令不用激活就能用；venv 靠 activate 把自己的 `bin` 临时插到最前面
4. 激活 = 改 `PATH` + 改提示符 `PS1`；`(.venv)` 只是"信号"，判断在哪个环境要看 `which python`
5. `PS1` 里 `\[ \]` = 不占屏幕宽度的非打印区；`\u \h \w \$` = 用户名/主机名/当前目录/提示符；`\033[01;32m` 这类是 ANSI 颜色码
6. Ubuntu 系统里只有 `python3`，没有 `python`（`python` 这个名字要靠 venv / conda 环境提供）
7. Windows 侧会先"解析"一遍再传给 WSL：双引号内的 `$HOME` 会被 PowerShell 替换成 `C:\Users\...`（单引号不展开；最稳的是写成 `.sh` 文件）
8. `bash` 的三个启动开关是三个独立维度：`-c` 管"跑我给你的文本、跑完就退出"；`-i` 管"装成交互式 shell"；`-l` 管"装成登录 shell、额外读 `~/.profile`"
9. `.bashrc` 是边读边执行的（读一行、执行一行）。它开头的 `case $- in *i*) ;; *) return;; esac` 是门卫：`$-` 是当前 shell 的开关字母串，交互式时含 `i` → 含 `i` 就继续往下读，不含就执行 `return`（`return` = 停止执行当前被读入的文件，回到读它的地方）→ 所以非交互时第 4 行就收工，末尾的 conda init 完全没被读到
10. `-l` 会让 bash 读 `~/.profile`，而 `.profile` 里有 `. "$HOME/.bashrc"` 那行 → 这正是 `-lc` 能"碰到 `.bashrc` 却读不完"的原因；决定成败的字母是 `i`，不是 `l`
11. 环境变量（`PATH`）会被子进程继承，shell 函数不会继承 → 所以 `type conda` 报"文件路径"还是"函数"才是判据：报"函数"说明 conda init 真的执行过；报"文件"只说明 `PATH` 里有它。要排除继承干扰，用 `env -i` 清空环境再测

### Issues & Fixes

- Problem: Miniconda 装到畸形路径 `/home/jiuxiangz/C:UsersJiuXiangZ`，conda 报 `libmamba.so.4` 找不到（[AI] 代跑安装时踩到）
- Cause: 命令用双引号包裹后，PowerShell 抢先展开 `$HOME` → 传进 Linux 的是 `C:\Users\JiuXiangZ/...`，反斜杠在 Linux 里被当普通字符
- Solution: 删畸形目录 → 备份后用 `sed` 整段删除 `.bashrc` 里错误的 conda init 块 → 把安装命令写成 `.sh` 文件、路径硬编码 `/home/jiuxiangz/miniconda3` 重装

- Problem: [AI] 用 `bash -lc 'conda --version'` 验证时报 `command not found`，一度误判为安装失败
- Cause: `.bashrc` 开头的门卫对非交互 shell 直接 `return`（第 4 行收工），conda init 没被执行；`-l` 让 `.profile` 读到了 `.bashrc`，但门卫把它挡在开头
- Solution: 改用交互式 `bash -ic` 复验 → `conda 26.9.3` 正常。结论：`-i` 才是关键，`-l` 只影响是否多读 login 那层文件

- Problem: [我] 执行 `deactivate` 后，`which python` 没有任何输出
- Cause: 正常现象 —— Ubuntu 只提供 `python3`，系统里没有 `python` 这个名字
- Solution: 无需处理；要看系统 Python 用 `which python3`

- Problem: [我] 四条 `type conda` 的结果和预期不一样（本以为 `-c` / `-lc` 会"找不到"，实际都找到了）
- Cause: `PATH` 被子进程继承 —— 交互式终端启动时 conda init 已把 `condabin` 加进 `PATH`，子 shell 一出生就带着它；而 shell 函数不继承
- Solution: 用 `env -i HOME="$HOME" PATH=/usr/bin:/bin bash -ic 'type conda'` 清空环境复测，才看清"函数 vs 文件"的差别

### Takeaways

- 从 Windows 侧给 WSL 传命令：能用单引号就别用双引号；带变量或反斜杠的一律写成 `.sh` 文件执行
- 判断"在不在某个环境"，永远看 `which python` / `which python3`，不看提示符（激活真正改变的只有 `PATH`）
- 一个终端只激活一个环境：跑 `call_llm.py` 用 venv，跑 MineDojo 用 conda 环境
- 装新工具后必做"回归检查"：确认旧工具（老 venv）没被弄坏
- 排查"明明配好了却不生效"时，先怀疑"我是不是在非交互 shell 里跑的"（脚本、自动化、`-c` 场景都属非交互）
- "同一命令在 A 处能跑、B 处不能跑" → 先比两处的父进程环境（`PATH` / 环境变量），再怀疑代码

## 2026-10-18 · Git 提交流程

### What I learned

1. Git 有四个区域：工作区（我的文件夹）→ 暂存区（已 add）→ 本地仓库（已 commit）→ 远程仓库（已 push）。**别人只看得见第 4 个 —— commit 不等于上传**。
2. `git status --short` 一次显示三类状态，**不是只看暂存区**：左列 = 暂存区 vs 上次提交；右列 = 工作区 vs 暂存区。
3. 两列怎么读：

   | 显示 | 含义 | 会进这次提交吗 |
   | --- | --- | --- |
   | `?? notes.md` | 新文件，Git 还没跟踪 | 不会 |
   | ` M notes.md` | 改了但没 add | 不会 |
   | `M  notes.md` | 已经 add | 会 |
   | `MM notes.md` | 已 add，add 之后又改过 | 会（提交 add 那一刻的版本） |
   | `A  new.py` | 新文件已 add | 会 |

4. 提交前先跑 `git status --short`，是为了在 add 之前看清全貌、确认没有 `.env` 这类不该上去的文件；先生成再撤，永远比先 add 再捞出来省事。
5. `git add .` 是无差别收编，容易把日志、缓存、密钥顺手带进去 → 改成按文件名精确 add。
6. `git rm -r --cached 目录/` 只停止跟踪，磁盘上的文件还在（适合把误提交的运行日志移出）。
7. 固定五步：`git status --short` → `git add 文件名` → `git commit -m "标题" -m "正文"` → `git push` → `git status -sb` 复查有无 `ahead`。

### Issues & Fixes

- Problem: 提交了两次都忘了 push，GitHub 上看不到
- Cause: 误以为 commit 就等于上传
- Solution: 固定流程最后一步 push，并用 `git status -sb` 确认没有 `ahead`

- Problem: `git add .` 把 `logs/` 下 7 个运行日志一起提交了
- Cause: 日志是 MineDojo 每次运行生成的产物，会不断累积
- Solution: `git rm -r --cached logs/` + 把 `logs/` 写进 `.gitignore`

### Takeaways

- 判断该不该提交：能在别的机器上一条命令重新生成的东西（日志、环境、缓存），就不提交
- `.env` 永远不进仓库，必须留在 `.gitignore` 里
- 记不住就背这一句：**先 status，后 add；按名字，别用点**

## 2026-10-18 · MineDojo 打通（环境层知识）

### What I learned

1. `reset` / `step` / `obs`：reset = 让 Agent 出生并拿到第一帧观测；step = 给一个动作、世界走一步、返回新观测。观测是一个固定 9 个 key 的字典。
2. 9 个字段分 5 类：视觉（`rgb`、`masks`）｜身上（`equipment`）｜背包（`inventory`、`delta_inv`）｜身体（`life_stats`）｜所处（`location_stats`、`nearby_tools`、`damage_source`）。
3. `pos` = 三维坐标 `[x, y, z]`，y 是高度、x/z 是水平方向；前进时 z 递增 → 证明动作真的作用到了世界。
4. 「能打印观测」≠「动作生效」：前者只证明环境启动成功，必须看 step 之后状态有没有变。
5. 探针（probe）= 只做一件事的最小程序，绕过整条链路直接调用出问题的那个函数。它的价值不是「快」，是「变量少」：4 分钟 → 40 秒，路上变量从 6 个压到 2 个。
6. LWJGL 2.9.4 靠外部命令 `xrandr` 枚举显示模式（不是调库函数）；命令不存在 → 空数组 → 崩。

### Issues & Fixes

- Problem: `Could not find com.github.SpongePowered:MixinGradle:dcfaf61`
- Cause: jitpack 上该 commit 构建状态为 `Error`、POM 直接 404；旧脚本还依赖已于 2021 年关停的 jcenter
- Solution: 按官方未合并的 PR #137 改 `Malmo/Minecraft/build.gradle`（加 `repo.spongepowered.org`、坐标换成 `org.spongepowered:mixingradle:0.6-SNAPSHOT`）

- Problem: Minecraft 启动崩，报 `No OpenGL context found`
- Cause: **不是** OpenGL / 显卡 / 显示环境的问题 —— LWJGL 调用的 `xrandr` 命令在本机不存在，显示模式列表返回空数组
- Solution: `sudo apt install x11-xserver-utils`；探针复测：WSLg `:0` → 35 个模式

- Problem: Gradle daemon 带着旧环境变量（`DISPLAY=:0`），新设置不生效
- Cause: daemon 是常驻进程，不会自动更新环境变量
- Solution: 跑之前 `pkill -f GradleDaemon`

### Takeaways

- 报错信息 ≠ 真因，要顺着崩溃报告的 `Caused by` 一层层往下剥
- 改环境变量后，先怀疑有没有旧的后台常驻进程还在跑
- 想缩短试错，靠的不是「跑得更快」，而是「把变量变少」

## 2026-10-19 · Docker 与官方比赛环境

### Goals

- [x] Goal 1 · 装 Docker Desktop、拉官方镜像
- [x] Goal 2 · 打包 agent.zip 并跑通最小验证（woodcraft）
- [x] Goal 3 · 工作区迁到 E 盘正本 + GitHub 备份

### Where I place / what I name

- 工作区正本：`E:\Competition\AI edgeless cup\B\`
- 官方开发包：`B\wujie-world-starter\`（挂载进容器 `/workspace`）
- 提交包：`agent.zip`（根目录 `agent.py` + `config.json`）
- 跑试产物：`practice-output\world-xxxx\`（`review.html` / `replay.mp4` / `steps.jsonl` / `result.json`）
- 本机实验环境：`B\.venv`（Windows，Python 3.11.9）

### What I learned

1. Docker 镜像分层；`docker pull` 分"下载层"与"解包组装"两阶段，组装阶段 `docker images` 暂时看不到镜像属正常
2. 免费公共镜像源对 4~5GB 大镜像会分时段限流（卡 `Pulling fs layer`、无数据传输）→ 换低峰 / 代理直连 / 要 tar 包
3. **拉取期间重启 Docker Desktop 会清空已下载层缓存**，进度归零
4. 容器与宿主机靠 `--mount type=bind,source=<宿主>,target=/workspace` 共享**同一份**文件
5. `-e PYTHONPATH=/workspace` 让容器能找到开发包模块
6. 离线练习加 `--network none`；**要调模型必须去掉它**
7. 镜像内跑图形程序靠 `xvfb-run`（虚拟显示器 / 无头）
8. 动作 = 8 个整数，`limits=[3,3,4,25,25,8,244,36]`；**任一项越界 → 该步动作被丢弃、记为无效**
9. **动作默认每 20 步才重新决策**，其间重复上一次动作 → `前进=1` 是连走 20 步，不是 1 步（这个 20 是**示例 agent 自己**的节奏：`model_agent.py` 的 `model_interval` 默认 20、可取任意正整数；框架每一步都调 `act()`，**环境并不强制 20 步**）
10. **转头（下标 3、4）和一次性操作（下标 5 ∈ {2,4,5,6,7}）只生效一次**，非决策步要归零
11. `crosshair_hit`：准心命中**最近的第一个**方块（10 米内、穿不过墙）；空气 → `block_name="none_in_range"`；命中则给 `traced_block_x/y/z` 绝对坐标
12. 一步前进 ≈ **0.15 格**（实测），不是 1 格
13. 模型调用：`ModelClient.chat(text, images=[...])`，图片拼成 `data:image/jpeg;base64,...` 发给多模态模型
14. 密钥三分：`DS_API_KEY`（自用）｜`UESTC_MODEL_API_KEY/URL/NAME`（框架调模型）｜`EVALUATION_API_TOKEN/URL`（框架发给 agent 的临时令牌）；**zip 内绝不出现密钥**
15. 框架**只执行 `agent.py`**；`model_agent.py` 是参考样例、不会被调用

### Issues & Fixes

- Problem: `docker pull` 卡在 `Pulling fs layer`、无数据传输
  - Cause: 免费镜像源对大镜像分时段限流
  - Solution: [我] 改用代理 `127.0.0.1:7897` 直连 `docker.io`
- Problem: 重启 Docker Desktop 后拉取进度归零
  - Cause: 重启清空已下载层缓存
  - Solution: 拉取期间不重启 Docker

### Takeaways

- 大镜像下载别反复无效重试，换时段 / 换直连 / 要 tar 包
- `--network none` = 离线练习；调模型记得去掉

## 2026-10-20 · Docker 运行、模型发图与随机性

### Goals

- [x] Goal 1 · 跑通第③步最小闭环（读观测 → 拼提示词 → 调模型 → 执行动作）
- [x] Goal 2 · 验证模型能不能「看图」
- [x] Goal 3 · 搞清「模型输出随机」到底出在哪一层

### Where I place / what I name

- 提交包：`agent.zip`（根目录 `agent.py` + `config.json`）
- 实跑产物：`practice-output\world-xxxx\`（`result.json` / `steps.jsonl` / `review.html` / `replay.mp4`）
- 识图探针：`probe_image_support.py`（用仓库已有真实截图，不依赖 PIL）
- 分析脚本：`analyze_step3.py`、`check_obs.py`（一次性工具，不进仓库）
- 第③步场景：`scenes-step3.json`（`max_steps=200` → 每局 10 次模型调用）

### What I learned

1. `docker` 命令找不到，多半是**这个终端窗口在 PATH 生效前就打开了** → 新开窗口，或先把 Docker Desktop 的 `resources\bin` 加进 `$env:PATH`；不一定是 Docker Desktop 没启动（本次引擎其实正常，客户端/服务端 29.8.2）
2. Token 计数本身就是最好的探针：带图 `prompt_tokens=215` vs 无图 `15` → **差 200 就是图片的真身**；不看画面也能证明「模型确实收到了图」
3. 官方示例本来就发图（`chat(prompt, images=[...])`）——「DeepSeek 是纯文本所以收不到图」这个判断被 token 数推翻
4. `temperature` = 采样随机度：0 ≈ 每次挑最可能的词、更高 = 更发散。**但框架没把它暴露出来**（请求体只有 `model / messages / max_tokens / stream`），所以正式 agent 关不掉随机性
5. 随机性要分层看，混在一起就测不清：
   - **L1 动作层**：固定输入重复问，能逐字比较 → 最简单
   - **L2 策略层**：给几个受控选项，看选哪个
   - **L3 感知层**：判断树的方向、群系、矿洞，需人工标注 ground truth，看「一致性 + 正确率」两个指标
6. 「同一段提示词、两次动作不同」**不能**证明随机 —— 因为每次喂进去的**观测值不同**。要证明随机，必须**固定输入、重复问 N 次**
7. 「记录里图是空的」≠「模型没收到图」：日志由 `pdf_runner.py` 用 `include_image=False` 生成，是记录器的选择，不是 agent 的行为
8. 探针思路复用：**把变量压到最少**，比「跑得更快」更有价值

### Issues & Fixes

- Problem: `docker : 无法将"docker"项识别为 cmdlet…`
  - Cause: 终端窗口早于 PATH 生效打开（一度被误判为 Docker Desktop 未运行）
  - Solution: 新开窗口，或先 `$env:PATH = "C:\Users\...\DockerDesktop\resources\bin;$env:PATH"` 再执行

- Problem: 探针脚本报 `ModuleNotFoundError: No module named 'PIL'`
  - Cause: 首版想用 PIL 现场合成测试图
  - Solution: 改成直接读仓库里已有的真实截图（`archive\frame_reset.png`），只依赖 requests / dotenv

- Problem: PowerShell 里内联 `python -c` 引号被吞（含反斜杠的路径报 SyntaxError）
  - Cause: Windows 侧先解析一遍再交给别的程序
  - Solution: 把检查逻辑写成独立 `.py` 文件再执行

### Takeaways

- 判断「模型有没有收到图」，看 token 差比看图更可靠
- 想测随机性，先分清是哪一层；固定输入 + 重复 N 次，是唯一的入门条件
- 「官方示例怎么写」是最省事的正确答案来源 —— 逐字 diff 比凭印象猜靠谱
- 只看一局的数字不下结论，多局看分布

## 2026-10-21 · 行走模块联调

### Goals

把「行走」从一堆散动作，做成一个能自己发现走不动、自己判断原因、自己绕开的循环。

### Where I place / what I name

这一层在规则层最底部：它不追求「走得对」，先保证「走得动、不掉血」。

### What I learned

- 阈值不能取在实测读数上。实测正好是 `1.2999999`，阈值写 `<= 1.3` 就会被等号判错 —— 阈值要落在两个实测锚点**中间**（0.300 与 1.300 → 取 0.8），并留余量。
- 「不动」不等于「被挡住」。模型自己说不动、后退后的起步、落地缓冲，位移都很小。所以受阻判据必须加前提：**当前动作确实是前进**，并且**要连续几步**才算。
- 转身不需要空间。玩家碰撞箱原地旋转占位不变，所以「先退三步再转」是白花步数，还制造了假不动。
- 一个障碍的高度，和「能不能跳上去」，是两件事。头顶净空不足时，1 格台阶也跳不上去。所以判据要落在「跳完 y 有没有升」上，而不是「看起来是不是 1 格」。
- 有意图（航向）和没意图，差别巨大。没有航向时，受阻就 +90°，于是在山坡上从「往上走」变成「往侧面走」，侧面就是坡沿 —— 这就是那次 4 格坠落的直接原因。

### Issues & Fixes

| 症状 | 真因 | 解法 |
|---|---|---|
| 1 格台阶被判成「贴住高障碍」 | 阈值 1.3 + 等号，正好卡在实测值上 | 阈值 0.8 + 严格小于 |
| 水里打转 80 步 | 没有方向记忆，每次 +90° 又转回原方向 | 待做：8 扇区禁行表 |
| 爬完台阶后坠崖 | 受阻后无条件横转，山坡侧面即坡沿 | 待做：爬升中禁止横转，改侧移 + 回正 |
| 后退后误判受阻 | 反转首步位移 0.016/0.009/0.005 | 取消后退；换向后 8 步不计受阻 |

### Takeaways

- 把「猜测」变成「测量」之后，很多争论自动消失：抬头发 18 还是 6、后退要不要转 180°、掉头要 12 步还是 1 步 —— 都是 1 次探针、0 次模型调用就能定死的事。
- 一个模块「能跑」不等于「跑得对」：v1 看起来在动，其实 200 步里有 80 步在原地循环。判断要靠轨迹数据，不能靠「它没报错」。