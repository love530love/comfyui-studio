# 现场制片 / 场记 / 交接规范（蒸馏版）

- 依据：`dossier_C_floor.md`（2026-11-29 调研档案，存于研究目录，不入仓；38 条来源，[S#] 见原档）
- 目的：把传统剧组的场记与交接流程映射到本流水线的机器可读字段，补齐"条次层、视线语义、交接包"三块缺口。

## 1. 三条对板主线（片场靠同一个板号对齐）

| 主线 | 产物 | 后期用途 |
| --- | --- | --- |
| 场记 script supervisor | 逐条 take log、lined script、editor's notes、日报 | 选条、连续性、组接 |
| 摄影 camera dept | camera report（按 roll/card 组织） | 匹配、调色、器材追溯 |
| 录音 sound | sound report（按 sound roll） | 同期声、环境声 |

要点：场记的 print/circled 与摄影的 good/NG 是**两份独立记录**，不一致当天查清；数字时代板号 + 时间码双保险（SMPTE ST 12-1，`HH:MM:SS:FF`；24p 不需要 drop-frame）。

## 2. Take log（条次记录）

行业字段：`scene / setup / take / slate / MOS / sound_roll / duration / status / NG reason / lens / T-stop / FPS / filter·ND / shutter / screen direction / eyeline / action notes / dialogue changes / props·wardrobe·hair·makeup / director note`。

状态语义：`NG`（不可用）→ `hold`（可用不理想）→ `print`（推荐采用）→ `circled`（导演点名）。

**生成式流水线的对应**：一条"take"= 同一镜的一次生成（不同 seed / 微调 prompt），take log 挂在 videos manifest 的 shot 维度上：

```json
"ep02_s003": {
  "selected_take": 2,
  "takes": [
    {"take": 1, "seed": 114514, "status": "ng", "ng_reason": "hand_anatomy", "seconds": 4.0, "video_sha256": "…"},
    {"take": 2, "seed": 2513, "status": "print", "ng_reason": null, "seconds": 4.0, "video_sha256": "…"}
  ]
}
```

NG 原因枚举（生成式版，落库统计反哺 prompt/negative）：
`identity_drift | prop_error | wardrobe_state | hand_anatomy | motion | camera_mismatch | text_render | audio | flicker | chain_break | other`

迁移：现有 manifest 每条 shot 单对象，改为 `takes[]` + 顶层 `selected_take` 投影即可平滑过渡。校验规则：`selected_take` 对应条 `status ∈ {print, circled}`。

## 3. 轴线、视线、屏幕方向

- 场记是 180° 轴线责任人，同时管**画外视线**（off-camera eyeline）——观众必须知道角色在看谁/看什么。
- 我方现状：`scenes[].axis: A` + `shots[].axis_side: A`，`check_continuity.py` 已强制翻转需 `motivated_by`。缺"看谁/朝哪边"的语义。

建议字段（shot 层）：

```yaml
- id: ep02_s004
  eyeline: {from: chenmo, to: linxia, on_camera: false}   # to 用角色/道具 id 或 off_screen_left|right
  screen_direction: toward_right   # toward_left|toward_right|toward_camera|away
```

新增校验（不改变现有接口）：① `eyeline.to` 必须是已知 id 或合法画外标记；② 相邻镜 `screen_direction` 无故反转且无 `motivated_by` → 报错（与 axis 翻转校验同构）。

## 4. 场号与板卡

- 锁定剧本后场号冻结：新增场加字母（12 → 12A → 12B），删除场留空号不重排；`12A-3` = 场 12A 第 3 条。字母不是镜号。
- 建议加 `scene_no: "12A"`（对外对齐）与内部 `id`（ep02_s003）解耦；`setup: A|B|C`；`optics: {focal_mm, t_stop, nd, shutter_angle}`（可复现镜头语言）。
- 时间码：接外部剪辑（EDL/OTIO）的前置条件是 `start_timecode` + 统一帧率声明；生成式流程自身不需要 TC。

## 5. 交接包（Turnover）

| 格式 | 用途 | 注意 |
| --- | --- | --- |
| EDL (CMX 3600) | 单轨 cut list，最通用 | 多层/特效/变速会丢 |
| AAF | 给混音，带轨道与电平 | 体积大，NLE 解释有差异 |
| FCP XML | 序列结构 + 标记 | 版本差异大 |
| OTIO (.otio/.otioz) | 开放时间线中间层，一次建模多格式导出 | 需适配器，不是交付终点 |
| ALE | **元数据**（场/镜/条/TC/备注），非时间线 | tab 分隔 CR 换行，易被 Excel 破坏 |

我方 shotlist 已有 `id/duration/keyframe/video/transition`，具备生成 OTIO `Timeline>Track>Clip` 的全部要素，只缺 `start_timecode` 与帧率声明。

色彩交接：ASC CDL = `(i×slope+offset)^power` 逐通道 + 全局 saturation（9+1 个参数）；CCC = 多 CDL 的 XML 集合；LUT 是烘焙查表。交付必须写清"哪个 LUT、哪一版、什么色彩空间下应用"。Burn-in（BITC）烧录位置必须规定。

## 6. VFX handles（核实结论）

**"8 帧"是每侧下限（head 8 + tail 8 = 共 16 帧），不是总数。** 每侧常见区间：简单屏替 8；paint/cleanup 8–12；绿幕 8–16；跟踪/matchmove 12–24；稳定 16–24；变速 ≥24；重 CG 16–32；转场覆盖整个重叠段 + handles。素材不足显式报告缺口：`requested 8 head / 8 tail, delivered 0 head / 8 tail`。

交付校验：序列帧数 = cut 长度 + head + tail（40 帧镜头 + 8/8 → 56 帧，1001 起编号则 1001–1056）。handles 与构图保护（overscan）是两件事。

**我方隐性资产**：H3 生成 `frames:124`（24fps ≈5.17s）、`trim_seconds:4.0`（96 帧交付）→ 天然 28 帧 surplus，就是 handles，但头尾未分记。建议：

```json
"handles": {"generated_frames": 124, "delivered_frames": 96, "head_frames": 14, "tail_frames": 14,
            "note": "H3 默认对称裁剪；保头裁尾须在此声明"}
```

校验：`head + tail + delivered == generated`（当前 14+14+96=124 恰好闭合）。

## 7. 声音交接：stems / DME / M&E

- Stem = 按类别拆分的**与终混等长**音轨（long-play），各 stem 相加 = 终混；DME = Dialogue/Music/Effects；M&E = 去对白版（外语配音用）。
- Netflix 口径（摘要级）：5.1 DME stems 相加必须等于 5.1 终混；响度用对白门控 LKFS（-24 LKFS 为公开引用值，以当期规范为准）。
- 广播基准：EBU R128 −23 LUFS / −1 dBTP（见 delivery-qc.md）。
- 我方现状：`ep02_voice.wav / ep02_ambience.wav / ep02_native.wav` 已是事实 stems，缺声明式清单：

```json
"audio": {
  "mix": {"path": "07_exports/ep02_v1.mp4", "loudness_lufs": -21.09, "true_peak_dbtp": -4.39, "lra_lu": 11.2},
  "stems": [{"role": "dialogue", "path": "06_edit/ep02_audio/ep02_voice.wav", "duration_seconds": 80.0, "sha256": "…"}],
  "me_available": false
}
```

`role: dialogue|music|effects|ambience|native|me`；每 stem 必带 `path + sha256 + duration_seconds` 且与 mix 等长；没有 M&E 就写 `me_available: false`，不许假称。

## 8. 介质完整性（ASC MHL）

MHL 用哈希在"现场下载 → 转码 → 归档"每次拷贝间建立 chain of custody；每次拷贝**追加**历史条目而非覆盖；哈希可为 xxHash64/MD5/SHA-1/SHA-256。我方 `keyframe_sha256 / video_sha256` 是单文件校验，对外交付时在 manifest 补 `hash_algo` + `verified_at` 即可，不必引入完整 MHL 工具链。

## 9. Dailies QC 清单（27 项，交接前执行）

五组：**技术完整性**（可解码、帧数/时长与报告一致、哈希一致、分辨率、恒定帧率、色彩标记）→ **画面**（对焦、曝光、构图、闪烁、压缩伪影、坏帧、画面文字）→ **同步与声音**（音画同步、真峰 >−1 dBTP 报警、底噪、声道映射、MOS 确认）→ **元数据/板卡**（板号可读、场镜条对账、roll/TC、burn-in、LUT 版本）→ **编辑可用性**（print/circled 齐全、缺条/重复/错命名、每 setup 至少一条可用）。

判定三态：`pass / flag / reject`；每条记录 `check_id / verdict / evidence(帧号或截图路径) / reviewer / at`；对账不通过当天解决。

我方现状：`delivery_qc.py` 已覆盖技术完整性与画面子集（分辨率/帧率/色彩标签/响度/真峰/黑帧/冻结/静音）；dailies 语义中的板卡与条次对账尚无承载，随 take log 落地。

## 10. 优先级结论

最值得立刻机器化的 5 个字段：① `takes[]` ② `ng_reason` ③ `eyeline` + `screen_direction` ④ `handles`（头尾分记）⑤ `stems[]`。

当前完全缺失的 3 块：① 条次/NG 层 ② 视线与屏幕方向语义 ③ 标准化交接包（OTIO/EDL/CDL/LUT/burn-in/MHL）。

落地顺序建议：take log 字段（改 manifest 写入点）→ eyeline/screen_direction + check_continuity 两条新规则 → handles 显式化（写 manifest 时头尾分记）→ stems 清单（G5 音频完成时生成）→ 交接包（对外需要时才做 OTIO/EDL 导出器）。