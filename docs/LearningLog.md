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

## 2026-11-11 · 从「找树砍树」到「合成木镐」

> 本节所有 Docker 运行均由 **[AI] 在工具里代跑**，我 `[我]` 负责决策与审阅。

### Goals

把 agent 从「只会拿原木」推进到「拿到木镐」，也就是第一次真正往科技树里走，而不是继续打磨找树成功率。

### Where I place / what I name

新建 `agent/exp-craft/` 作为副本，`agent/exp-nav-v1/`（v2.9）原样保留做对照。两份架构文档一起放 `docs/`：`agent逻辑架构与漏洞清单.md` 看零件与逐行缺陷，`agent技能架构与开发路线.md` 看技能与路线。

### What I learned

- **按「技能」切模块，比按「零件」切更能指导写代码。** 一开始把 903 行切成 M1–M9（配置 / 主循环 / 感知 / 定位 / 预算 …）用来查 bug 很好用，但写下一步该做什么时完全帮不上；换成「行动 / 找树 / 靠近 / 砍树 / 合成 / 设备 / 放置 / 挖矿 / 规划」一列，缺什么立刻看得出来：12 个技能里 6 个根本不存在。
- **练习场景的口径决定了你的结论有没有效。** 一直用自建场景（goal 只有 `log`、500 步、全 `tutorial`），而官方早就给了三档（木制 1500 步 / 石器 6000 步 / `iron-age` 计分且无步数上限）。口径差 5 倍，等于用测验卷的难度去准备期末考试 —— 而且它还掩盖了一个致命 bug：agent 拿到第 1 个原木就会 `done` 然后永远 NOOP。
- **环境给的「高层提示」不能当判据。** `craftable` 说空列表但背包里有 2 个原木；`nearby_tools.table` 说 false 但工作台就在眼前 0.68 米（准心都打到 `crafting_table` 了）。两个字段都骗过我，都是靠「背包事实」才纠正过来。
- **准心是确定性传感器，图像是概率性传感器。** 图像能让模型认出「大树」这种大目标，但让它认洞口、认裸露矿石这种小目标低对比的东西会系统性漏检 —— 我把一张肉眼明显有灰色石块的图交给视觉模型，它答「没有石头」。
- **token 不计分、也不计环境步。** 所以「多问模型」在效率分上是免费的。这次把复核周期从 30 步压到 8 步、调用上限从 8 提到 40，就是纯粹拿钱换成功率。
- **无限循环有两种长相**：一种会疯狂打日志（每步两行），一种**完全静默**（只在某个分支里 `return FORWARD`，没有任何计数器）。后者更可怕，因为日志看起来「正常结束」。

### Issues & Fixes

| 症状 | 真因 | 解法 |
|---|---|---|
| 拿到第 1 个原木后每步两行死循环 | 跳回 S0，但准心仍指着树干 → 立刻被 `LOCK→S2→S3` 弹回 | 不够 3 个就**继续砍同一棵树**，不跳回 S0 |
| 最后 200+ 步全 `FORWARD` 且无日志 | S2/S3「看得见够不到」分支无超时；S2 的 60 步上限又写在瞄准分支之后，永远走不到 | 把超时移到分支最前面；给 S3 走路分支也加计数 |
| 砍完树后 900+ 步无日志 | `PICK` 只在距离 ≤1.2 m 才计时，够不到就无限游走 | 加总步数上限 + 用「原木数量是否增加」判断是否捡到 |
| 工作台放下后木镐一直做不出 | 埋头 50° 时准心先撞上贴身的树干，工作台被架在树干侧面 | 放置前禁止用 `wood` / `leaves` 当依附面，先右转 90° |
| `craftable` 空列表导致静默空等 | 完全依赖环境字段判断能否合成 | 改成按库存自己推配方，动作交给环境校验 |
| `nearby_tools.table` 恒 false | 字段与实际不符 | 用「物品从背包消失」当放置成功判据 |
| 包内只有 `agent.py` 时 `runtime_error` | 官方要求 `agent.py` 与 `config.json` 同时在 ZIP 根 | 打包时两个都带上（`agent_config.py:43`） |

### Takeaways

- **先把「量什么」定对，再谈优化。** 找树成功率 2/3 → 3/3 只影响效率分里很小一块；加一个合成技能直接从 1/11 走到 5/11。方向错了，努力越多越亏。
- **「没报错」和「在推进」是两件事。** 这一轮 5 个 bug 里有 3 个的表现都是「程序没崩、日志安静、但步数在烧」。判据只能是「背包 / 目标有没有前进」，不能是「进程还活着」。
- **能自己算的就不要问环境。** 环境字段是别人给的方便接口，会过期、会有 bug、会和实际状态不一致；而背包内容、坐标、准心读数这些是硬事实。
- **每个探针都该自带确定性标注。** 取景探针只存了图、没存同一时刻的准心读数，结果看图猜方块名猜了半天 —— 下次一定把 `crosshair_hit` 一起落盘。

## 2026-11-11 续 · 感知与任务的边界

### What I learned

- **感知不能自己触发动作。** 我把"看到前方一格台阶"直接变成"去跳"，结果下矿流程被劫持，绕了几轮才想明白：台阶是事实，跳不跳由当前任务决定。感知层只输出事实，这点写错一次就要重来。
- **固定角度是偷懒，坐标反算才是对的。** 挖矿一度写死"低头 75°"，斜坡上准心飞到 3~4 米外、超出可挖距离，方块永远打不掉。改成"由目标格坐标反算 yaw/pitch + 核对 `traced_block` 是否命中"之后，第一层立刻对了。
- **目标格的层数不能假设。** 用 `floor(y)−1` 推"相邻同层那格"，在起伏地形上会算到空气里，准心越过去打远处坡面。要么用扫描命中的实际方块，要么先等落地再算。
- **"人不能站在将被挖掉的方块上"是一条硬约束。** 两条互斥的要求（要往下挖 / 又不能挖自己脚下）只能靠"两格宽 + 交替挖"来同时满足。

### Issues & Fixes

| 症状 | 真因 | 解法 |
|---|---|---|
| 下矿时自动跳台阶、自动转身 | 感知层越权触发动作 | 把跳/绕行从 DIG 主路径移除 |
| 准心打 3~4 米外、方块挖不掉 | 用固定俯仰角 | 改为坐标反算 + 核对命中 |
| 井底放工作台连试 232 次失败 | 1 格竖井、人占唯一空格 | 两格宽 + 交替挖（待完成） |
| 日志静默空转、看不出卡哪 | 关键分支不打日志 | 每步心跳 + 关键分支都打日志 |

### Takeaways

- 改方案前先问：这次的改动是不是又绕开了用户指定的做法。
- 一个"能跑"的状态机可能在某条分支上静默 500 步 —— 判据只能是"目标有没有前进"。

## 2026-11-11 晚 · 第三种下矿法、工作台事务与「环境为什么认不到工作台」

> 本节 Docker 均由 **[AI] 代跑**；方案与决策由 [我] 定。

### Goals

把「两格宽竖井 + 井底放工作台」这条被卡住的路走通，直到石镐与熔炉。

### What I learned

- **换一种下矿法 = 换一套站位前提。** `dig_vertical`（1 格竖井）低头挖自己脚下、挖掉就掉，**根本不需要站位**；新的两格交界法要求「一轴落在方块边界、另一轴落在格中心」，林地地形一挡就永远对不齐（实测残差死死停在 `+0.30`）。新模块引入新前提时，先问「这个前提在真实地形里靠什么满足」，再写代码。
- **「环境不认工作台」不是放置错，是眼睛没看它。** 读镜像内 Malmo 源码 `NearbyCraftCommandsImplementation.hasNearbyCraftingTable()` 才知道：它要求**距离 ≤5 格**（头部到方块中心）**且在视野内**（水平 ±35°、垂直 ±21.9°）。把实测数据代进去：人头 y=59.6、工作台中心 (−5.5, 59.5, 265.5)，需要俯仰 **4.8°**，而当时 `pitch=45°` → 垂直偏差 **40° > 21.9°** → 判 false。
- **判据链条要一路查到最底层。** `craftable` ← `masks.craft_smelt` ← `craft_smelt_mask[3x3位] &= nearby_tools.table` ← Malmo 的 `nearby_crafting_table`。只看 `craftable` 会误以为是「配方不对」，其实源头是「视线角度不对」。
- **「物品从背包消失」只能证明方块放出去了，不能证明环境认它可用。** 这两件事本轮各自骗过我一次。
- **木镐也是 3×3 配方**（3 木板 + 2 木棍），不是 2×2。漏了这条就变成「不放工作台硬合木镐」，`craft[219]` 连发几十次全失败。
- **格子推导用 `floor`，不要用 `round`。** 人在 −5.31 时 `round` 给 −5，但他实际在 −6 格，之后所有平移目标都错 0.8 格 —— 表现是「残差 0.80 永远不动」。
- **零成本自检台（假世界）比真机高效得多。** 假世界（平地+射线+支撑判定）几秒钟跑一局，本轮 10 个坑里 6 个是它先抓出来的；真机一局要 4~5 分钟，而且有 60% 概率抽不到能走到目标阶段的局面。
- **模型需要「上一次动作的结果」才有反馈闭环。** 脱困交给 API 后，模型连续 5 次都选「挖方块」，因为它不知道上次没用；把「水平/垂直位移、方块还在不在」喂回去，下一轮它就换动作了。
- **给模型的应该是事实，不是结论。** 喂 `moved=0.0` / `block_gone=false`，而不是替它判断「这条路走不通」。

### Issues & Fixes

| 症状 | 真因 | 解法 |
|---|---|---|
| 挖两格人却不下降 | 两轴都落在方块边界 → 碰撞箱跨 **4 格**，要挖 4 格才掉 | 交界轴取 0.0、另一轴取 0.5，恰好 2 格宽 |
| 对齐残差来回震荡 | 平移方向判据写成 `gap > 0`（应为 `gap < 0`） | 方向 = **−gap** |
| 落层后朝向偏 90°，井里乱平移 | 横/前轴按**当前**朝向算，转过身后判反 | 轴线一律按 `pair_base_yaw`，每层摆回基准朝向 |
| 邻列挖到第三列 | 固定 `turn(+90°)`，那侧不是人跨的另一列 | 由跨列几何反算目标朝向 |
| 邻列只打掉挡路的草就收工 | 抬头扫到的同层侧壁/草被当成目标 | 命中格 y 高于本层 → 先打掉再重扫；低于 → 本层已通 |
| 井里放工作台永远「对不准」 | `a` 用 `round` 推错格；`b` 同层坐标用了当前 y | `a` 改 `floor`；`b` 固定 `tbl_floor_y+1` |
| `craft[207]` 连发到步数耗尽 | `nearby_tools.table=false` → 3×3 位全被清空 | 合成前用 `aim_at` 把准心摆到工作台（不计失败次数） |
| 一局 61% 步数是原地转身 | 脱困只会「右转 30°」，转完仍贴着墙 | 脱困整段交给 API + 反馈上次结果 |
| 挖到 5 个圆石就停 | 复用了旧模块的 `DIG_MAX=500` | 新模块独立上限（1400） |

### Takeaways

- **看一个字段之前，先知道它是怎么算出来的。** 找到判据的源码位置，比在日志里猜十次都快。
- 一个"环境说不行"的现象，优先拆成「位置 / 距离 / 朝向 / 视线」四个可测量的量，逐个代入。
- 新模块上线前先问：它多要求了什么？那些要求在真实地图里一定能满足吗？
- 给模型的上下文里，**事实比结论有用**。

## 2026-11-12 · 铁器档：格号、瞄准，和「别让 AI 自己发挥」

### Goals

- 搞明白「一格方块在坐标里到底占哪一段」，以及为什么挖矿要区分头格 / 脚格 / 地板。
- 把矿道模块从「我以为它会这么做」改成「照口述逐句实现」。

### Where I place

- 铁器档 = 下降到目标深度（y≈52）+ 水平矿道找矿 + 熔炼成锭 + 合成铁镐。

### What I learned

- **`floor` 就是「这个坐标落在哪一格」**：脚底 y=52.0 时，腿占 52 号格、头顶占 53 号格、脚下地板是 51 号格。所以挖矿要挖 **53 和 52**，**51 必须留着当路**。
- **准心只能命中它遇到的第一个方块**。所以「瞄准侧下方 0.5 米那一格」这件事很脆：转视角的最小粒度是 15°，射线很容易先擦到上面那格。
- **格中心有两种等价写法**：坐标小数部分是 `+0.5` 或 `−0.5` 都在格子中间。判据只认其中一个，就会白走整整一格，还会被地形卡死。
- **状态机里的「目标」必须在进入阶段时固定**，不能用当前位置每步重算 —— 否则目标会跟着人往前跑，永远到不了。
- **计时器类兜底要按最慢的真实操作标定**：徒手砍一格木头约 61 步，专注锁却只给 60 步，于是每次都在快砍断时被打断。

### Issues & Fixes

| 现象 | 真因 | 修法 |
|---|---|---|
| 砍树砍到一半就换目标，3500 步 0 原木 | 专注锁 60 / 看门狗 40 都小于徒手砍一格的 61 步 | 专注锁提到 120；攻击中不算空转 |
| 下降时原地打转、y 不降 | 对齐判据只认 frac=+0.5 | 改判「离方块边界 ≥0.30」 |
| 预设石镐却回去合木镐、缺料后回砍树 | 三处「有没有镐」只认木镐 | 统一认木/石/铁 |
| 矿道一直朝前撞墙 | 「到位判断」每步重算前方格，目标随人移动 | 进阶段时固定目标格 |
| 矿道挖到的是地板而不是头格 | 高度算错（把 `floor(py)` 当头格） | 头=+1、脚=0、地板=−1 |
| 矿道里身体卡在侧壁、原地前进 1939 次 | 1 格宽坑道要求身体整块在一列内，而 PAIR 出口的人正跨在边界上 | 顺序！**先挖开那一列两格，再横移进去** |
| 模型调用全超时 / `accounting_error` | 代理进程随工具调用被回收 | 一次实验一个代理，启动后同一次调用内跑完 |

### Takeaways

- **能算清楚的，就不要靠「看着差不多」**：格号、格中心、目标格，全部用坐标写死。
- **兜底逻辑要「会失效」**：看门狗、专注锁这类计时器，阈值必须对着最慢的真实操作标定。
- **删掉的东西往往是踩过的坑**：上一轮把「挡路块先挖」删了，下一轮就在真实地形上卡死。
- **今天最大的教训（原话，一字未改，写在最前面提醒自己）**：
  > **「一定要我一句一句把逻辑跟你说明白，一定不要让你自己发挥去实现。」**

  矿道重写了 3 版，每版都是对方"按自己的理解补齐细节"：第 1 版先横移后挖（人卡在实心方块上，一动没动）、第 2 版把地板当头格（实际在挖地板，核验永远失败）、第 3 版自作主张加"拦路清理"（把没挖的头格当障碍反复挖）。三版全在真机上当场阵亡，累计约 2 小时；第 4 版按我逐句口述写，**一次跑通**（4717 步、49 格、铁矿石 ×2）。
- 所以以后开工的顺序是：**我先把逻辑说到"每一格挖哪、为什么挖它"这个颗粒度，再让对方写**；对方觉得哪里不对，先说、别先改。

---

## 2026-11-17 · 熔炼、放置与「顺序」

### Goals
- 把"挖到 3 块矿"和"做出铁镐"之间那段路走通：熔炼、火把、铁镐。
- 搞清"东西在背包第几格"为什么决定熔炼烧掉什么。

### Where I place
- 熔炼 / 火把 / 放置算法 → `agent/exp-craft/agent.py` 的 ⑧⑨ 段；参数 → `docs/game-reference.md` §19。
- 一次性补丁脚本 → `run/patch_*.py`（可删）。

### What I learned
- **"手持"不是物品待的地方，而是"被选中的那一格"**。背包 36 格编号 0~35，0~8 是快捷栏；"手持"= 当前选中的那一格。`equip` 的效果是「把某件物品和当前选中格**互换**」，所以它能用来改"东西在第几格"。
- **熔炼不是烧真炉子**：环境里是一句瞬时指令，原料和燃料都从**背包**扣，每次 200 tick，产物直接进背包。所以"等 10 秒"既做不到也没必要。
- **放置不是"指哪放哪"**：真实规则是「命中一个方块的某一面 → 新方块贴在那一面的外面」。想放进某格，必须让射线**穿过那格**打到它对面的方块。
- **方块有没有碰撞盒，决定它能不能放进自己脚下**：熔炉/工作台有碰撞盒，会被"目标格有实体"挡掉；火把没有碰撞盒，可以放进自己站的格子。
- **燃料按"格号从小到大、够就停"，而且有余数缓存**：一块 300 tick 的木板烧 1 次（200）后还剩 100，会留给下一次。

### Issues & Fixes
| 症状 | 真因 | 解法 |
|---|---|---|
| 工作台莫名消失 | 它本身可燃 300 tick，熔炼时被当燃料烧了 | 熔炼前把工作台放出去，或只把木板换到最前当燃料 |
| 四个面都算对落点，熔炉却放不下 | 目标格里躺着掉落物（实体） | 先走过去捡了掉落物，再退出来放 |
| "横移对齐"反着走 | 左右横移是相对朝向的；要移动的轴和朝向平行时，横移落到垂直轴 | 改成"先转向、再前进" |
| PAIR 中途退出就再也对不齐 | 人掉进 1 格宽井，横向是墙 | 退出 PAIR 必须在"整轮刚跑完、人还跨在两格中央"的时刻 |

### Takeaways
- **凡是"按坐标推算"的地方，都要用观测里的真实数据核对**（准心实际命中哪格、真实朝向多少度）；差一点点结论就反了。
- **顺序类问题（燃料、背包格）只能用"相对先后"描述**，绝不能用"第几格"——因为石头、泥土这些不可燃物会按捡取先后插进来。
- **同一个坑会以不同面目出现**：先是"放偏"，再是"放不下"，再是"放好了又被烧掉"；根子都是"没按环境的真实机制算"。
