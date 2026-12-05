# 短剧产线复盘（2026-12-05，ep01–ep04 实测）

口径：只写**已被像素或日志证伪/证实**的结论，每条带证据坐标。推测会标注「推测」。
证据根目录为 order37 项目根（下文记作 `<project_root>`）；数字来自 `09_logs/videos_manifest*.json`、`03_keyframes/ep04/regen_g3/manifest.json`、`08_publish/publish_registry.md`，采集时间 2026-12-05 21:5x。

## 1. 账本：漏斗与成本

| 阶段 | 产出 | 证据 |
| --- | --- | --- |
| G1 剧本 | 17 集 shotlist 齐（`shotlist/ep01..ep17.yaml`） | `ls shotlist/` |
| G3 关键帧 | 首轮 24 张 × ep02–ep17 = 16 集全覆盖 | `09_logs/keyframes_epNN_manifest.json` 每份 24 条 |
| G4 视频 | 仅 ep01–ep04（17/13/13/13 镜） | `04_video/epNN/*_h3.mp4` |
| G5 剪辑 | 仅 ep01、ep02 | `06_edit/ep01_cut*`、`ep02_cut` |
| G6 可发布 | **0 集** | `publish_registry.md`：占位编号、署名待补、漫剧首次整剧 ≥20 min |

GPU 时间（manifest `wall_seconds` 求和，只记每镜最后一次渲染）：

| 批次 | 分钟 |
| --- | --- |
| ep02 | 77.7 |
| ep03 | 62.7 |
| ep04 take 1 | 82.6 |
| ep04 take 2 | 85.8 |
| ep04 take 3/4 增量 | 18.6 |

前四行 12-05 用 `videos_manifest*.json` 的 `wall_seconds` 求和逐条复算过，值不变（77.7 / 62.7 / 82.6 / 85.8）。take 3/4 增量只含两条重渲：s018 take 4 冷镜 **872.7s / 24105MiB** + s013 take 3 **242.5s / 24131MiB** = 18.6 分钟。注意 `videos_manifest_ep04.json` 直接求和是 96.5 分钟——它是「每镜最后一次渲染」的混合批次，不能与 take 1/take 2 并列当批次成本读。

- 单镜 H3（124 帧 768×1344，4 步）热镜 230–390s，**冷镜（重启后首镜）849.5s**（`09_logs/take2_204649.log` s011）、872.7s（12-05 22:17 s018 take 4）。差 3～4 倍，所以「一次加载连跑多镜」是硬约束，不是优化项。
- 返工量级：ep04 的 G3 返工清单有 **27 件产物**（首轮全批才 24 张），ep02 单集 ≈56 takes、单镜最多 8 次（`SKILL.md` Take 预算帽段）。**GPU 不是瓶颈，判读与归因才是**：ep04 两个全批 168 分钟里，有整整一批（82.6 min）是「首帧就没有前提」的镜在空转。

## 2. 五条真结论

### 2.1 失败的第一归因是 G3 首帧，不是提示词

ep04 take 1 的四个 FAIL 全部落在首帧：s011/s018 的纸是平张、抽屉没有锁；s017 压纸的手指是食指、两只手读成同一人；s013 是过肩遮挡首帧。H3 是 first-frame 条件模型，首帧没有的视觉前提，换 seed 变不出来（`04_video/ep04/G4_QC.md` 折纸配对结论 14:32、待办 8）。

- 判据：**重渲前先原生分辨率看 canonical 首帧**。若动作主体/道具状态在首帧里就是错的，改 negative、改措辞都是浪费一轮。
- 已固化：`g3_state_gate.py`（状态类验收项没有落盘裁图就 exit 1）；F25（登记文本与像素相反而机检全绿）。

### 2.2 plan 的 `beats[].end_s`、`trim_seconds`、`invariants` 不进 prompt

`h3_prompt6.py` 的 `build_detailed()` 只用 `shots[].text` + `camera` + `at`；`beats` 仅参与 DD-15 闸（`beats_last_end_s < trim_seconds ≤ length_frames/fps`），`invariants` 仅参与 DD-17 文本存在性 warn。所以：

- 拍点预算写短了**不会让模型做慢**，只会让 G4 把已经做成的动作判成没做。ep04 s018 实例：判 FAIL「抽屉没锁、钥匙没转」，实际 n104 抽屉已合、n112 钥匙已转、n118 手已离开，全在 trim 3.5s（=n84）之外的弃用尾部（`qc/ep04_s018_TAKEN2_tail_n84_92_100_108_116_123.png`）。
- 因此**判「拍点没发生」必须看完 n(trim·fps)→n123**；改节拍预算是元数据修订，prompt_sha 不变，同源同验不破。
- 交付窗口属于 G5：`build_cut.py` 从第 0 帧取 `round(timeline.duration*fps)` 帧，改 `duration` 就是改尾窗。三处窗口（plan `trim_seconds` / shotlist `duration` / timeline `duration`）目前**没有一致性闸**，见 §3.2。

### 2.3 模型会用「切镜」解决「看不清动作」

s013 在 n16、s017 在 n51 从正机位硬切成俯拍 macro，而 plan 的 camera 句里明写 `no cut`——措辞无效已被 take 2 证伪。机制（推测，但方向被 2.1 与 F24 支持）：笔尖点纸在双人广角里只有几十像素，模型把「让动作可读」当成构图目标，切镜是它唯一会的招。

- 机检：`09_logs/_cutdiff_ep04.py` 相邻帧平均绝对差。13 镜基线：正常镜使用段最大 ≤8.6（s022），硬切孤点 ≥87（s017 87.8 / s013 105.4），阈值 20 分得开。**必须在 ORB 之前跑**：硬切会让 ORB 报出 scale 0.005~1.4、rot 上百度的假「漂移」，容易被误读成相机运动。
- 判读律：ORB 匹配点多 + 数值离谱 = 内部硬切；匹配点少 + 数值离谱 = 低纹理，换四角 `matchTemplate` 锚点法。两者修法相反，混用必错。
- 修法层级：改构图（把动作推到本来就读得清的画面里），不是加措辞。

### 2.4 锚点子句对朝向不敏感，朝向覆盖要写在 plan 的 `features`

`subject_definitions` 是「锚点句 + plan `features`」拼出来的：陈默的疤句来自 `01_series/continuity/prompt6_anchors.yaml`，s018 的 plan 里**一个字都没提疤**，编译后的 prompt 仍带着 `one old pale healed scar on his left cheek`（`09_logs/prompt6_ep04/ep04_s018.spec.json` 第 3 行）。所以 F22 的「删疤句」在 plan 层删不掉——删了锚点句会破坏全系列连续性。

- 正确修法：在 plan 的对应 `features` 里写**朝向覆盖**——「他转向自己的左侧，镜头只看到右颊，疤侧始终背开，可见颊是干净皮肤、无疤无褶无印」，并把它登记成 invariant（DD-17 会要求该句在 `detailed_description` 里逐字出现）。
- 朝向推导（当场算过，别再猜）：相机沿 −Y 看、画右 = 世界 −X；人物面朝机位且头转向画右 = 转向自己的左，因此**可见的是右颊**。

### 2.5 批次合法性 = 性质变化，且必须当场算出来

同 seed 重掷不算新 take（0.5.3）。take 之间要能列出**变了什么**：ep04 take 2 四镜的 `prompt_sha` 与 `keyframe_sha` 双双变化（`G4_QC.md` take 2 合法性表），所以合法；take 3 的 s018 只改 prompt（关键帧不变，因为缺陷在措辞与预算不在首帧），s013 改首帧构图（因为 2.3 证明措辞无效）。**归因决定改哪一层，不是习惯决定。**

> 12-05 更正（s013 那半句已被实测推翻）：换构图那条路先撞墙了——编辑模型把「正机位往前挪一步」实现成「加一张虚焦前景桌 + 一支无人握的笔」，破了 G3 已签核的「无前景遮挡」，还正好把切特写的诱因画进首帧，候选帧判 FAIL 不晋升。s013 take 3 最终走的是**措辞层的动作幅度**（1cm 提至整手整臂起落），零关键帧成本。原结论「措辞无效」并没有错，错的是我把它当成「只能改构图」；幅度这一维当时没试过，而它才是 F26 机制（动作在画幅里太小）的直接对应量。教训：**归因到机制之后要把该机制的所有可调层都列出来再挑最便宜的，不要在第一个层级的失败上直接跳到第二个层级。**

## 3. 产线自身的缺陷（不是模型的）

### 3.1 判读工具沉淀在剧集目录，没进技能包

硬切探测 `_cutdiff_ep04.py`、面部定点裁图 `_crop_at.py`、锚点法 `anchor_lock()` 都只在 `order37/09_logs/` 里，换个剧集就得重写。行动项：把 cutdiff 提为 `scripts/h3_cutdiff.py`（参数化 fps/trim/阈值），并在 SKILL 的机检清单里写明「cutdiff 先于 ORB」。

> **12-05 已落地**：`scripts/h3_cutdiff.py` 进包（`--manifest/--only` 走剧集清单、`--fps/--trim/--start/--threshold` 参数化、尖峰落在使用段内退出码 1、并回报 `max_cut_free_trim_s` 即不动 GPU 可用的最长无切窗口），SKILL 新增「G4 判读顺序（硬切先于相机锁定）」段。回归验证是对着已知答案跑的，不是只跑通：s013 take 2 复现 n16=105.4 与 0.625s、s017 take 2 复现 n51=87.8 与 2.083s（正是批准的 trim 2.0s 回收依据）、s012 干净且退出码 0。
>
> `anchor_lock()` 同日提为 `scripts/h3_camera_lock.py`，它把「判读结论」变成机器可复算的那一步：阈值全部来自实测（**九**个已判 PASS 的高纹理镜 scale 偏差 ≤0.0176、|dx| ≤12.9、|dy| ≤26.9、|rot| ≤0.36；锚点路线只有一个已接受样本 s012，|dx| ≤1、|dy| ≤3、conf ≥0.997，而动了的 s013/s017/s021 是 |dx| 321–502，所以锚点用 40px 这条更宽的线。原文写的「十镜锚点位移 |dx| ≤4、|dy| ≤23，动镜从 142px 起」是把两条路线的数揉在一起的聚合值，盘上带锚点表的只有 s012，142px 其实是 s021 的 ORB dx——12-06 已按 `09_logs/camera_lock_ep04.json` 改正）。回归对齐已知答案：整批 13 镜只有 s013/s017/s021 报 not_locked，s012 走锚点判 locked（按 ORB 原值会误判成越界），s017 用批准的 `--trim 2.0` 复跑即退出码 0。
>
> 这一轮顺手否掉了一个我自己想当然的判别器：原打算让脚本用「角块置信度是否崩塌」区分推镜与硬切，实测静态 s012 波动 0.002、切镜 s017 0.054、单调推镜 s021 **0.102**、切镜 s013 0.337（12-06 用 `09_logs/anchor_spread_ep04.txt` 重测，原记的 0.052 作废）——不但分不开，排序还是反的，只有 cutdiff 能分。所以脚本只报越界和幅度，把定性交给 cutdiff；如果当时没测就把「erratic / monotone」写进输出，等于给每条 not_locked 结论安了一个假的成因。
>
> **12-06 又补一条同类缺陷（F28）**：这一版只有「越界 / 没越界」两种结局，于是「什么都没测到」也落在绿灯里——纯色视频的角块自相关恒为 conf 1.000、`dx=+0 dy=+0`，塌窗口的样本进不了循环，两者都打印 `anchor_locked` 且退出码 0。0.5.11 加了第三种 `unmeasured`（平板模板 / 采样 <2 / 解码缺帧 → 退出码 1），并把否决条件做成纯函数配 6 个单测。教训跟 §3.1 整段是同一件事：**判读工具的失效方向必须是「测不出」而不是「通过」**，写的时候就要问「样本不足时这条循环跑不跑」。
>
> `_crop_at.py` **不晋升**：它用 `cap.set(CAP_PROP_POS_FRAMES)` 定点 seek，正是 ep04 s018 take 4 误判的直接原因之一；替代品是 `scripts/h3_seq_crop.py`（单趟顺序解码 + `--grid` 原生坐标网格量框 + `--box/--zoom` 裁图），SKILL 的 G4 判读段落已写死「先 --grid 再 --box」。

### 3.2 交付窗口三处登记，没有对齐闸

plan `trim_seconds`（渲染期声明，进 DD-15）、shotlist `duration`（分镜表）、timeline `duration`（`build_cut.py` 实际取帧数）三者今天靠人肉保持一致。ep04 的 s017/s018 处置恰好要动后两处而不动第一处，没有闸就会分不清「模型渲出来多少」和「剪出来多少」。行动项：G5 前跑一次三处对齐检查，不一致必须写明是**刻意的尾窗调整**并记录 old/new/saved（`short-shot-pace-v1` 的 `trims` 字段已是这个格式）。

> **12-05 已落地，且当场抓到两条真漂移**。闸门是 `scripts/h3_window_align.py`，登记点实际是**五处**而不是三处：plan `trim_seconds` / spec `trim_seconds` / shotlist `duration` / videos manifest `trim_seconds` / timeline `duration`，另带 spec↔manifest 的 `prompt_sha256` 比对、`length_frames` 上限和 DD-15（末拍严格早于 trim）。修 shotlist 前 ep04 实测 `drift=2`：s018 plan 4.8 对 shotlist 3.5、s017 plan 2.0 对 shotlist 3.0——两处都是本轮批准处置改 plan 时留下的，另 22 镜本就对齐。
>
> 最危险的一条不是数字不一致，是**已判 PASS 的镜头会因为窗口不同而失效**：s018 的 PASS 判据覆盖 `[2,115]`（抽屉合拢、钥匙留在锁里都在 n104/n115），旧 shotlist 只 cut 3.5s→n84，等于用成片里根本不存在的一段像素背书。这轮没出事只因为 ep04 还没有 timeline。
>
> manifest 的 trim 与 plan 不一致只报 WARN 不报 FAIL，这是刻意的：`09_logs/generate_videos_ep04.py:174` 交付走 `shutil.copy2`，盘上 mp4 永远是原始 124 帧，`trim_seconds` 只是被记录的数字，真正取帧发生在 G5。所以 trim-only 改动是零 GPU 元数据修订，脚本把这个事实编码成「warn 而不是 block」；但同一份像素**不能跨 `prompt_sha256` 复用**，那一条才是 FAIL。
>
> **12-06 补齐三条漏检**（同一个闸，0.5.11）：plan 里的镜不在任何已加载的 shotlist 中（拼错 id 以前是静默跳过，等于该镜没登记点）、`prompt_sha256` 两侧都没有（无同源证明，不能算通过）、只有一侧有。ep04 复跑仍是 `shots=24 drift=0`、退出码 0。

### 3.3 排产顺序错了：先扩量，后打通发布

17 集剧本、16 集 G3、4 集 G4、2 集 G5、0 集可发布。卡点是外部条件（节目编号待平台下发、署名/编号要重出 0–3s 片头、漫剧首次整剧 ≥20 min），但产线把 ep03–ep17 排成同一批次扩量，等于把返工风险乘 15。行动项：**先把一集推到「编号一到位就能上传」**（含交付 QC、合规叠层、封面、登记四件套全绿），再按批开 G4。

> **12-05 复核：这条行动项的目标写错了，因果要反过来。**
>
> - **「一集就能上传」不成立。**`08_publish/platform_upload_requirements.md` 表单字段 11（2026-11-30 实测）写的是「整剧总时长 ≥20 分钟，**首次上传剧集总时长 ≥20 分钟**」；单集 76–80 s，可上传的最小单位是整季 ≥16 集。门槛是季级的，不存在"先把一集打通就能发"这条路。
> - **四件套已就位，但「全绿」说重了**（ep01/ep02）：交付 QC `09_logs/ep01_v4_platform_qc.json` = 11 PASS / 2 WARN / **0 FAIL**、ep02 = 12/1/0——那两条 WARN 是 `aspect_ratio` 与 `black_frames`，正是下面第 1、2 条未拍板的缺口；`publish_registry.md:16` 对叠层母版写的状态本身就是「占位槽版……**不得上传**」。合规叠层母版 `07_exports/ep01_v4_ai.mp4`（76.000s、`comment/AIGC/AIGC_Provider/AIGC_ContentID` 齐，复测记录 `09_logs/_compliance/ep01_v4_ai.json`）；封面候选与登记行都在。用 `compliance_overlay.py --require-real-ids --dry-run` 复测，ep01/ep02 各剩 4 条 FAIL（`09_logs/_compliance/ep0{1,2}_*_require_real_ids.log`，退出码 20）：真节目编号、`AIGC_Provider`、`AIGC_ContentID` 是外部量，**署名行不是**——署名已定为「万维千度」，只差烧进 0–3s 片头，是我自己能做完的一步（12-06 更正，原文把四条都算成外部量）。
> - 所以 ep03–ep17 的 G4 不是"可以绕开的扩量"，而是**门槛要求的必经量**，省不掉。真正降风险的两件事：(a) 先把会触发**全季重出**的外部量问清楚（编号下发时点、备案口径、AIGC 编码规则），再开批——这属于用户/运营，不属于产线；(b) 把单集返工成本压下来，这才是本轮三件机检（cutdiff / camera_lock / window_align）在做的事。原文把 (b) 的必要性说成"先打通一集"，是把季级门槛误读成了集级。
> - **三条真未合的工程缺口**（有数字，前两条零 GPU 可修，等拍板）：
>   1. 画幅：厂内母版 `1080×1920`（`compliance-cn.md` §「厂内母版」，且注明不得对外称平台规格）对成片实测 `768×1344` = 0.5714，目标 0.5625 偏 **1.58%**，超出 `delivery_qc.py --profile platform_9x16` 的 ±1.0%，两集同一条 WARN。`delivery_master.py` 明确「Copies the video stream untouched」，没有任何脚本会替我们改画幅。可选：左右各裁 6px → 756×1344 再 scale 1080×1920（严格 9:16，损失 1.6% 宽度），或改厂内母版口径承认 768×1344。
>   2. 尾黑：ep01 `black_frames` 实测 `trailing_s 2.96` > 厂内上限 2.0（ep02 为 0.0 PASS）。G5 侧改尾窗即可，不需要重渲。
>   3. 封面：红果 7:10（建议 1050×1500）/ 抖音 2:3（建议 1080×1620）现有素材是 4:7，`compliance_overlay.py` 的 `cover_filter()` 只叠 drawtext、**不改画幅**，所以这不是缺参数，是要重新构图（裁切会吃掉两侧信息，扩图要模型出图）——属制作决策，需拍板。
> - **顺手修掉一个假绿**：旧版 `--require-real-ids` 与 `--dry-run` 同时给时，`main()` 在打印完命令就直接 `return 0`，占位检查从不执行（`compliance_overlay.py` 原 377 行）——"彩排通过"其实是"彩排没跑"。0.5.10 起 dry-run 也执行同一道闸并返回退出码 20，并补了「缺署名行」这条（旧版 `credit=None` 静默通过，而署名是法定义务、`publish_registry.md` 已登记为阻塞项）。dry-run 也不再顺手创建输出目录。

## 4. 下批次固定动作（按阶段，可直接抄成 checklist）

- **G2 前**：每镜标 `h3_feasibility`（A 直渲 / B 设计即走确定性 / C 文字走后期叠层）；写「动作在首帧里读得清吗」一栏——读不清就改构图或拆镜，别指望 `no cut`。
- **G3**：签字前原生分辨率看 canonical；状态类验收项必须落盘裁图并跑 `g3_state_gate.py`；换帧同批更新 sha / 判定行 / 接触表 / plan 文本四样。
- **G4**：起跑前算性质变化（prompt_sha、keyframe_sha）；跑完先 `h3_cutdiff.py` 再 `h3_camera_lock.py`（后者内部 ORB→锚点自动择一）；判 FAIL 前看完 n(trim·fps)→n123；批次连跑避免中途重启（冷镜 3 倍代价）。**机检报 `unmeasured` 时不得记 locked，也不得记 FAIL**——那是「这一路测不出」，换路线定性（F28）。
- **插件发布**：本机 `unittest discover` 全绿之后必须再看 `gh run list --branch main`，CI 绿了才打 tag；「已入库 / 已装好」要按 zip、安装缓存、运行版本三处各自核字节，不能只查工作树（F29）。文档里每句「N 个用例全绿」都要写明解释器与依赖口径。
- **G5**：尾窗只改 timeline `duration`；改 plan `trim_seconds`/`beats` 是元数据修订，必须与 prompt_sha 记录分开归档（`prompt6_ep04_take2/`、`videos_manifest_ep04.take2.json` 是本轮的做法）。**改了 plan 的 trim 就必须同批改 shotlist 的 `duration`**，开剪前跑 `h3_window_align.py` 到退出码 0；有 overlays/subtitles 表的集数还要重算那些全局绝对秒。
- **G6**：编号/署名到位前不排产新一批 G4；只重出 0–3s 片头段与元数据，不重编全片。

## 5. 已验证无效，不要再试

- 同 seed 重掷「赌一次好的」；只加/删 negative；用 `no cut`、`the camera never moves` 之类否定句压住模型的切镜冲动（s013 take 2 已证伪）。
- 用连通域形状启发（长宽比、外接框填充率）判折叠/虚化区——F24。
- 用正/侧脸级联的 0 命中证明「画面里没有脸」——s010 有两张脸却 0 命中，远景小脸召回极低，它只能作为「不该出现脸」的弱信号。
- 把 280/448 宽缩略条带当面部判据——F23，细标记会被抹平，必须出原生分辨率面部裁剪。
