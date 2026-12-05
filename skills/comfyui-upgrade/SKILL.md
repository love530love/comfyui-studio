---
name: comfyui-upgrade
description: 本机 ComfyUI「上游源码 zip 覆盖 + 治理补丁 + 依赖对齐」的安全升级流程与铁律。当用户要求"升级 ComfyUI""更新源码/依赖""重打补丁""回滚版本""更新后启动并看日志有无异常"，或需要在几百个插件与上千个 pip 包共存的环境里判断一次改动是否安全时使用。
---

# ComfyUI 安全升级（源码覆盖型部署）

## 先判断适不适用

- **适用**：以「下载上游 Source zip → 覆盖核心目录」方式维护、且根目录带有本机治理补丁（`comfy_kitchen_patcher.py`、`comfyui_post_update.py`、`overlay_core.py`）的 ComfyUI。
- **不适用**：`git clone` 的开发仓（直接 `git fetch` + `checkout`），以及官方便携包。若目标环境没有这些补丁脚本，本技能只取其中的备份/门禁思路，不要照搬脚本名。

如果根目录存在 `UPGRADE_RULES.md`（本机专属铁律、数值、事故记录），**以它为准**；本技能是它的通用骨架。环境参数、日志位置、模型盘的权威手册通常在 `使用.md`。

## 开工前三步（缺一不可，答不出路径就不要继续）

1. `python scripts/setup.py --check`（本插件）确认 `comfyui_dir` 与 `venv_python`；后续所有命令都用**项目 venv 的解释器全路径**，PATH 上的 `python` 很可能是别的发行版（本机是 Anaconda base），打错环境会污染错误的站点目录。
2. 记下当前版本真值：`comfyui_version.py` 内容 + 运行中的 `GET /system_stats` 的 `system.comfyui_version`（**键名不是 `version`**）。git 状态在这个部署形态下没有参考价值——上游停在旧提交、工作树有上千条 modified 属正常。
3. 建备份目录 `<root>/.update_backup/<YYYYMMDD>_pre_v<新版本>/`，放入：① 上游 zip（记录 sha256 与 tag commit）；② 旧核心源码副本（`comfy comfy_api comfy_api_nodes comfy_extras comfy_execution app api_server utils nodes.py main.py execution.py server.py folder_paths.py requirements.txt`）；③ `pip freeze` 快照（本仓惯例文件名 `requirements<YYYYMMDD>.txt`）。**同时把旧的 `*.comfy_kitchen_backup` / `*.post_update_backup` 挪进 `stale_backups/`**，否则补丁脚本看到同名备份会 `[SKIP] Backup exists`，新版本拿不到自己的回滚点。

## 铁律

| # | 红线 | 为什么 |
|---|------|--------|
| R1 | 禁止 `git checkout` / `restore` / `reset --hard` / `clean` / `stash` | 工作树的"脏"就是本部署的正常形态，一条命令抹掉插件+补丁且无二次确认 |
| R2 | 补丁备份禁止跨版本 `--restore` | 备份属旧版本，灌回等于把旧代码塞进新环境 |
| R3 | 已存在的包绝不重装、不升级、不降级；新装的包用 `--no-deps` | 上千个包处于脆弱平衡，一次"顺手升级"就能踩塌依赖链 |
| R4 | `pip install -r` 前必须先 `--dry-run`，计划里出现卸载或动 `torch*/numpy/av/scipy/transformers` 立即停手 | 这是唯一能在动手前看见破坏面的机会 |
| R5 | 视频解码库等被插件依赖的包按本机钉死版本，不跟上游开区间 | 上游 `requirements.txt` 常写 `av>=17.1.0`，裸装会跳大版本影响读帧 |
| R6 | 升级期间禁用看门狗；杀进程只按精确 PID，禁止 `taskkill /T` | 看门狗会用半成品代码把服务立刻拉起；`/T` 会连坐插件子进程树或留下占端口的孤儿 |
| R7 | 手写规则不要只放 `AGENTS.md` | 它在上游 zip 里，每次覆盖都被替换；指针须由第 5 步自动补回 |
| R8 | 不点 Manager 的「Nodes requiring reinstallation → 重装」 | 等价于放弃 R3 |
| R9 | 结论必须带证据坐标（可复跑命令或文件路径），推测要标注 | 否则下一个 agent 只能靠猜 |
| R10 | 花钱、花额度、下载权重、装新依赖，逐次问用户 | 验收只用本地服务 |
| R11 | 不外发：不上传日志、不发布、不代操作网站、凭据不进命令/脚本/日志 | — |
| R12 | 每个门禁都要能回滚 | 缺 §开工前 三件套就先补 |

## 六步流程

1. **停看门狗、停服务**：`Disable-ScheduledTask`（Windows 计划任务）→ 用 `netstat -ano -p tcp` 找监听 PID（`Get-NetTCPConnection` 在某些机器上会挂起）→ 按 PID `taskkill` → 确认端口已空。
2. **覆盖核心源码**：`python skills/comfyui-upgrade/scripts/overlay_core.py --zip <zip> --root <root> --dry-run` 先看，再去掉 `--dry-run` 实跑。判据：`[VERSION]` 是新版本、`[CHECK] custom_nodes before == after`、`comfyui_version.py` 一致。**覆盖只替换、不删除**：上游已删的模块会留在 `comfy_api_nodes/` 里被逐个 import，启动时报 `cannot import name ...`，要按 ImportError 清残留。
3. **对齐依赖**：先 `pip install --dry-run -r requirements.txt`（以及插件管理器要求的那份），计划干净再实跑；被 R5 钉死的包手工固定版本。装完若 `comfy-kitchen` 换了版本，**必须重做第 4 步**。
4. **重打后端解锁补丁**：`python comfy_kitchen_patcher.py`。判据：`quant_ops` / `registry` / `cuda/__init__.py` 三处 OK，日志里后端 `available: True, disabled: False`。脚本自带 venv 守卫（解释器不是项目 venv 直接 exit 2），不要绕。
5. **重打 main.py 治理补丁**：`python comfyui_post_update.py`。判据：Summary 各行 OK，**且包含 AGENTS.md 指针那一行**（见 R7）。**不要加 `--auto-pip`**，它会绕过 R3/R4。
6. **启动验证**：按门禁跑，光看启动日志不够，要出图。

## 门禁（G1–G8）

| # | 门禁 | 怎么验 | 通过标准 |
|---|------|--------|----------|
| G1 | 版本真值 | `GET /system_stats` → `system.comfyui_version` | = 目标版本 |
| G2 | 后端解锁 | 日志 `Found comfy_kitchen backend ...` | eager/triton + 本机对应的加速后端（cuda/hip/…）全 available、未 disabled；不属于本卡的后端 `available: False` 是正常，不是门禁失败 |
| G3 | 启动参数生效 | 日志回显 Flash Attention / DynamicVRAM / aimdo | 三条都在 |
| G4 | 插件全加载 | 日志 `所有插件加载成功` 且 `IMPORT FAILED` 计数 0 | 计数以升级前后差为准，不看绝对值 |
| G5 | 零硬错误 | 原始 `.err.log`：Traceback 计数、ERROR 计数与样本 | 新 Traceback = 事故（硬失败）；ERROR 行只有能对上「已知无害警告表」才可放行，否则逐条归类后再接受 |
| G6 | 归一化日志 diff | 与旧版同机日志比对（压平时间戳/ANSI/数字/UUID/指针） | 每条新增都能归类；未解释的新 Traceback = 事故 |
| G7 | 最小工作流出图 | 本机已验证的最小文生图（如 1024²、固定 seed） | 出图成功、无黑图/NaN；跨重启像素一致更佳 |
| G8 | 看门狗恢复 | `Get-ScheduledTask` | 已 Enable 且 `Status=Ready` |

用 `python skills/comfyui-upgrade/scripts/upgrade_gates.py --root <root> --expected-version <v> --log <new.err.log> [--baseline-log <old.err.log>] [--stats-file <saved json 或 http://host:port/system_stats>] [--old-req <before.txt> --new-req <after.txt>] [--kitchen-dir <site-packages/comfy_kitchen>] --json <report.json>` 一次算完 G1/G1b/G2/G3/G4/G5/G6/P1–P3 与依赖审计 D5（只读，退出码 0 全过 / 20 有 FAIL / 30 缺输入）。依赖审计叫 D5 而不是 G7，因为 G7 是真出图、脚本不跑工作流；`--kitchen-dir` 指已安装的 `comfy_kitchen` 包，`comfy/quant_ops.py` 由 `--root` 拼出来。

两个降级开关只代表「人已核实」，理由都会写进报告，不是让门禁闭嘴：`--allow-change <包>` 记用户逐次批准的冻结栈版本移动（**移除没有豁免**，一律 FAIL）；`--classify "<needle>=<reason>"` 把某个 Traceback 块标为既有问题，理由必须来自旧日志或进程表的证据。G7 出图与 G8 看门狗状态脚本查不了，别把它当已验证。

## 判停清单（命中任何一条：停手，报告现状 + 三件套路径）

1. pip 计划要卸载或降级任何已存在的包（R3/R4）。
2. `torch / torchvision / torchaudio / numpy / cudnn` 的版本或 dist-info 时间戳变了。
3. 上游只有 tag 没有 Release 对象、zip sha256 与记录不符、下载体积异常。
4. 任一补丁脚本出现 `FAIL` / `[WARN] Regex did not match` / `[WARN] Target string not found`。
5. 归一化 diff 里有无法归类的新 Traceback，或 `IMPORT FAILED > 0`。
6. 生成出现黑图/NaN/显存 OOM/TDR 迹象。
7. 需要新装依赖、重装插件、点 Manager 的修复按钮。
8. 需要花钱/额度/下载模型，或任何外发动作。
9. 看门狗回不到 `Ready`，或端口归属判不清。
10. 你不确定自己在第几步、备份在哪。

## 回滚（按事故类型选最小动作）

| 事故 | 最小回滚 | 验证 |
|------|----------|------|
| 覆盖后启动 ImportError | 用 `.update_backup/.../core_v<旧>/` 覆盖回同名条目，`comfyui_version.py` 一并回 | G1 回到旧版本 |
| 补丁打坏 | 用**本次**生成的 `*.comfy_kitchen_backup` / `*.post_update_backup` 覆盖回（同目录） | 日志后端状态恢复 |
| 依赖被动了 | 只对 diff 里实际变化的包逐个 `pip install --no-deps <包>==<旧>`，禁止整环境回滚 | 重跑依赖 diff 应为空 |
| 插件被 Manager 换了构建 | 停服务 → 单包恢复 → 重跑最小工作流 | G4 + G7 |
| 端口归属混乱 | 按 PID 杀孤儿（禁止 `/T`）→ 起服务 → 确认进程链重建 | 两个端口各只有一个监听 |
| 全盘失败 | 保留现场（不清工作树、不删日志），把三件套路径 + diff 输出交给用户裁决 | — |

回滚后必须重跑 G1/G4/G5/G7 才算恢复完成。

## 收尾（每次升级后 15 分钟内）

启用看门狗并核对 `Status=Ready` → 确认 `AGENTS.md` 顶部指针还在 → 更新环境手册的版本表与「已知无害警告」→ 把本次实战写进 `UPGRADE_RULES.md` 的复盘节（**保留自己造成的事故条目**，那对后续 agent 最有价值）→ 落 `pip freeze` 快照 → 向用户汇报：版本、门禁逐项结果、新增异常及归类、耗时、备份路径、未决项。

细节见 `references/iron-rules.md`（铁律展开、依赖链共存、插件管理器启动期自修复）与 `references/retrospective-v0.47.3.md`（一次真实升级的异常归类与踩坑）。
