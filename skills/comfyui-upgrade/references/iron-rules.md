# 铁律展开：为什么这些红线存在

本文件是 `SKILL.md` 的展开层，讲清每条红线背后的机制，便于在遇到"规则没覆盖到"的情形时仍能推出正确判断。数值（端口、模型盘、插件计数）属于机器专属，写在该机器的 `UPGRADE_RULES.md` / 环境手册里，不在这里。

## 一、先确立部署形态，再谈流程

升级前必须能回答下面每一条，并给出证据坐标。答不出来，说明你在猜，而猜错方向的代价是整条生产线停摆：

| 要问的问题 | 为什么要问 |
|------------|------------|
| 核心源码是怎么进来的（git 工作树 / 上游 Source zip 覆盖 / 便携包）？ | 决定"更新"到底是 `git pull` 还是「覆盖 + 重打补丁」，也决定 git 命令是否危险 |
| 版本真值从哪读？ | 只认 `comfyui_version.py` 与运行中的 `/system_stats`（键名 `system.comfyui_version`）。git tag / `git describe` 在覆盖型部署里是误导 |
| 用的是哪个解释器？PATH 上的 `python` 是不是同一个？ | 很多机器 PATH 首位是另一个发行版（conda base 等）。命令必须写 venv 解释器全路径 |
| 有没有自动重启机制（计划任务 / systemd / supervisor）？ | 有就必须先停：否则你在中途停服，它会用半成品代码把服务立刻拉起，制造"升级后必崩"的假象 |
| 真值日志在哪一份？ | 覆盖型部署常留着上一次的旧日志文件；`comfyui.log` 一类名字很容易读到陈旧内容。原始流（stdout/stderr 重定向）与结构化日志通常分开，**插件管理器的 pip 修复、端口冲突只出现在原始流里** |
| 模型盘有几处？ | 只扫默认盘的模型列表会得出"模型丢了"的错误结论 |
| 插件数量与停用目录？ | 兼容性风险主要来自插件而不是核心。门禁用"升级前后计数一致"，不用绝对值；停用目录属保护范围，别为了"让插件全加载"把停用包搬回来 |

## 二、覆盖只替换，不删除

上游 Source zip 里没有的文件，本机不会被删。后果：

- 上游已删除的模块（典型是 API provider 节点）留在 `comfy_api_nodes/` 下，而 `nodes.py` 的插件加载会逐个 import 该目录，启动即报 `cannot import name '<某函数>'`。这类报错**不是新代码坏了**，是残留旧文件在引用新代码里已删的符号。做法：按 ImportError 精确清理残留文件，没报错的旧文件也要抽查 import；删除前先确认它不在本机自研清单里。
- zip 里带有占位资产与示例插件文件（`custom_nodes/*.py`、`input/example.png`、`models/**/put_*_here`）。**不要整包解压覆盖**，否则往插件目录和资产目录塞东西。`overlay_core.py` 的保护清单就是为此存在，并会在写完前后对比 `custom_nodes` 条目数，不一致直接 exit 1。
- 用 `git status --porcelain` 只做一件事：确认没有计划外的删除（`D`）行。覆盖本身不产生删除。

## 三、依赖链共存（上千个包怎么不被踩塌）

1. **前后 `pip freeze` 快照 diff 是唯一可靠审计**：比对「变更 / 新增 / 移除」，逐条归因到「上游 requirements 变化 / 管理器传递依赖 / 用户明确批准」。归不了因 → 停手报告。`upgrade_gates.py` 的 D5 就是这个 diff：冻结栈版本移动必须由用户逐次批准并用 `--allow-change <包>` 写进报告，否则 FAIL；任何包被移除一律 FAIL。
2. **查某个新包是谁带进来的**：在 site-packages 里 grep `Requires-Dist: <包名>` 的 `*.dist-info/METADATA`。
3. **CUDA 栈冻结判定**：除了版本号，还要看 `torch*.dist-info` 目录的时间戳。版本没变但时间戳变了，说明被重装过 —— 按事故处理。
4. **插件侧 requirements 永不批量执行**：核实官方源 → 删掉全部版本限定 → 只对真正缺失的包 `--no-deps` 单装 → 装前快照 → 装后最小工作流验证。
5. **已知长期共存冲突不要"顺手修"**：例如音频/实时通信库声明的旧版解码库约束与实际钉死版本矛盾、某转写库缺可选后端。它们在日志里有稳定表现，属既有状态；修它们需要用户单独批准。
6. **pip 源健康检查**：`pip config debug` 里若残留某个专用镜像源（NVIDIA NGC 一类），每次安装都会刷 SSL EOF 再缓慢重试。先清理配置再对齐依赖。
7. **依赖审计表带许可列**：D5 的 diff 逐包归因时同时记许可证，**含传递依赖**——一个 MIT 顶层包可以拖进 MPL-2.0（文件级 copyleft）或 NC 部件（X 批 48 实测：`ssam` MIT 但运行期依赖 `mediabunny` MPL-2.0；`three` MIT 却由非商用的演示仓引入）。判「整仓许可」与「逐部件许可」要分开写，前者不能覆盖后者。因许可排除资产时，理由写进承载该排除的 `.gitignore`/requirements 注释或台账条目，让下一个 agent 在盘上就能看见，而不是在聊天记录里。

## 四、插件管理器的启动期 pip 自修复（最容易被误判成"升级把环境弄坏了"）

新版 ComfyUI-Manager 在每次启动时会跑一次 `fix_broken()`：清理游离的 `comfy` 包、回滚 torch 版本、**对齐 opencv 四件套版本**、补装缺失前端资源。时机在**服务已经监听之后**，于是：

- 对已加载的 `cv2.pyd` 做替换会撞文件锁，原始流里留下 `Could not restore ... cv2.pyd`、`OSError: [WinError 5] 拒绝访问`、`Failed to restore opencv`、pip exit 1。
- 若放任它完成，cv2 会被换成 headless 构建，**丢掉 `imshow`**，依赖窗口显示的插件随之失效。
- 正确处置：用管理器官方豁免文件（`user/__manager/pip_auto_fix.list`）写一行让 opencv 对齐检查命中跳过条件，保住带 highgui 的 contrib 构建。⚠️ **该文件只能放有效依赖行**：它的解析器对注释行/空行返回 `None`，会让管理器自己抛异常。
- 若确实想让管理器对齐 opencv：先停服务再启一次，并预期 cv2 变 headless。
- 判定归属要靠基线：与升级前同机日志做归一化 diff。这类错误出现在管理器大版本跳变之后，与核心升级无关 —— 把它写进核心升级的失败记录会让下一个 agent 找错方向。

## 五、归一化日志 diff

原始启动日志里几百行是时间戳、进度条、UUID、指针与随机数字。先压平再比对，才能一眼看出真异常：

```python
import re
def norm(path):
    out = set()
    for ln in open(path, encoding="utf-8", errors="replace"):
        s = re.sub(r"\x1b\[[0-9;]*m", "", ln)          # ANSI
        s = re.sub(r"\[20\d\d-\d\d-\d\d [\d:.]+\]", "", s)  # 时间戳
        s = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{20,}", "UUID", s)
        s = re.sub(r"0x[0-9a-f]+", "PTR", s, flags=re.I)
        s = re.sub(r"\d+(\.\d+)*", "N", s)
        s = s.strip()[:160]
        if s:
            out.add(s)
    return out

a, b = norm("baseline.log"), norm("current.log")
for ln in sorted(b - a): print("NEW +", ln)
for ln in sorted(a - b): print("GONE-", ln)
```

分类口径：`新增且无害`（新版例行日志、能力探测提示）、`消失`（旧版的偶发网络错误、陈旧残留告警）、`既有`（升级前后都有，属稳定状态）、`事故`（新出现的 Traceback / IMPORT FAILED / OOM）。只有最后一类需要动手。

## 六、上游产物获取

补丁版发布常常**只有 tag、没有 Release 对象**（`gh api .../releases/tags/vX.Y.Z` 返回 404）。此时改用源码归档地址 `https://codeload.github.com/Comfy-Org/ComfyUI/zip/refs/tags/v<版本>`，下载后记录 **zip 的 sha256 与 tag commit**，作为"覆盖内容确实是你以为的那一版"的证据。

## 七、启动与验证的小坑（跨机器通用）

- 起服务前设 `PYTHONIOENCODING=utf-8`（或 `PYTHONUTF8=1`）：某些插件的中文 print 会在 cp1252 下抛异常并打崩 `main.py`。
- 静默拉起要用隐藏窗口而不是最小化：最小化会在任务栏留按钮，且被"用户随手关掉窗口"牵连。
- 打印中文模型名同样需要先设 UTF-8，否则编码层崩溃看起来像服务故障。
- 服务端模型可见性要用 `GET /object_info/UNETLoader` 这类接口确认，而不是只扫默认盘的模型列表。
- Windows 上判断进程生死不要信 `Get-ExitCodeProcess` 之外的间接信号；`tasklist` 在某些 shell（MSYS）里会静默返回空，属假阴性，改用 PowerShell `Get-Process`。
