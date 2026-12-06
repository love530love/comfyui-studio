# MiniMax H3 链式多镜（H3MultishotSampler）

适用：同一个场景内需要 2 个以上连续镜头、且希望**接缝由模型的运动上下文维持**而不是靠后期剪的时候才接得上。单镜（4 步 turbo、`MiniMaxH3ImageToVideo`）见 `../SKILL.md`；本文件只讲链式路径，插件为 `custom_nodes/ComfyUI-H3-Multishot`。

## 与单镜路径的取舍

| | 单镜 turbo（124f/4 步） | 链式 CORE（141f/块，14 步） |
| --- | --- | --- |
| 实测耗时 | 14:12 / 镜（2026-11-23） | 24:59 / 冷启动首块（2026-12-06） |
| 接缝 | 无（单块） | 模型自带运动上下文，需机检 |
| 跨镜身份 | 靠关键帧 + 逐字重复描述 | 同一条件流延续，漂移仍需核证 |
| 失败代价 | 单镜重抽 | 整链重跑（小时级） |

默认仍走单镜 + 后期叠字/叠雨（见 short-drama-pipeline 的 H3 手册）。链式只在「同一场内两个机位必须共享动作相位」时试，且先用 `--probe`（单块）验时间与显存，再决定跑整链。

## 节点链（API 格式）

`LoadImage`（板卡帧）→ `H3ModelLoaderAny` + `H3ClipLoaderAny(type=minimax)` + 两个 `VAELoader`（video/audio）→ `H3MultishotSampler` → `VHS_VideoCombine(frame_rate=24, format=video/h264-mp4, audio=[6,1])`。

采样器关键输入（本机 2026-12-06 用过）：

```json
"script": "<BLOCK_1>\n---\n<BLOCK_2>\n---\n<BLOCK_3>",
"shot_count": 0, "frames_per_shot": 141, "width": 768, "height": 1344,
"steps": 14, "sampler_name": "euler", "scheduler": "beta",
"seed": 4008, "seed_per_shot": true, "start_image": ["1", 0],
"save_every_shot": true, "self_anchor_voice": false, "output_scale": 1.0
```

- `shot_count: 0` 不是「不生成」，是**按脚本块数决定**（`h3_multishot_utils.py:2368` 与 `:4119`：`n = shot_count if shot_count > 0 else len(shots)`）。
- `save_every_shot: true` 时，除了 `VHS_VideoCombine` 的母带，每块还会单独落 `output/video/H3_SHOTS/shot_NNNNN_.mp4`，**编号跨任务累加**（本机单块探针是 `shot_00001_`，随后三块链是 `shot_00002_/3_/4_`）。做逐块判读时按日志的 `shot i/N saved ->` 行取文件，不要按目录排序猜。
- `activation_reserve_gb` 在 `H3ModelLoaderAny` 上，低 VRAM 或同卡有其它驻留进程时才调，不是用来降峰值显存的开关。

## 脚本分隔律（F30）

`_parse_script` 用 `re.split(r"(?m)^---\s*$", text)` 切块（`h3_multishot_utils.py:540`）：`---` 必须**独占一行**。写成 `……台词。--- 下一镜……` 会让整段变成一块，`shot_count` 又是 0，于是静默只出一块乱码长镜——任务状态仍是 success。

提交前离线断言（比看日志早发现问题，一行就够）：

```python
assert len([b for b in re.split(r"(?m)^---\s*$", script) if b.strip()]) == expect_blocks
```

## 提示词律

插件 `PROMPTING.md` 规则 5 与 `example_script.txt`：

1. 场景描述 + 每个角色的外形描述在**每一块里逐字重复**。改写一个形容词就可能换脸，这是跨镜身份漂移最常见的原因。
2. 每块开头（气闸窗）复述上一块收尾时的空间关系（谁在左、道具在哪），否则模型重新摆位。
3. 每块前 ~2 s 当作微动作窗：链头有丢弃/重放，且 H3 自己开场有约 1.7 s 曝光淡入（`h3_chain_normalize.py:85-88`），别把关键节拍放在块首。
4. 台词长度按气闸预算：接缝窗口内不允许有语音起点（见下 QC）。

## 实测成本与显存（本机 3090 24GB，v0.47.3）

2026-12-06 的 P1 探针，768×1344、141 帧/块、euler+beta、14 步、无 LoRA。结论先说：**本机链式不成立，第二块的每步成本是单块的 30–40 倍**，接缝质量因此没有测到（详见 `short-drama-pipeline/references/failure-modes.md` F34）。

- 冷启动单块：`Prompt executed in 00:24:59`，141 帧 ≈ 10.6 s/帧。
- 链式块 1：提交 11:40:39 → `shot 1/3 saved` 12:03:32（22m53s，含 TE 25.9GB staging 与双 VAE 解码）；采样段 11:31 = **49.4 s/it**，起步 `TE evicted; 20.9 GB free for the DiT`。
- 链式块 2：12:09:47 同一条日志只剩 `TE evicted; 7.1 GB free for the DiT`，此后 1/14 用时 26:51、2/14 累计 1:07:49，tqdm 自报 1611→2189 s/it、剩余 6–7 小时。**头部只剩四分之一是块间状态没释放**，不是外来进程：`llama-server`(04:00 起) 与桌面 ChatGPT(03:27 起) 在块 1 读 20.9 GB 时同样在场，11:40–12:10 窗口只新增了 chrome/WorkBuddy 子进程。`[H3AutoReserve] raising the reserve 16.9 -> 19.0 GB` 只在块 1 打印过一次，块 2 没有重新适配。
- 13:12 `/interrupt` → `Processing interrupted` → `Prompt executed in 01:37:15`（13:17:55）；随后 13:17:45–53 系统日志 12 条 `nvlddmkm` Event ID 13，`main.py` 无 Python 异常地退出，看门狗 13:19:21 重新拉起。盘上只留下 `shot_00002_.mp4`（块 1）。
- 对照：单镜 turbo 4 步 124 帧 = 14:12。所以对本机的正确比较不是「链式 3 块 ≈ 3×单块」，而是「块 1 ≈ 单块，块 ≥2 起 ≈ 15–20× 单块」。
- 对照实证（零额外成本）：链式块 1 与同 seed 的单块探针逐帧比，192×336 灰度平均绝对差 **0.000**（141/141 帧，`shot_00001_.mp4` vs `shot_00002_.mp4`）。也就是说脚本里多写块 2/块 3 **完全不改变块 1 的一个像素**——链式的全部收益只可能落在块 ≥2 的条件上下文里，而那一块在本机贵 15–20 倍并紧跟一轮驱动报错。任何「链式更连贯」的断言都必须拿块 ≥2 的接缝量测来付账，拿块 1 的画质不算。

判据与红线：

- 出片一律走每镜独立提交 + 尾帧接力；链式只作为实验路线，且**默认不排产**。
- 起步头部不够就别提交：空卡时 `TE evicted; 20+ GB free for the DiT` 才是正常起步条件。
- 第二块的 `free for the DiT` 在采样开始前就打印，盯它而不是盯步速：低于 10 GB 立即中断（本例一步 2000+ s，等一步跑完才发现就是半小时白烧）。
- `TdrDelay=60` 必须已在位（见 comfyui-studio 运行手册），否则长块采样容易撞蓝屏；本轮的 `nvlddmkm` 报错簇说明顶格长链连「干净退出」都不保证。
- 提交后不要靠重复提交确认存活：用 `--attach <prompt_id>` 只跟随，不重发。跟随者**无法知道提交时刻**，`wall_seconds` 只是观测尾段，真值得从日志的 `got prompt` 与 `Prompt executed` 两行相减。跟随者自己也可能是死的那一个——2026-12-06 的提交型跟随者在块 2 期间因一次 120 s 轮询超时崩掉，没写出记录；`call()` 已改成超时重试 4 次。
- 主机内存：六块上采样链的 RAM 路径峰值可达 ~21GB（`h3_stream_master.py` 文档，issue #13）。长链用流式合成，或分块落盘后再拼。

## 链后处理

- **`H3ChainNormalize`**（`h3_chain_normalize.py:72`）：接在采样器 IMAGE 输出与 `VHS_VideoCombine` 之间。把每帧直方图匹配到块 1 的参考帧，只对 5–17px 结构带施力，EMA 平滑修正量，`deadband` 保证块 1 不被自我平均拖软。默认 `baseline_seconds=10, skip_seconds=2, fps=24, strength=1.0, deadband=1.06, ema=0.10, colour_match=true`。
  漂移改善数值（1.49x → 1.22x，颗粒保留）是**插件作者在 master_00131 上的测量（2026-08-25），不是本机复现**；本机要用自己的 QC 脚本复测再引用。
- `h3_extend.py` 的 `context_pin` 走的是另一条路（把上一窗尾 latent + 音频参考带进下一窗），适合续写单镜而不是拼一场多镜。

## 接缝机检

`09_logs/p1_chain_qc.py <master.mp4> --joins <t1>,<t2>`（项目内脚本，非插件）：

- 帧差：192×336 灰度相邻帧平均绝对差。本机环境基线（**单块、无接缝**）：`mean 0.92 / p99 2.46 / max 2.58 / 0 spike`；已标定的硬切参照 ≈ 50.3。
- 判据阶梯：接缝 ±30 帧内有尖峰 → `jump`；接缝后 30 帧均值 < 0.35×均值 → `replay`（块头重放上一块尾）；块中段带（0.15–0.85）ORB > 40 → `seamless`；否则 `check-by-eye`。
- 音频：ffmpeg → 16k 单声道，20ms 窗 RMS，语音带起点落在 `[join, join+airlock)` 内即 `AIRLOCK-VIOLATION`（默认 airlock 2.0 s）。
- 期望接缝时刻按 `k × frames_per_shot / fps` 算（141/24 → 5.875、11.75）。**实际接缝可能差 1 帧**：链式每块衔接会丢一个重复帧，用 diff 尖峰的实测帧号反推，不要拿公式硬套。
- 输出 `<stem>_qc.json` + `<stem>_sheet.png`（接缝 ±1.0/±0.5/±0.05 s 的接触表）。判读必须看接触表：机检只能证明「没有尖峰」，不能证明「画面是同一个场景」。

## 与 G4 闸的关系

链式产物是一整个母带，`g4_verdict_gate.py` 仍按 shotlist 的镜 id 核对判定记录。用链式交付时，判定 JSON 的 `jid` 要写到**实际交付的镜**上，且 `trim` 窗口必须与母带的接缝计算一致（F27：判 PASS 的窗口 ≠ 交付窗口）。链式不会绕过逐镜签核。
