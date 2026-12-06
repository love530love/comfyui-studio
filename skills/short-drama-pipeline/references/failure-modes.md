# 失败模式库（本机产线实测）

每条按"现象 → 机制 → 最便宜修法"记录。新踩的坑先写这里，再改流程。

## F01 表情冻结

- 现象：H3 镜头里的人脸几乎不动，情绪与台词不符。
- 机制：单镜塞多个表演 beat，模型把表情平均化，输出接近冻结帧（对照实验：7 秒 9 beat 的峰值段 PSNR 37–42 dB，等于没演）。
- 修法：每镜一个 beat，2–3 秒一镜；情绪变化拆镜。

## F02 长镜拖沓

- 现象：文戏 8 秒以上仍无信息增量，观众快进。
- 机制：一个 beat 被拉长，画面没有变化，后段还容易漂移。
- 修法：同一 beat 内保留长镜时用运镜或台词推进；视频生成单镜不超过 5 秒，超出拆镜。

## F03 TTS 吞字

- 现象：ASR 复验缺少开头或结尾词，字幕还在但人声没了。
- 机制：激进的 silenceremove 或按窗口硬切会剪掉软起音与释音。
- 修法：采样级边缘裁剪（−48 dB、10 ms 帧、保留 0.12 秒头 / 0.18 秒尾），仅在超窗时用 atempo ≤ 1.3；每句生成后跑 ASR 复验。

## F04 字幕与配音不同步

- 现象：字幕已换句，人声还在上一句。
- 机制：配音实际时长超过字幕窗，剪辑按字幕切。
- 修法：分镜阶段按 4.5 字/秒估时长；生成后适配到字幕窗 + 0.2 秒；仍超就删字或拆镜。

## F05 原生音轨丢失

- 现象：H3 镜头环境声全无，只剩配音和 BGM。
- 机制：时间线只混了配音轨，没有把每镜原生音轨铺回。
- 修法：逐镜原生音轨按 −8 dB 峰值、首尾 40/60 ms 淡入淡出铺回；环境床在台词处侧链闪避。

## F06 削波与响度失衡

- 现象：对白峰值顶到 0 dB，或不同句子忽大忽小。
- 机制：各行独立增益叠加，没有统一峰值目标和末级限幅。
- 修法：对白窗峰值定在 −4~−6 dB，混音末级限幅 0.89；导出后抽检至少两个窗口。

## F07 相邻镜头漂移

- 现象：同场景相邻镜头的光影、站位、伤势对不上。
- 机制：每镜独立起关键帧，模型各自解释。
- 修法：同场景连续镜头用上一镜尾帧作下一镜首帧（`chain_from`）；换场景才重起关键帧。

## F08 台词三处不一致

- 现象：字幕、TTS 文本、分镜表里的台词各不相同。
- 机制：同一句台词存在三份副本，改动只同步了一处。
- 修法：以分镜表 `dialogue` 为唯一来源，TTS 与字幕都从它生成。

## F09 运动拖沓与起剪窗口错误

- 现象：每个 H3 镜头开头都在“准备动作”，人物迟迟不动，成片像慢放。
- 机制：所有镜头一律从源视频 0.0 秒起剪，剪进了模型建立镜头的低动态段；低动态提示词又让输出接近冻结。`ffmpeg -t` 还会在目标边界少 1 帧。
- 修法：逐镜算 96×168 灰度帧差，选平均动态最高的窗口；用 `setpts=PTS/speed` + `atempo=speed` 提速而不改目标时长，倍率写入 `refit_manifest.json`；低动态且非叙事爆点的镜头改静帧 + 推拉。输出用 `tpad=stop_mode=clone` + `-frames:v round(duration*24)` 精确闭合，不依赖 `-t` 截帧。

## F10 道具尺度与品类漂移

- 现象：500ml 奶茶被生成成巨型汽水杯、酸奶杯或带真实品牌的饮料；冰箱里混进瓶子、罐子、酱料。
- 机制：提示词只写 “clear cup”，没有给容量、封膜、吸管、标签比例和“只手大小”的参照；场景里的既有包装会被模型当成主体。
- 修法：写死 “normal 500ml sealed takeaway cup, flat dome lid, straw, small blank paper label about one third of cup height, roughly hand size”；negative 加 `oversized cup, soda cup, fast food cup, bottle, can, jar, yogurt cup, brand logos`。冰箱/货架镜头明确“只放同款杯”，生成后目检瓶罐与品牌，发现即重渲染。

## F11 角色标记与伤势漂移

- 现象：头盔白兔贴纸时有时无、持头盔的左右手互换、两颊多出伤、雨衣 037 丢失。
- 机制：每镜独立起关键帧；提示词只锁脸，没锁标志物、持物手和伤势数量，Qwen 会把参考图的疤痕扩散到两颊。
- 修法：先修参考图——参考图本身多疤或重复 037 时，所有派生画面都会漂移，必须先做单疤、单 037 的干净参考。贴纸位置写死为“只贴后壳”：正面镜头写 `front of the helmet completely blank, no sticker`，背面/3-4 背视角写 `back shell facing camera, white rabbit sticker on the back shell`；正面 prompt 绝不能出现“贴纸可见”。再锁 `left hand holding helmet / right hand empty`、`exactly one old healed scar on the right eyebrow to right cheekbone, both cheeks otherwise clear, no other injuries, no blood`、`037 clearly printed and clean on the back only`；H3 prompt 再写一遍。关键帧验收先看贴纸位置、持物手、单疤、037 四项，再看构图。近景擦除贴纸会改构图或加对侧疤，失败时改用自然单疤版本，不要人造疤。

## F12 真实品牌泄漏

- 现象：AI 在冰箱、货架、外卖包装上生成可乐/芬达/酸奶等真实品牌。
- 机制：模型先验倾向于可识别包装；只写 “no brand logos” 往往不够。
- 修法：生成前 negative 写明 `soda bottles, water bottles, beer bottles, jars, cans, yogurt cups, printed label text`，并指定“每杯都是同款空白标签”；生成后目检，出现品牌即重渲染。不要用后期打码掩盖，打码会破坏真实感并留下明显补丁。

## F13 生成模型烘焙 UI/文字

- 现象：直播界面、状态栏、弹幕条被直接画进关键帧或视频，中文字形错乱（如 “Onlte 115181”），后期无法直接使用。
- 机制：提示词描述了“透过直播屏幕看”等场景，模型把“直播 UI”当成画面内容；文字是生成模型的弱项。
- 修法：关键帧 prompt 明确 `No text, numbers or interface is drawn in the frame; the UI is added in editing`，negative 加 `text, numbers, interface, status bar, speech bubble, icons`。已烘入的 UI 用图像编辑去掉，再单独画透明 PNG 层（`{shot_id}_uionly.png`），剪辑时 ffmpeg `overlay` 合成；这样中文锐利、可改文案，也不随视频抖动变形。

## F14 等待器超时但任务仍在跑

- 现象：批处理报 `TimeoutError: ... not finished in 1800s`，但 ComfyUI 队列继续执行，稍后产物出现在 `output/`。
- 机制：等待器从“提交”开始计时，包含前面排队的时间；长任务或队列靠前插队时会先超时。ComfyUI 新提交可跳到已有 pending 之前，编辑任务会被 H3 大任务压住。
- 修法：超时只说明等待结束，不代表任务失败。先用 `/queue` 和 `/history/{prompt_id}` 核实，再检查 `output/{project}/` 是否已有新文件；有则手动拷贝并抽帧验收。重渲与轻量编辑分开排队：先清空编辑队列，再提交 H3，避免 H3 插队把编辑挤后。

## F15 TTS 清单文本过期

- 现象：字幕已改成新台词，成片里却听见旧音（本轮 s021 实际播放“第37杯，该你喝了。”）。
- 机制：TTS 清单按 id 缓存文本与秒数；改字幕时只改了时间线，没有重跑该行 TTS，manifest 仍保留旧文本。
- 修法：改任何台词后，逐行比对 `tts_manifest.json` 的 `text` 与时间线字幕，不一致的行必须用 `--only <id>` 重配；混音前用 ASR 抽验成片对白段，发现同音之外的整句不符即回查清单。

## F16 CPU TTS 内存不足段错误

- 现象：`generate_tts.py` 在 `loading IndexTTS2` 后直接 Segmentation fault（exit 139），无 Python 异常。
- 机制：ComfyUI 空闲时仍缓存模型，系统可用内存可能只剩 5–6GB；IndexTTS2 加载峰值超过剩余内存。
- 修法：先 `POST /free {"unload_models":true,"free_memory":true}` 释放 ComfyUI 缓存，确认可用内存 >20GB 再跑；同一失败不要连续盲重试。

## F17 剪辑脚本相对路径导致 concat 双拼

- 现象：ffmpeg 报找不到 `06_edit/ep01_cut_v3/06_edit/ep01_cut_v3/clip_...mp4`。
- 机制：`build_cut.py --work` 接受相对路径，写进 concat.txt 的条目相对 concat.txt 所在目录，被解析成重复层级。
- 修法：`--work` 一律传项目内的绝对路径；`--output` 仍可是导出目录内的文件名。

## F18 字幕安全区与播报重叠

- 现象：竖屏底部字幕被抖音 UI 遮挡；长系统播报压到下一句台词（本轮 s022 4.95s 压到 s023 0.68s）。
- 机制：ASS `MarginV` 过小；TTS 按原句字数生成，atempo 上限 1.30 后仍超出字幕窗。
- 修法：竖屏 `MarginV` 用到 250（768×1344 基准）；系统播报优先改写短句（“第38单，送到您家门口。”2.77s），不要靠极限变速硬塞；混音前核对 `语音起点 + 适配后时长 ≤ 下一句起点`。

## F19 幽灵脸/分身

- 现象：双人同框或背影转脸的镜头里，画面被半透明巨型脸覆盖，或镜内切成面部特写且脸里嵌小人（ep03 s008/s009 两次重渲均复现；ep02 s019/s020/s024 偶发）。
- 机制：多人 + 人脸语义在场时模型主动"补人物"，脸部被提示词强调或台词配正面大脸构图时更甚；换 seed、删负面句均不收敛。
- 修法：现状为能力边界，只能规避——G2 分级把多人大脸同框镜头改为分切单人镜；必须双人同框时去掉面部/疤措辞、只用身体锚点；受预算帽约束（3 takes 失败即转静帧），不做无上限盲抽。

## F20 否定枚举召景

- 现象：提示词写 "no windows and no street"、"the street stays behind the camera and out of frame"，背景反而漂成街边售货亭（ep03 s018 regen8）。
- 机制：阴性提及仍把对象带入注意力（命名即召唤），与全局 negative 词表叠加时更明显。
- 修法：删掉一切否定枚举，改正向列举需要的东西（"the dim station interior fills the background: green-painted counter, grey walls, grey metal shelves with black crates, fluorescent strips"）。

## F21 台词镜烧错字幕

- 现象：prompt 引号内普通话台词被烘焙成画面字幕，且内容错误（ep03 s009 regen8 出现"今天不弄你了"）。
- 机制：台词 + 正面清晰脸部构图被模型当成"字幕场景"处理，字形由模型臆造。
- 修法：台词镜避免正面大脸定格构图；出现即判 FAIL，不用后期擦除掩盖；连犯则按 F19 路线拆镜。

## F22 侧脸标记镜像

- 现象：人物侧脸朝画右的镜头里，解剖左颊的旧疤被画到可见的右颊上，且由淡色变成黑色井字或暗红爪痕（ep03 s019 从 n=2、s024 从 n≈61 起，关键帧本身干净）。
- 机制：角色锚点里的疤句对朝向不敏感，只写了"on the left cheek … (on the right side of the image when facing the camera)"。侧脸朝画右时可见颊是他右颊，模型仍把标记落实在唯一可见的脸侧上，颜色与形状再叠加"命名即召唤"。
- 修法：疤句按朝向裁剪——侧脸朝画右（可见右颊）时整句删除，只保留身体锚点；negative 不写 "missing scar"。ep03 regen10 用种子 7019/7024 单变量删句重渲，两镜可见颊全程干净，未出现反向缺疤问题。
- **ep04 补充（12-05）**：六段式路径下疤句是**锚点派生**的，`subject_definitions` = 锚点句 + plan `features`，plan 里一个字没提疤，编译出的 prompt 仍带 `one old pale healed scar on his left cheek`（`09_logs/prompt6_ep04/ep04_s018.spec.json`）。所以在 plan 里「删疤句」删不掉，删锚点又会破坏全系列连续性。正确修法是在该镜 `features` 写**朝向覆盖**（他转向自己的左、镜头只见右颊、可见颊是干净皮肤无疤无褶无印），并把「疤侧背开镜头」登记成 invariant（DD-17 会逐字核对它是否出现在 `detailed_description`）。朝向推导别猜：相机沿 −Y 看、画右 = 世界 −X，人物面朝机位且头转向画右即转向自己的左，**可见的是右颊**。

## F23 细标记在缩略条带上漏判

- 现象：G4 首判 PASS，事后放大才发现细疤类缺陷；280/448 宽的条带瓦片把单像素级线条抹平。
- 机制：判读用的接触表尺度低于标记本身的像素尺寸，肉眼不可见不等于不存在。
- 修法：脸部高度 ≥ 画面 15% 的镜，G4 判读必须另出**原生分辨率**面部裁剪（不放大缩略图）；侧脸定位用服装色块反查（黄色雨衣 HSV `(18,90,90)-(38,255,255)` 取包围盒上方头部带），正面人脸可用级联但侧脸会漏。

## F24 折叠态画不出折痕

- 现象：验收项写「纸对折两次」，Z-Image / Qwen-Edit 一律输出「亮平面上描出来的细线」，没有一次给出真实折体几何（ep04 s011/s018：7 个 take × 2 个引擎 × 7 种策略——动作句、结果句、画内尺度锚点、印刷网格负向、折叠边取景、道具参考图复制、换构图）。
- 机制：模型对"折叠的纸"的先验是**平面 + 线**，厚度与棱不在同一表征里；措辞与参考图都拉不出来。
- 修法：**层叠纸口（厚度）可画，折起的棱不可画**。验收判据改成"一摞的切口 + 顶面空白"，折纸语义交给 sfx（如 `两次折纸`）；残余线用确定性抹线（人工拟合面多边形 ∩ 灰>190 且饱和<34 闭 25px 腐蚀，`blackhat(椭圆15)>8` 且 `blur(灰,15)>=195` 选候选，Telea r3 半混 + 纸纹），不要排 GPU 轮次赌它。连通域形状启发（长宽、外接框填充率）在虚化区一律失效，别拿它当判据。

## F25 登记文本与像素相反（机检全绿）

- 现象：G3 判定行、prompt6 plan 文本、canonical 关键帧三者不一致而所有闸都绿灯——ep04 s011 旧行签 `PASS | 纸折两次、空白` 而当时晋升帧是平铺带格线的一张纸；s013 的 plan 句子按候选帧（正机位双人同框）写、`keyframe_sha256` 却仍绑 canonical 的过肩特写。
- 机制：sha 校验只证明"plan 绑的是盘上这张图"，不证明"plan 写的就是这张图"；判定行由人抄写验收项，措辞可以完全脱离像素。
- 修法：晋升/换帧必须同批更新 **sha、G3 判定行、接触表、plan 文本**四样并复跑闸；改 plan 前先原生分辨率看 canonical 本体；状态类验收项走 `g3_state_gate.py` 强制落盘裁图路径。闸本身也要防误报——`EVIDENCE_RE` 用 `[^\s|]+` 贪婪捕获会把中文注记整段吞成一个 token，真证据反被报缺失。

## F26 模型自己插入特写（镜头内部硬切）

- 现象：locked-off 正机位镜在 n16（ep04 s013）/ n51（s017）突然切成俯拍 macro；ORB 相机锁定同时报出 scale 0.005~1.4、rot 上百度的「漂移」。
- 机制：动作在首帧里只有几十像素时，模型把「让这个动作可读」当成构图目标，切镜是它唯一会的招。plan 的 camera 句已写 `no cut, no zoom, no tilt`，take 2 实测无效。
- 「改构图」这条也有陷阱（2026-12-05 ep04 s013 take 3 前置实测）：让编辑模型把正机位「往前挪一步」，它用**加一张虚焦前景桌**来兑现景近，前景上还多出一支无人握的笔——既破了「无前景遮挡」，又把「推近/切特写」的诱因重新画进首帧，比原帧更糟。更便宜的性质变化是**把动作幅度提到该景别可读**（`lifts a centimetre` 在 1344px 画幅里约 10px，低于模型可稳定表现的运动量；改成手与前臂整体抬离纸面、笔尖明显升到纸面上方再落下），零关键帧成本、不动 canonical sha。真要换景别就得逐项目检「前景遮挡 / 道具数量 / 手数」有没有被顺手改坏，别只看「是不是更近了」。
- **幅度补救的天花板已被实测封住（2026-12-05 ep04 s013 take 3）**：单变量提幅度后，硬切只从 n16 挪到 n17（差 102.1），但幅度本身**确实执行了**——切后插镜里笔尖明显抬离纸面再落下。结论：模型宁可切一个更近的镜头来完成「看得清」，也不肯在原景别里把动作做足。**约束力在景别，不在幅度**。所以幅度只该押一次；一次失败就转路线（换镜承担该拍点 / 降级为静帧 / 确定性手术），不要连押两次。
- 修法：先用相邻帧平均绝对差判硬切（`scripts/h3_cutdiff.py`，SKILL「G4 判读顺序」段有命令；本机基线正常 ≤8.6、硬切孤点 ≥87，阈值 20），**必须排在 ORB 之前**，否则会把切镜误读成相机运动。相机锁定本身用 `scripts/h3_camera_lock.py`：匹配点多 + 数值离谱走 ORB 仿射，匹配点少（ep04 s012 只有 22~28）说明是低纹理，脚本自动换成首帧四角 `matchTemplate` 锚点——两条路的阈值不同（ORB |dx|≤20/|dy|≤30，锚点 40px），因为低置信度角块本身就有量测噪声（s017 n32 在 conf 0.995 下仍位移 26px）。**该脚本只报越界，不判「推镜还是硬切」**：实测静态 s012 波动 0.002、切镜 s017 0.054、单调推镜 s021 0.102、切镜 s013 0.337——排序是反的，分不开，能分开的只有 cutdiff。cutdiff 干净而相机锁定报越界 = 推镜，按 `PASS(注)` 接受（ep04 s021），不是缺陷。处置走改构图或加大动作幅度（把动作推到本来就读得清的画面），不是加措辞。

## F27 拍点预算写短，动作被 trim 切在交付段外

- 现象：ep04 s018 take 2 判 FAIL「抽屉没锁、钥匙没转」，实际 n104 抽屉已合、n112 钥匙已转、n118 手已离开——验收内容全在 trim 3.5s（=n84）之外的弃用尾部。
- 机制：`beats[].end_s` 与 `trim_seconds` 是**不进 prompt 的元数据**（`build_detailed()` 只用 text/camera/at，beats 只参与 DD-15 闸），预算写短不会让模型做慢，只会让 G4 判「没发生」。
- 修法：判「拍点没发生」前必须看完 n(trim·fps)→n123 的尾部抽帧。节拍重排属于元数据修订，prompt_sha 不变、同源同验不破；真正的交付窗口在 G5 的 timeline `duration`（`build_cut.py` 从第 0 帧取 `round(duration*fps)` 帧）。五处窗口（plan / spec / shotlist / manifest / timeline）的对齐闸见 `scripts/h3_window_align.py`（SKILL「交付窗口对齐」段），ep04 落地当天就抓到 s017 与 s018 两条真漂移；背景见 `pipeline-retro.md` §3.2。
- **反向陷阱（比写短更贵）**：判 PASS 的窗口必须等于交付窗口。s018 take 4 的 PASS 判据覆盖 `[2,115]`（4.8s），而修 shotlist 之前它只 cut 3.5s→n84——「抽屉合拢、钥匙留在锁里」那半段根本不会进成片，等于用一段没人看到的像素背书成片。改 `duration` 还会平移其后所有镜的起点（overlays/subtitles 用全局绝对秒），有叠层表的集数必须重算。

## F28 机检「测不出」被当成通过

- 现象：`h3_camera_lock.py` 0.5.9 对一段纯色测试视频打印八行 `dx=+0 dy=+0 conf=1.000` 并判 `anchor_locked`、退出码 0；`--trim 0.08` 跑 ep04 s012 时窗口塌成 `used=[2,2] samples=1`，同样 `anchor_locked` 退出码 0（`09_logs/_cl_s012_collapsed_window.log` 是 0.5.11 复现后的 `unmeasured`）。
- 机制：两条不同的空转合成同一个布尔。① `TM_CCOEFF_NORMED` 对平板块自相关恒等于 1（分子分母同时退化），所以「完美锁定」与「这块背景没有任何可跟踪结构」在分数上同形；② 采样窗口里只剩一帧时 `for i in idxs[1:]` 根本不进循环，`moved` 恒空，「没有越界」被读成「通过」。均值还把参考帧算进去（自带常数 1.0），进一步抬高弱角块的分数；空切片更让 `np.mean` 产出 `NaN`，直接写坏 JSON 报告。
- 修法：新增第三种结局 `unmeasured`（退出码 1），由纯函数 `anchor_claimable()` 三条否决——所选角模板灰度标准差 < `--anchor-texture`（默认 3.0）、可比采样 < `--min-rows`（默认 2）、解码帧数 < 请求采样数；`prefer_anchor()` 保证可信拟合少于 2 帧时不进 ORB 段；均值剔除参考帧；无后续帧时返回 0.0 而非 NaN。门槛依据是实测：ep04 十三个镜头里最平板的被选角块是 s021 br（std **8.59**），次平 s001 tr 12.43，纯色块 0.00，所以 3.0 既能拦假绿又不会噤掉任何真镜头。
- 边界：`unmeasured` 只说明这一路测不出，**不等于**机位动了。要定性就换 `h3_cutdiff.py`（判切/推）或人工抽帧，别把 unmeasured 记成 FAIL 处置依据。同理「相机锁定通过」也不能反过来证明没切镜——锚点只看一块背景。
- 推广：任何「阈值型机检」都要区分 `pass` 与 `not measured`，否则样本不足、解码失败、空集合这三种情况会全部塌缩成绿灯。写这类脚本时把否决条件做成纯函数 + 单测（本例 6 个 `AnchorClaimTests`），不要散在打印分支里。

## F29 本地全绿 ≠ CI 全绿

- 现象：0.5.9 提交后 CI 四个 matrix 全红——`ERROR: test_h3_camera_lock … ModuleNotFoundError: No module named 'numpy'`、`Ran 116 … FAILED (errors=1, skipped=13)`（run 47535369042）；同一天我在本机 `.venv` 得到的是「整包全绿」，README 也就照抄了。
- 机制：CI 只 `pip install pyyaml`。那版测试把 `import numpy as np` 写在 `try: import cv2 / except ImportError` **之外**，保护只做了一半。缺依赖的测试模块在 unittest 里是 `unittest.loader._FailedTest`（ERROR），不是 skip，于是 0 个断言失败也能拖红全部组合。
- 修法：需要重依赖的测试模块统一写成 `try: import cv2 / import numpy as np` 同一个 `try`、失败时置 `cv2 = np = None`，再给每个 TestCase 类挂 `@needs_cv`（见 `tests/test_h3_camera_lock.py:7-15`）。发布链条上「本机 `unittest discover` 全绿」之后必须再看 `gh run list --branch main`，**CI 绿了才打 tag**；0.5.11 起已按此执行。
- 推广：文档里每一句「N 个用例全绿」都要写明解释器与依赖口径。真实差异不小——0.5.11 本机是 `Ran 141 … OK`（3.12 有 cv2/numpy），无 numpy 的 py311 是 `Ran 141 … OK (skipped=25)`，CI（cv2/numpy/Pillow/ffmpeg 全缺）是 `Ran 141 … OK (skipped=36)`，即 CI 只执行 105 个。同理，「已入库 / 已装好」这类交付断言要按 ZIP、安装缓存、运行版本三处各自核一遍字节，不能只查仓库工作树。

## F30 链式脚本的 `---` 写成行内，三镜塌成一镜脏镜

- 现象：2026-12-06 order37 ep04 P1 链式实验提交 3 block（`59139162` 前的 `d2084cf0`），ComfyUI 日志只报 `shot 1/1 (141f @ 768x1344)`，跑了 141 s 后被中断；提交本身返回成功，没有任何报错。
- 机制：`_parse_script` 用 `re.split(r"(?m)^---\s*$", text)`（`h3_multishot_utils.py:540`），分隔符必须**独占一行**。用 `"---".join(blocks)` 拼出的 `…camera.---The two men…` 匹配不到边界，于是整段文本（含两处字面 `---`）被当成**一个** prompt 送进模型。所以代价不是「少生成两镜」，而是「用一份被污染的单镜 prompt 生成一整镜」——比直接失败贵得多。`shot_count=0` 时块数直接决定 `n`（`:2367-2368`），块塌了 `n` 也塌，节点完全静默。
- 修法：拼接固定用 `"\n---\n".join(blocks)`；提交前用**插件自己的**解析函数离线断言一次（`len(_parse_script(script))` == 期望块数，一行就够）；提交后 30 s 内在日志确认 `shot 1/N` 的 N 等于期望值，N 不对立即中断——`/interrupt` 是 POST，urllib 不带 body 会退化成 GET 拿到 404。
- 推广：任何「靠文本约定分块」的节点，提交侧都要做一次与执行侧同源的解析断言。提交返回 prompt_id 成功只证明图被接受，不证明脚本被正确理解。

## F31 「G4 收口」只有接触表，没有落盘判定：判读随会话一起蒸发

- 现象：`g4_verdict_gate.py` 首跑 ep01/ep02/ep03，24 镜全部报「无判读记录」，而这三集都有成片（ep03 的 `04_video/ep03/` 有 13 个 mp4），台账记忆写的是「ep03 G4 收口 13/13」。
- 机制：三条候选记录面其实都没承载过判定。`G4_QC.md` 只有 ep04 有；`09_logs/videos_manifest_ep03.json` 的字段是 created/fps/frames/keyframe/keyframe_sha256/mode/model/prompt/prompt_id/seed/trim_seconds/video/video_sha256/vram_peak_mib/wall_seconds——**没有 verdict 字段**，它是溯源账本而不是判读台账；`09_logs/ep03_qc_notes.md` 首行标题是「ep03 **G3** 逐镜目检台账」。所谓「收口」是 `g4_closeout_ep03.py` 重写了 manifest、shotlist、尾帧接力图与 `G4_BOUNDARY_CONTACT.png`，它一个字判定都不写。
- 代价：判读只存在于当时那个会话的上下文里。换会话、换人、甚至同一人隔一天，都无法回答「这一镜凭什么算过」；G5 之后也无法回溯成片里的某条缺陷由哪一镜的哪条结论背书。收口脚本跑成功 + 产出一张接触表，被读成了「有判定」。
- 修法：签核约定从 ep04 起落在两个面——`04_video/epNN/G4_QC.md` 的 `## epNN_sNNN（…）— 判定` 小节与 `09_logs/**/epNN_sNNN*_verdict.json`，`g4_verdict_gate.py` 只认这两面并核证据文件是否真在盘上。ep01–ep03 要么按当时结论补写 `G4_QC.md`（判定 + 证据路径），要么显式标 legacy（与 `consistency_ledger.py` 对 ep01 的 legacy 口径一致），不得继续沿用「已收口」的说法。
- 推广：任何「某阶段已完成」的断言，先指出哪一份文件、哪一个字段承载了这个判定。没有字段承载的完成状态，等于没有完成状态。

## F32 成片根本没有音轨，`delivery_qc` 照样报 PASS

- 现象：2026-12-06 ep04 G5 v2（`07_exports/ep04_video_v2.mp4`）跑 `delivery_qc.py --profile house_vertical`，结果是 `PASS`，7 项通过、2 项 SKIP。而这条片子是用 `"-movflags","+faststart","-an"` 出的，**一个音频流都没有**——老K 审片提的「缺脚步声/布料摩擦」当时还没有资格被提，真实状态是整条音轨不存在。证据：`09_logs/_delivery_qc/ep04_v2_house.json` 的 `audio_stream` 明细写着 `no audio stream; loudness/silence skipped`，`loudness` 明细是 ffmpeg 的 `Output file does not contain any stream`。
- 机制：`spec_checks()` 在 `audio is None` 时发 `SKIP`，而汇总口径是 `if counts["FAIL"]: FAIL elif counts["WARN"]: WARN else: PASS`——SKIP 既不计 FAIL 也不计 WARN，于是「没测」在总判定上和「测过且合格」同形。这跟 F28 是同一个病，只是换了层：F28 是机检把「测不出」当通过，本条是**交付闸**把「整条轨缺失」当通过。pre-delivery 闸的语义是「不达标就别发」，缺音轨正是最该拦的一项。
- 修法：`delivery_qc.py:263-266` 改成 `audio is None` 直接 `FAIL`（detail `no audio stream: a silent master is not deliverable`）并 `return checks`，不再往下测响度/静音。测试同向改：`tests/test_delivery_qc.py::test_missing_audio_fails` 断言 `FAIL`。代价是已知会影响历史数据——任何静音成片从 0.5.13 起退出码从 0 变 20，先出有声版本再跑闸。
- 推广：凡是「可选输入 + 缺失即跳过」的检查，都要按**这份产物的交付定义**判 SKIP 还是 FAIL。音轨对中途的静帧测试片是 SKIP，对最终成片是 FAIL；同一个字段值在两个阶段含义不同，就必须在闸里写清它守的是哪个阶段。

## F33 主观审片项没量化就选修法，三个选项共享一个假前提

- 现象：老K 报「s013 的 101 帧尾部全黑，硬切→黑屏(1-2秒)→硬切」，并给了 A trim 1.4s / B 黑屏段叠化 / C 补拍插入镜三个选项。逐帧量测（`04_video/ep04/qc_g5_v1/find1_s013_delivered_bottomband.png`、`findings_sheets.json`）：交付段最暗帧 luma **92.3**，clip 内 **92.4**，`black_frames_luma_lt10 = 0`——**全片没有任何一帧接近黑**。真实缺陷是段内 n17 处一次硬切（相邻帧平均绝对差 **101.5**，本基线硬切孤点 ≥87）以及切后那一段被模型烧进去的拉丁伪文字。
- 机制：三个候选修法都建立在「有一段黑屏」这个未核实的描述上。A 想裁掉的黑段不存在（裁 1.4s 只会砍掉有效表演）；B 想叠化的目标不存在；C 要花一次 GPU 补拍去盖一个不是黑的东西。真正的成因（段内多切一刀 + 伪文字）三条都不解决。描述性审片词（「全黑」「闪烁」「不见了」）在没抽帧前是**假设**，不是观测。
- 修法：审片项先转成可判定量再谈处置——黑屏用 luma 阈值数帧，跳变用 `h3_cutdiff.py` 的相邻帧差，反光/道具存在性用比例带内像素占比（本例 s018 玻璃反光 16.4%→11.4%→14.7%，属自行恢复的高光凹陷，不是消失）。量测否掉原描述后，改用**事前就写好的第四处置**：s013 降级为 canonical 静帧（`video: false`），零 GPU、时长不变（v1/v2 同为 80.291667 s），段内尖峰从 23 降到 22、只剩两条边界切。
- 推广：外部审片意见的正确响应是「先量测、再处置」，不是「从给出的选项里挑一个」。选项是报问题的人想象中的解空间，通常不包含真正的最便宜解。本轮还顺带否掉了我自己的一个假设（「尖峰是 `CAP_PROP_POS_FRAMES` seek 造成的量测假象」——顺序解码复核后尖峰仍在，seek 说被证伪），说明作者本人的解释同样要先量测。

## F34 链式多镜块间显存不回收，第二块每步慢 30–40 倍

- 现象：2026-12-06 ep04 P1 三段链式（`59139162`，`H3MultishotSampler`，141f/768x1344/euler/beta/14 steps）。块 1：11:44:22 起采，14 步用了 11:31（**49.4 s/it**），12:03:32 存 `shot_00002_.mp4`（含前置加载共 22m53s）。块 2：12:09:47 起采，68 分钟只走到 **2/14**，tqdm 自报 1611→2034 s/it、剩余 6h47m。GPU 100% / 1950 MHz / 173 W，是在算，不是卡死。
- 机制：块 1 的日志是 `[H3Multishot] TE evicted; 20.9 GB free for the DiT`，块 2 同一条只报 **7.1 GB**。差的那 ~14 GB 在块间没有被回收：块 2 之前依次是 VideoVAE 解码（11:58）、AudioVAE（12:02）、TE 重载 25882 MB staged（12:03）、又一次 VideoVAE（12:09），TE 虽然「evicted」，DiT 可用头部只剩四分之一。另外 `[H3AutoReserve] raising the reserve 16.9 -> 19.0 GB so ~18.7 GB of weights stream` 只在块 1 出现一次，块 2 没有再适配，于是 19 GB 的流式预算压在 7.1 GB 的真实头部上 → 每步几乎全部权重往返 CPU。证据：`user/comfyui_8888.log` 行 1307 与 1323 的上下文。
- 更正我在 0.5.12 写下的归因：当时把 20.9→7.1 归给「同卡驻留进程（`llama-server`、桌面端 ChatGPT）」。这条**已被证伪**——那两个进程从 03:27 / 04:00 就在跑，块 1 读到 20.9 GB 时它们同样在；11:40–12:10 窗口内新增的只有 chrome / WorkBuddy 子进程，没有能吃掉 14 GB 显存的。驻留解释连「同一作业内前后差 14 GB」都说不通，成因只能是块间状态没有释放。
- 代价不止是慢：`/interrupt` 生效（`Processing interrupted` → `Prompt executed in 01:37:15`）后，13:17:45–13:17:53 系统日志出现 **12 条 `nvlddmkm` Event ID 13**，紧接着 `main.py` 退出——out 日志走到资产 seeder 扫描就断了，err 日志没有任何 Python 异常。看门狗 13:19:21 重新拉起（冷启动 4–10 min）。驱动报错与中断收尾同时发生是强相关、不是已证明的因果，但一次链式实验的净收益是「一块都没出 + 服务重启」，这个风险/耗时比本身就足以否掉链式路线。
- 修法：24 GB 卡上**不要用链式多镜出片**，继续走每镜独立提交 + 尾帧接力（现有 per-shot 链路 ~22 min/镜，链式块 2 起是它的 30 倍以上）。要做接续性实验就先把块间驻留查清楚：`save_every_shot` 之外还有谁持有上一块的张量。若仍要跑长链，必须给看守设 limit，并把「块 2 的 `free for the DiT` < 10 GB」当作中断条件——这个数值在采样开始前就打印，不必等一步跑完才发现（本例一步 2000+ s，等一步就是半小时）。
- 推广：链式/延续型采样器的成本不能按「块数 × 单块耗时」估。要在**第二块**上实测每步耗时，因为共享的那份驻留只有第二次才暴露；判断依据是同一条 `free for the DiT` 日志在块间的数值变化。同理，任何「A 比 B 慢是因为机器上还有别的东西」的解释，都要先查那些东西在 A 和 B 两个时刻是否**都**存在——否则它解释的是差值，却被当成了常量。

## F35 G4 闸拿「有没有成片」当唯一交付形态，把静帧镜整批误判成未产出

- 现象：2026-12-06 ep04 跑 `g4_verdict_gate.py --project . --episode 04`，exit 1、阻断 13 镜，其中 9 镜报「无判读记录且 ep04 下无该镜成片 → 尚未产出」。但 shotlist 有 12 镜 `video: false`，12 张 canonical 静帧全在盘上，`03_keyframes/ep04/G3_QC.md` 逐镜判定 24/24 是 PASS/PASS(注)，而且 `07_exports/ep04_video_v2.mp4` 正是用这些静帧拼的（`build_cut.py` 的 `still_clip` 分支）。真实阻断只有 s017 一镜。我还在 05:40 的军团通报里把「阻断 13 镜、ep04 依旧不可发布」播给了全队——闸的缺陷被当成了产线的缺陷。
- 机制：闸对「交付物」只有一个假设：每镜都得在 `04_video/epNN/` 有一个 mp4/mov（`find_takes`）。G4 的两个记录面（verdict JSON、`G4_QC.md` 的 `## epNN_sNNN（…）— 判定` 小节）都是围绕视频 take 建的，静帧镜天生没有 G4 记录，于是「没有成片」和「没有判读」在闸里同形，`else` 分支一律按未产出处理。`check_continuity.py` 早就写了 `if not shot.get("video"): continue`，G4 这一路漏了同一个标志位。
- 修法：0.5.15 给闸加第三路——`video: false` 的镜按**交付物**判读：canonical 静帧必须在盘上，`G3_QC.md` 逐镜判定必须在词表内且为 PASS、依据列非空；行里点名了证据文件就必须能在盘上解析到（点名却找不到比没点名更糟），一个都没点名只警告，因为 G3 的证据文档规范归 `g3_state_gate.py`。同镜若另有视频判读记录，降级为警告并提示确认剪辑没引用那条 take。ep04 复跑：24 镜（视频 12 / 静帧 12）→ 放行 23、阻断 1（`ep04_s017` 的 G4 小节最新判定 FAIL，处置是 trim 3.0→2.0 的零 GPU 手术）。测试新增 8 例（`tests/test_g4_verdict_gate.py`）。
- 推广：闸的判据要来自**这一镜的交付定义**，不是来自某一个阶段的产物目录。凡是「找不到文件就报未产出/未签核」的分支，先问「这个镜头在这条产线上本来该以什么形态存在」。反过来更危险：如果静帧镜在 `04_video` 里翻到一条废弃旧 take 就被当成已交付——同一个标志位既能造成误杀，也能造成误放，两处都得按 `video` 分流，不能只修一侧。

## F36 条带按整片均匀取帧，短交付窗内几乎落在采样点上之外

- 现象：2026-12-06 转录 ep03 G4 时给 `ep03_s020` 做交付窗接触表：124 帧整片取 9 帧的老条带，在 n2–n96 的交付窗内只有 6 个采样点；改成窗内 17 帧采样（`09_logs/_qc_ep03_g4/s020_window_n2_96.png`）才看得出那是一次连续推镜，而不是切镜。同一批逐帧量测（`09_logs/_cutdiff_ep03_all.json`）里 `ep03_s007` 交付窗 n2–n48 的窗口峰值 **3.29**，整片峰值 **15.71**——交付段只占全片最大帧差的五分之一，能量在我裁掉的尾段。
- 机制：硬切是**孤点**。ep04 实测 s013 = 105.4、s017 = 87.8，而邻域基线 <9；孤点只持续 1–2 帧。整片均匀条带的步长约 124/9 ≈ 14 帧，按概率要漏掉八成以上的孤点，短 trim 镜（窗 46 帧）里更是只余 3–6 个采样点。所以「条带上没看到跳变」是一句**采样声明**，不等于「交付窗内没有跳变」——这正是 F28 的另一个变体：拿测不到当测过。
- 修法：判硬切一律用 `h3_cutdiff.py --start 2 --trim T --threshold 20` 在**交付窗内**逐帧跑（本批 13 镜结果 `spikes: []`、`cut_in_used: false`、exit 0）；条带只当缩略图用，需要视觉佐证时在窗内取帧，不要复用整片条带。
- 推广：量级贴近阈值时（s020 窗口峰值 19.67，未过 20）不能只比大小，要比**形状**：峰/邻域均值比 s020 只有 1.16–1.58，且 ≥0.6×峰 的连续段长达 38/95、48/95、57/83 帧——平台 = 快速运镜，孤点（比值 ≥10、连续段 1–2 帧）= 切镜。据此 s020 记 `PASS（注）`（连续推镜致 ORB 拟合崩塌，非切镜），不是 FAIL。任何「相邻帧差 / 一阶导」类判据都适用这条：幅值定候选，形状定性质。

## F37 G3 关键帧裁决与 G4 视频裁决共用 schema，jid 折叠后互相顶替签字

- 现象：ep03 补写 `G4_QC.md` 之后闸仍阻断 3 镜——`最新 take 判 FAIL_FIX（ep03_s003_fix6_verdict.json）`、`FAIL（ep03_s008_fix1_verdict.json）`、`FAIL_REGEN（ep03_s009_regen6_verdict.json）`。这 3 份是 12-01/12-02 的**关键帧候选**裁决（`decision: surgery/regen3/regen7`、带 `surgery_hint`、findings 指到 `_crops/…/*_full_1x.png`），跟视频 take 无关。方向反过来更危险：同一目录里还有 `ep11_s011_regen2`、`ep12_s016_regen2`、`ep14_s017_regen1`、`ep16_s017_regen1` 这类 PASS / PASS_NOTE 关键帧记录——只要那镜是 `video: true` 且没有更新的 JSON，闸会给一条从未签过字的视频镜直接发绿灯。可复现测试 `test_keyframe_verdict_cannot_clear_an_unsigned_video_shot` 在修复前就是 exit 0。
- 机制：`load_verdicts` 只认 `{jid, verdict, findings}` 这套 schema，`shot_key()` 把 `ep03_s003_fix6` 折成 `ep03_s003`，于是两个阶段的记录进同一组，再按 mtime 从新到旧取「最新 take」。关键帧阶段和视频阶段都用 `fixN` / `regenN` 后缀，文件名与 jid 都没带阶段信息，落盘更晚的关键帧文件自然压过 md 里已签字的视频判定。实测盘上 **64/64** 份 verdict JSON 全是关键帧记录，**没有一份正文点名任何 mp4**——也就是说这个采信面今天被污染的比例是 100%，只是恰好都指向了图片。
- 修法：0.5.16 给采信加绑定判据——verdict JSON 必须**点名该镜的交付 take**（`videos_manifest.json` / `videos_manifest_epNN.json` 里的 `video` 文件名、`video_sha256` 或 `prompt_id`）才算视频判读；该镜没有清单记录时退化为「点名了本镜任一成片」。绑不上的不进采信面，逐条 WARN 写清是「没点名成片，疑为 G3 关键帧候选裁决」还是「点名的是废弃版本」，由 md 记录恢复权威；mtime 只在绑定到交付 take 的记录之间排序。复跑 ep03：24 镜放行 24、阻断 0、exit 0，4 份关键帧 JSON 全列为 WARN；ep04 仍 24/24 exit 0。测试 +5 例（两个方向各一条，另三条守住「绑定成功的 JSON 仍然一等有效」，防止把修复做成「一律只认 md」）。
- 推广：schema 相同不等于口径相同。跨阶段复用的结构化记录，必须带一个能**指回本阶段交付物**的字段（take 文件名 / sha / prompt_id），否则折叠键 + mtime 会让上一阶段的记录替下一阶段签字。凡是「按最新落盘时间取判定」的逻辑，先问一句「这批同 schema 的文件里，有没有别的阶段产出的东西长得一样」——本例答案是 100% 一样。


## F38 给成片补色彩标签，ffmpeg 顺手把像素改了

- 现象：2026-12-06 ep03 画面母带 `delivery_qc` 报 `color_tags` WARN（三项缺失）。在收尾 pass 加 `-color_primaries bt709 -color_trc bt709 -colorspace bt709` 重导后标签齐了，但拿全片 `framemd5` 与补标签前对齐比较：**1920 帧里 167 帧哈希变了**，连续区间 n1–n167；单帧复核 99.4% 像素有位移，最大差 26/255（`09_logs/_qc_ep03_g4/fmd5_v{4,5}.txt`、`cmp_v4.png` vs `cmp_v6.png`）。也就是说为了修一条元数据 WARN，我把一版已经逐镜签过字的画面悄悄换掉了，而 ffprobe 上看不到任何异常。
- 机制：这条陷阱只在**重编码**路径上成立。输出侧的 `-colorspace` 是**声明**，不是纯打标签：帧要走 swscale 进编码器，当解码出的帧属性与声明值不一致时 ffmpeg 自动插入色彩矩阵转换（源按 unspecified/bt601 解释 → 目标 bt709），YUV 数值真的重算。它只在被判定需要转换的那段素材上发生，所以差异是连续一段（n1–n167）而不是全片——比"全片都变"更难发现。同一次实验里只加 `-x264-params colorprim=bt709:transfer=bt709:colormatrix=bt709` 的两个版本（v5 vs v6）帧哈希 **0 差异**：它只写 SPS VUI，不建滤镜图之外的像素路径。对照组：`-c:v copy` + 同一组 `-color*` 参数**不动像素**（根本没有帧处理链），mp4 muxer 会写一个 `colr` box，ffprobe 在 VUI 未指定时改读容器标签——所以 `delivery_master.py` 的 `COLOR` 常量是正确的，不要"顺手"照搬到收尾编码。两条路径都能让 `color_tags` 过，机制不同：VUI 写进 SPS（v7 的 `colr` box 计数为 0），或容器 `colr` box（copy 路径）。
- 修法：收尾编码只用 `-x264-params colorprim=bt709:transfer=bt709:colormatrix=bt709` 写 VUI，删掉输出侧三个 `-color*` 参数（`order37/09_logs/build_cut.py` 收尾行已改，附注释）。`delivery_qc` 读的是 ffprobe 的流字段，VUI 一样能过。判据：**任何"只改元数据"的重编码，必须先跑前后两版全片 `framemd5` 对齐比较，差异帧数必须为 0**，否则那是一次未签字的画面变更。
- 推广：凡是"补/改容器或流字段"的 ffmpeg 步骤（色彩标签、`-r`、`-pix_fmt`、`-vf` 复用），都默认它有像素副作用；用帧哈希证明没有，而不是用 ffprobe 证明有。更一般的一条：**修 WARN 之前先问这个 WARN 是不是在替你挡更大的坑**——这里真正该改的是标签写法，不是拿像素去换标签。

## F39 屏幕合成层用 PIL，却抄了 cv2 的通道转换，橙色图标全变蓝

- 现象：ep03 s015 的通知图标块、s001 的「回放」徽标本应是橙色，v1 导出里全渲染成蓝色。像素看起来"有颜色、不透明、位置对"，缩略图层完全看不出是 R/B 互换。
- 机制：同一条产线上有两套叠层写法。`make_overlays.py` 走 cv2（帧是 BGR、`cv2.imwrite` 落盘），叠层前必须 `cv2.cvtColor(np.array(patch), cv2.COLOR_RGBA2BGRA)`；`make_overlays_ep03.py` 走 PIL（RGBA 层，`layer.save()` 自己写 PNG），通道序已经是对的。新镜照抄旧镜的 helper 就把那次转换一起抄了过来，R/B 静默互换。`make_overlays_ep04.py` 有同一处交换，只因该集没有饱和色才没暴露（已登记待清）。
- 修法：`paste_quad` / `paste_flat` 不再做 `COLOR_RGBA2BGRA`（见 `order37/09_logs/make_overlays_ep03.py`）。写叠层时先确认落盘通道：cv2 管线才转 BGRA，PIL 管线保持 RGBA。验收必须带一个饱和色元素（橙/红 chip 或徽标）并放大到 1:1 看，别靠缩略图。
- 推广：跨"同一作者的两条相似流水线"复制代码时，先对齐**边界约定**（通道序、色彩空间、落盘器）而不是函数体。凡是"红蓝互换/肤色发青"这种症状，一律先怀疑通道序，再怀疑调色。

## F40 屏上合成靠目测定四角：半覆盖、硬卡片、漂移露边，三镜三轮才收敛

- 现象：ep03 首轮导出三处叠层全废。s001 面板只盖住半块玻璃，黑框里露出生成原图的薄荷色屏；s023 渐暗是一片硬边黑四边形，压在机身边框上，底部还露出一条没盖到的亮边；另在 abs 74.50 出现 0.2 s 纯白空屏（文字层 `end=74.4`，渐暗 `dim_at=74.6`，中间无人覆盖）。
- 机制：①缩略图目测边界不可信——把 768×1344 缩成网格里看，屏幕右缘我两次估成 760，实际量测在 546–553（s001）与 578–585（s023）。②H3 视频镜带漂移，同一块玻璃在镜头内位移十几像素，所以硬边遮罩在合成后必然在某几帧露出亮边或切成"浮在机身上的卡片"。③面板尺寸对不上玻璃四角时，`getPerspectiveTransform` 只做拉伸，不会替你把内容铺满。④时间轴层与层之间不检查衔接，`end` 与 `dim_at` 各写各的。
- 修法：量测用**连续黑段探针**，不用眼睛：`_probe_runs.py`（静帧某行/某列的最长暗段）、`_probe_dim_edges.py`（在渐暗窗内取本地 3.1/3.5/3.95 三时刻，取三条都暗的段作为漂移后的真实玻璃界）。四角内缩到量测线，遮罩改 `feather_quad()`（fillPoly + GaussianBlur，blur=61、alpha=250）软边，面板按量测四角重排为整块玻璃尺寸（320×455）。衔接用一条判据：**同镜的层窗末端必须等于该镜 `dim_at`**（s023 `end` 74.4→74.6）。
- 推广：一切"把图形贴进画面里的屏幕/纸面/招牌"都同一套流程——探针量界 → 内缩 → 软边 → 抽多时刻复核，不能只在这一镜的第 0 帧看。屏幕越斜越不能硬映射透视文字（house 规则：斜面屏只做 in-frame 图形）。补一层之前先量它该覆盖的真实范围；"看着差不多"在这条产线上每一轮都要重付一次全片导出。
