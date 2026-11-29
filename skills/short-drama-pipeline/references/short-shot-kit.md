# 短镜头成套、断点续做与后期文字（short_shot_kit.py）

`short_shot_kit.py` 把"短镜头契约 → 尾帧接力 → 文字后期 → 机检 → 节奏审计"做成五个可独立执行的子命令。设计前提：生成模型对长镜头和多元素一致性不可靠，所以成片由 3–5 秒的短镜头拼装，一致性靠契约与接力锁住，界面/标签/屏幕文字一律不进生成画面、后期确定性合成。

脚本依赖 `comfyui-studio` 技能脚本目录已有的 `check_continuity.py`（复用其 `Checker` 与报告结构），只读项目文件，写 `09_logs/` 与 `01_series/continuity/handoff/`。

```bash
PY=<comfyui>/.venv/Scripts/python.exe
KIT=<comfyui-studio>/skills/short-drama-pipeline/scripts/short_shot_kit.py
```

## 1. manifest：短镜头清单与跨集比对

```bash
$PY $KIT manifest --project <project> --episode 1 \
  --json <project>/09_logs/short_shot_manifest_ep01.json
$PY $KIT manifest --project <project> --episode 2 \
  --prev <project>/09_logs/short_shot_manifest_ep01.json
```

每个镜头输出一条清单项：

| 字段 | 含义 |
| --- | --- |
| `shot_id` / `start` / `duration` | 与分镜表一致；`duration` 必须等于 `end - start` |
| `state_in` / `state_out` / `state_delta` | 由 `Checker.effective_state` 解析出的逐角色状态；`state_delta` 为空表示本镜不改变任何状态 |
| `transition` / `chain_from` | 转场类型与接力来源镜 |
| `video` | 解析后的视频文件绝对路径（存在性单独报告） |
| `refs` | 本镜引用的道具/资产 |
| `acceptance` | 本镜验收要点原文 |

顶层附 `asset_report`：`contracts.asset_locks` 中每个资产文件的路径与 sha256、被哪些镜引用、文件是否为符号链接。加 `--prev` 时逐镜比较上一集清单的 `state_out` 与资产哈希，输出：

- `state_mismatch`：上一集 `state_out` 与本集首镜 `state_in` 不一致（允许 `time_jump` + `motivated_by` 解释）；
- `asset_drift`：同一资产路径 sha256 变化（换文件即漂移）；
- `missing_state`：上一集未声明状态，无法继承（legacy 集常见）。

退出码：0 无 error，1 有 error（时长不闭合、状态非法、资产缺失/漂移），2 文件/配置错误。

## 2. handoff：尾帧接力与断点续做

```bash
$PY $KIT handoff --project <project> --episode 1
```

- 自动取 `07_exports/` 下最新 `epNN_v*.mp4`（排除 `_ai`），用 `ffmpeg -sseof -0.1 -frames:v 1` 抽尾帧，存 `01_series/continuity/handoff/epNN_tail.png`，记录 sha256、时长、`end_state`、资产哈希到 `epNN_handoff.json`。
- 检查下一集首镜 `state_in` 是否与尾帧状态一致；跨时间/地点允许 `time_jump`，但必须有 `motivated_by`。
- 断点续做：停在哪一集，就从该集 handoff 的尾帧与 `end_state` 起跑下一集；不需要重放全剧。

尾帧接力用于同场景连续镜头；换场景/时间跳跃必须重新起关键帧，不得直接拿尾帧糊弄。

## 3. text：确定性文字合成（标签/号码/屏幕）

生成画面里禁止出现可读文字（prompt 写 `no readable text`），文字全部走后期透明 PNG。层定义 YAML：

```yaml
layers:
  - image: 09_logs/text/cup37.png      # RGBA，透明底
    start: 0.15                          # 镜头内相对秒
    end: 2.0
    quad: [[63,810],[136,812],[137,876],[63,874]]   # 画面像素四角 TL,TR,BR,BL
  - image: 09_logs/text/cup37.png
    start: 2.0                           # 镜头拉远后第二片四边形
    end: 3.85
    quad: [[75,790],[145,793],[146,855],[75,852]]
```

```bash
$PY $KIT text --project <project> --episode 2 \
  --timeline <timeline.json> --base <clip.mp4> --layers <layers.yaml> \
  --out <out.mp4> --work <workdir> [--crf 18]
```

- `timeline.json` 需要 `fps`、`width`、`height`、`total`、`shots[]`；层时间默认按镜头相对时间，写 `absolute: true` 可直接给全片绝对时间。
- 每层用 `cv2.getPerspectiveTransform` + `warpPerspective` 贴到四边形，2 倍超采样后 `INTER_AREA` 缩回；alpha 与 `opacity` 相乘。
- 单次 ffmpeg：所有层作为静态输入，`overlay=0:0:format=auto:enable='between(t,a,b)'`，音频 `-c:a copy`。
- **时长护栏**：`-loop 1 -i png` 是无限输入，必须给输出 `-t <底片时长>`；脚本构建后回读输出时长，偏差 > 0.2 s 判失败（退出码 1）。没有护栏的写法会让 ffmpeg 无限编码。
- 慢速运镜用分段四边形近似；段落交界处留 0.05 s 以上的重叠可掩盖跳变。四角顺序固定 TL→TR→BR→BL。

## 4. qc：模板匹配与空标检测

```yaml
times: [8.0, 37.5, 52.5]
template:
  image: 09_logs/qc/helm_bunny.png
  region: [0, 0, 768, 1344]
  min_score: 0.5
  scales: [1.0, 0.8, 0.6, 0.5]
blank:
  - name: cup37_label
    box: [470, 785, 95, 85]
    max_edge: 0.02
```

```bash
$PY $KIT qc --clip <file.mp4> --spec <spec.yaml> --json <out.json>
```

- `template`：多尺度 `TM_CCOEFF_NORMED`，超过 `min_score` 报 PASS 并记最优尺度/位置；用于"该出现的贴纸/号码是否在"。
- `blank`：区域内 Canny 边缘密度 ≤ `max_edge` 判"空白"；用于"标签是否仍然空白"。
- 两者都是弱证据：纹理相近的图案会误报（虚线头盔被认成兔子贴纸，0.60–0.71），极小号码在小尺度上也能过阈值。阈值必须用已知好/坏帧校准，报告只作筛查，签字仍靠人。

## 5. pace：节奏审计

```bash
$PY $KIT pace --project <project> --episode 2 --json <project>/09_logs/ep02_timeline_pace.json
```

从 timeline 读镜头与叠层，找五类问题：

| 类型 | 判定 |
| --- | --- |
| `long_static` | 静帧且机位无运镜词，超过 `static_cap`（默认 3.0 s） |
| `long_shot` | 单镜超过 `shot_cap`（默认 5.0 s） |
| `beat_missing` | 分镜缺 `beat` 字段 |
| `still_run` | 连续静帧总长超过 `run_cap`（默认 6.0 s） |
| `hook_gap` | 前 `hook_window`（默认 3 s）内既无叠层也无运动镜头/运镜 |

运动词表：`推近/横移/跟拍/俯拍/pan/push/track/tilt/dolly/handheld`；镜头有 `video` 文件也算运动。报告给出每个 `long_static` 的建议裁切量（裁到 `static_cap`）与全片 `trimmed_total`。节奏是审美问题，报告只给数字，最终由剪辑决定。

## 已知限制

- 四边形是手标校准，镜头有滚转/透视大变化时需要更多分段或引入跟踪；没有自动跟踪。
- 模板匹配/边缘密度不能替代 OCR；需要读字的场景必须后期合成，不能靠生成。
- 极窄视角的屏幕（如近乎侧对的手机屏）无法用四边形稳定贴字，应重拍/改构图，而不是硬合成。
- `handoff` 取最新导出件；同一集有多个候选时先确认 `07_exports/` 命名顺序（`_ai` 合规件被排除）。