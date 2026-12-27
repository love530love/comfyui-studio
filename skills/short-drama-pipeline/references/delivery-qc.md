# 交付 QC 与母版派生

适用：G5 成片导出之后、G6 登记之前。`delivery_qc.py` 只读主片出报告；`delivery_master.py` 生成派生文件并自动复测。两者都不改主片。

## 前置：G4 判读闸

进 G5 之前先跑 `g4_verdict_gate.py`（命令与判据见 `../SKILL.md` 的「G4 判读闸」）。它管的是记录面：每镜最新 take 判 PASS、PASS 的结论能解析到落盘证据文件、出现「测不出」不算通过。本文件的 `delivery_qc.py` 管的是成片本身的画幅/帧率/响度/时长。两者不可互替——闸放行不代表像素正确，QC 通过不代表每一镜都签过判读。

## 命令

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/delivery_qc.py \
  --input <project_root>/07_exports/epNN_vN.mp4 \
  --profile house_vertical \
  --json <project_root>/09_logs/_delivery_qc/epNN_house.json \
  --md <project_root>/09_logs/_delivery_qc/epNN_house.md

<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/delivery_master.py \
  --input <project_root>/07_exports/epNN_vN.mp4 \
  --output <project_root>/07_exports/delivery/epNN_vN_platform.mp4 \
  --profile platform_9x16 \
  --json <project_root>/09_logs/_delivery_qc/epNN_platform.json
```

退出码：0 PASS | 10 WARN | 20 FAIL | 30 ERROR（工具缺失或测量失败）。

**成片必须有音频流**（0.5.13 起）：`probe` 里取不到 audio stream 时，`audio_stream` 记 **FAIL** 并立即返回，不再测响度/静音/头静音。0.5.12 及以前这里记 `SKIP`，而汇总只看 FAIL 与 WARN，于是 `-an` 出的无声母带整份报告是 PASS（F32）。影响面：任何静音历史片从这版起退出码 0 → 20，这是要的结果——先出有声版本再跑交付闸；确实只检画面的中间产物，别用这个闸当门禁。

## 档位

| 档位 | 画幅 | 帧率 | 响度 | 真峰 | 用途 |
| --- | --- | --- | --- | --- | --- |
| `house_vertical` | 4:7（768×1344）±0.5% | 24 ±1% | −16 ±2 LUFS | ≤ −1 dBTP | 本机主片自检 |
| `platform_9x16` | 9:16 ±1% | 30 ±50% | −14 ±2 LUFS | ≤ −1 dBTP | 平台交付候选 |
| `broadcast_r128` | 16:9 ±0.5% | 25 ±5% | −23 ±0.5 LUFS | ≤ −1 dBTP | 广播参照档 |

数值性质：−23 LUFS / TP −1 dBTP 为 EBU R128 公开标准，积分响度算法为 ITU-R BS.1770-5（门控块 400 ms、75% 重叠、绝对门限 −70 LKFS、相对门限 −10 LU）；ATSC A/85 为 −24 LKFS，TP < −2 dBTP。**−16 与 −14 是房内默认**——平台未公开响度规格，−14 取常见流媒体归一化实践，等证据补齐后固化，不得对外冒充平台官方值。

R 128 容差归属（2026-11-29 核对原文）：**±0.5 LU 是 "permitted deviation from the Target Level"**，broadcast 档即取此值；±1.0 LU 仅在特殊/不可实时控制场景放宽，±0.2 LU 属测量与工作流实施容差（仪表不确定度量级）。三者不可混写成"平台留 ±0.2"。

EBU R 128 s1（短节目）：Maximum Short-term Loudness **−18.0 LUFS**、TP −1 dBTP、LRA 不规定。80 s 级单集适用此件，是唯一明文针对 short-form 的 EBU 数值；当前 QC 只测整体积分响度，短时峰值门尚未机器化（已知缺口，见下）。

−14 LUFS 的公开归属：官方可引的只有 **Spotify**（音乐流媒体，播放归一 −14，母带建议 TP < −1 dBTP）；YouTube、抖音、快手均无公开响度数值，"全平台 −14 LUFS"属第三方误传，不得写成规范。

来源：EBU R128 / R128 s1 / Tech 3341–3342（tech.ebu.ch/docs）、ITU-R BS.1770-5 与 BT.709-6（itu.int）、ATSC A/85（atsc.org）。三家国内平台（抖音/红果/快手）均未公开发布微短剧成片技术规格，见 `compliance-cn.md` §3。

## 口径（每个数字都要带测量基准）

一份报告里的裸数字不可复核：同一个「差 12」在 768×1344 与 3840×2160 上是两种结论。G3/G4 判定行、交付台账与
本报告的引用数字，一律随数写明基准，缺基准的判定行按未签字处理：

| 数字类型 | 必须同时写 | 反例 |
| --- | --- | --- |
| 像素差 | 分辨率、帧数或帧对、`eps`（多大亮度差算不同）、预算是否按分辨率折算 | 「diff 12」 |
| 体积 | 压缩口径（容器字节 / gzip 后）、是否含按需分块与外链资源 | 「362 KB」 |
| 渲染计数 | 「实例化面数/帧」还是唯一几何量、draw call 归属哪条 pass | 「500 万面」 |
| 时长 | 声明值（shotlist `duration`）还是 ffprobe `format.duration`；帧数是 `nb_frames` 还是时长×fps 换算 | 「5.1 s」 |
| 响度 / 真峰 | 测量窗口（整片积分 vs short-term）与标准件（R128 / R128 s1 / A/85） | 「−14」 |
| 阈值 | 是否随取景/焦距缩放（F74）、来源是房内默认还是平台公开值 | 「阈值 20」 |

折算不是可选项：X 批 48（akella day-24）的「<10 px / 2,000,000 px」按分辨率折算到本机 747×1325 = 989,775 px
是 **5 px**；照抄绝对像素数会让小画幅镜头静默获得双倍余量。台账侧 `consistency_ledger.py` 已把本口径随
Markdown 一起落盘（`## 口径` 小节），报告模板不必手抄。

## 检查项

| id | 判定 | 说明 |
| --- | --- | --- |
| video_codec / pix_fmt | 档位允许列表 | h264 / yuv420p 为交付默认 |
| aspect_ratio | 偏差 ≤ 容差 PASS；≤ 2× 容差 WARN；否则 FAIL | 4:7 与 9:16 互测会 WARN，属预期 |
| fps | 偏差 ≤ 容差 | 24 交付可上 9:16 档（容差 50%） |
| color_tags | bt709 三标签齐全 | 缺标签 WARN，派生时补写容器；派生同时显式 `-color_range tv`（limited，BT.709 8-bit 母版默认） |
| audio_codec / sample_rate / channels | aac / 48 kHz / 1–2 声道 | |
| loudness | 目标 ±2 LU，越界 WARN | 过响同样 WARN |
| true_peak | > 上限即 FAIL | 唯一会阻断交付的音频项 |
| black_frames | 中段黑 >0.5 s 或尾黑 >2.0 s WARN | 头黑 ≤1 s 视为正常入画 |
| freeze_frames | 单段 >0.5 s WARN | |
| leading_silence | >1.0 s WARN | |

FAIL 只有真峰一项的当前设计是有意的：响度、画幅可由平台或后处理修正，真峰意味着文件本身会削波。

但整片真峰对白总线是瞎的：`alimiter` 只封顶样点，台词语被统一抬到限幅顶之后，整片测出来仍在 −2.0 dBTP 线内，
文件"合格"而每一句台词都没有峰值余量。ep03 结案（order37 台账 v2026.12.27-9）实测八条台窗户口的采样峰
全是 −0.4 dBFS，交付 mp4 同态。逐行普查由 `g5_mix.py` 在混音当场打印（`headroom_census()`，贴顶容差 0.2 dB），
所以它属于**混音步骤的判据**而不是交付闸的一项——事后补测要按台词窗口重切，不能用整片数替代。

## 派生规则

- **视频流逐帧原样拷贝**，不上采样、不重编码；已用流 MD5 对主片验证一致。
- 两遍 `loudnorm`：先测 `input_i/input_tp/input_lra/input_thresh`，再动态归一。**内部真峰上限再压 1 dB**，因为 AAC 编码本身会过冲：首跑不留余量时 ep02 实测 −0.09 dBTP、ep01 −0.80 dBTP（FAIL）；留 1 dB 后 −1.43 / −1.29（PASS）。
- 重封装时写 `-color_primaries bt709 -color_trc bt709 -colorspace bt709`，容器标签 ffprobe 可读，无需改码流。
- `-movflags +faststart`，音频 AAC 192 kbps / 48 kHz。
- 输出先写 `<name>.part.mp4`，编码成功后才替换为正式文件名；中断不会留下可误认的半成品。

## 未机器化的公开规范（参考，暂不进闸门）

以下数值 2026-11-29 从标准正文核实，当前脚本不检测，人工复核用：

- **安全区 EBU R 95**：action safe 3.5%、graphics safe 5%（四边）。平台 UI（右侧按钮列、底部文案）遮挡远大于 5%，无公开数值，需实测截图标定。
- **光敏性癫痫 ITU-R BT.1702-3**：任意 1 s 内亮度翻转 ≥ 6 次、单次变化 ≥ 1/17 Michelson、触发面积 > 25% 画面即判风险；时间窗 50 Hz 360 ms / 60 Hz 334 ms；累计 > 5 s 可能构成风险。
- **字幕（竖屏）**：BBC 要求垂直不出中央 75%、水平不出中央 90%，行高 3.9%–4.5%（4.2% 可接受），最多 3 行，语速 160–180 WPM。Netflix 通用条：单条 5/6–7 s、最多 2 行；42 字符/行与 20 CPS 属 English (USA) 语言指南，中文另按 ≤ 9–12 字/秒 [推断]。
- **H.264 交付面**：High profile + yuv420p + faststart 是公开惯例；CRF 18–23 为质量档参考。768×1344 宏块 48×84，Level 3.1 不够，工程上写 `-level 4.0`。

## 首跑实测（2026-11-29）

| 文件 | 响度 | 真峰 | 色彩标签 | 画面黑场 | 结论 |
| --- | --- | --- | --- | --- | --- |
| ep02_v1 主片 | −21.09 LUFS | −4.39 dBTP | bt709 齐 | 无 | WARN（响度低 5 LU） |
| ep01_v4 主片 | −21.10 LUFS | — | 三标签缺失 | 尾黑 2.96 s | WARN（响度+标签+尾黑） |
| ep02 平台派生 | −12.67 LUFS | −1.43 dBTP | bt709 齐 | 无 | WARN（仅 4:7 画幅） |
| ep01 平台派生 | −15.99 LUFS | −1.29 dBTP | bt709 齐 | 尾黑 2.96 s | WARN（画幅+尾黑） |

派生件位于 `07_exports/delivery/`，登记前不宣称已发布。

## 补色彩标签的正确写法（2026-12-06，见 F38）

`color_tags` 报缺失时，收尾编码只加 `-x264-params colorprim=bt709:transfer=bt709:colormatrix=bt709`。
**不要**加输出侧 `-colorspace/-color_primaries/-color_trc`：那会让 ffmpeg 在编码前插入 swscale 矩阵转换，
ep03 实测 1920 帧里 167 帧像素被改（单帧 99.4% 像素位移、最大差 26/255），而 ffprobe 只看到"标签变齐了"。
任何"只改元数据"的重编码都要跑前后两版全片 `framemd5` 对齐比较，差异帧数必须为 0 才算没动画面。
`-c:v copy` 是另一回事：没有帧处理链，输出侧 `-color*` 只会让 muxer 写 `colr` box，像素不受影响——
`delivery_master.py` 里的 `COLOR` 常量因此是对的，别把它搬去收尾编码。

## 已知边界

- 4:7 → 9:16 需要上采样或补边决策；本脚本不做像素变换，避免无谓降质。
- 尾黑 2.96 s 是 ep01 内容侧待裁项，不是 QC 误报。
- 真峰余量 1 dB 依赖当前 ffmpeg/AAC 编码器；更换编码器或码率后需重跑对照。
- 响度档位是房内规范，不是平台官方承诺；对外文档不得宣称“平台要求 −14 LUFS”。