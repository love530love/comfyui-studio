---
name: short-drama-pipeline
description: 漫剧/短剧集从创意到成片的文件化流水线：导演组分工、场/节拍/镜分解、角色与妆造/道具连续性状态机、分镜表、关键帧、视频镜头、配音字幕、剪映导出与发布登记；含时长闭合、单镜单节拍、尾帧接力、连续性机检与失败模式库。当用户要求"做一部漫剧""批量创作剧集""组织多 agent 分工写剧本/分镜""控制角色/妆造/道具跨镜一致性"时使用。
---

# 漫剧制作流水线

## 产出目标

竖屏漫剧，单集 60–90 秒，15–25 个镜头。两种成本模式由总导演在 G2 冻结：低成本模式用关键帧 + 剪辑运镜承担叙事，视频镜头 3–5 个；H3 全镜模式（本机《第37单》）视频镜头 12–16 个，必须在 shotlist 写 `video_target`。

接手整条产线或排新批次前，先读 `references/pipeline-retro.md`：它是 ep01–ep04 的账本、五条已被像素证实的结论、产线自身的三个缺陷（§3.1 判读工具沉淀在剧集目录、§3.2 交付窗口没有对齐闸、§3.3 排产先扩量后打通发布；前两条 12-05 已补上 `h3_cutdiff.py` / `h3_camera_lock.py` / `h3_seq_crop.py` / `h3_window_align.py`），以及「已验证无效、不要再试」的清单。单条失败现象查 `references/failure-modes.md`（F01–F66）。

## 目录契约

所有产物写在 `<drama_root>/<project>/`，禁止把生成物留在 ComfyUI 的 `output/` 里当交付物。

`drama_root` 来自 `~/.comfyui-studio/config.json` 的 `drama_root` 字段，由 `scripts/setup.py --drama-root` 写入；未配置时使用 `~/ShortDramas`。下文路径均相对项目根目录。

```
<project>/
  00_brief.md                 一句话卖点、受众、平台、集数、单集时长、红线
  01_series/
    bible.md                  世界观、人物关系、时间线、伏笔表
    episodes.yaml             分集大纲：钩子 / 反转 / 结尾悬念
  02_characters/<name>.md     角色卡（格式见 comfyui-image 技能）
  03_keyframes/
    ref/                      角色定妆参考图
    epNN/shotNNN.png          关键帧
  shotlist/epNN.yaml          分镜表（schema 见 references/shotlist-schema.md）
  04_video/epNN/shotNNN.mp4   视频镜头（仅爆点）
  05_audio/epNN/              配音、音效、BGM
  06_edit/epNN/               剪映草稿与工程
  07_exports/epNN.mp4         成片
  07_exports/delivery/        平台交付派生（音频归一 + bt709 标签，视频流不重编）
  08_publish/epNN.md          标题、封面、话题、发布状态
  09_logs/agents.md           各 agent 的产出、验收、返工记录
  09_logs/_delivery_qc/       交付 QC 报告（JSON + Markdown）
```

## 阶段与负责人

| 阶段 | 输入 | 产出 | owner |
| --- | --- | --- | --- |
| 1 策划 | 用户意图 | `00_brief.md`、`01_series/bible.md` | 总编 |
| 2 大纲 | brief + bible | `01_series/episodes.yaml` | 总编 |
| 3 角色 | bible | `02_characters/*.md` + 定妆图 | 角色设计 |
| 4 分镜 | 单集大纲 + 角色卡 | `shotlist/epNN.yaml` | 分镜 |
| 5 关键帧 | 分镜 + 角色卡 | `03_keyframes/epNN/*.png` | 美术（comfyui-image） |
| 6 动态 | 分镜中标记 `video: true` 的镜头 | `04_video/epNN/*.mp4` | 动效（comfyui-video） |
| 7 声音 | 分镜台词 + 成片节奏 | `05_audio/epNN/` | 配音 |
| 8 剪辑 | 关键帧、视频、音频 | `06_edit/`、`07_exports/epNN.mp4` | 剪辑 |
| 9 发布 | 成片 + 发布登记 | `08_publish/epNN.md` | 运营（需授权） |

**阶段门禁**：上一阶段没有通过验收，下一阶段不得开始。验收标准写在每阶段文件末尾的 `## 验收` 段，由非产出者检查。

**导演组帽子**：以上阶段按帽子执行，编制、RACI、D-2→D+1 节奏见 `references/director-team.md`。核心是同一批人戴不同帽子，同一交付物不能自写自验。场记/连续性监理（SD-QA 帽）在 G2–G4 有单项否决权：状态契约不闭合，该镜不得进入下一步。

**分解粒度**：集 → 场（同一时间+地点）→ 节拍（一个表演 beat）→ 镜（一个镜头契约）→ 生成单元（模型/seed/参考/帧数）→ 任务卡（owner/输入/输出/验收/回退）。每一层都要写清"进状态/出状态"，不允许在剪辑点之间悄悄改变角色、妆造或道具。

## 多 agent 协作规则

1. 每个 agent 只写自己 owner 的文件；跨阶段修改先写 `09_logs/agents.md` 再改。
2. 开工前先读 `09_logs/agents.md` 与目标文件当前内容，禁止基于旧快照覆盖队友成果。
3. 大文件分段落盘：每完成一集/一场就写盘，不要攒到最后一次性输出。
4. 汇总者（总编）负责冲突裁决；同一字段两个版本并存时，以 `episodes.yaml` 的当前版本为准。
5. 角色/镜头 id 一旦分配不得复用；删改要保留 `deprecated` 记录。

## 编剧硬规则（高引爆点）

- 前 3 秒必须出现冲突、异常画面或一句钩子台词，禁止用环境空镜开场。
- 每 15 秒至少一次信息增量或小反转；单集只讲一件事。
- 结尾必须是未解决的问题（悬念）或反打，不做圆满收束。
- 反转要可回溯：前文至少埋一个可被观众重看时发现的细节，写进 `bible.md` 的伏笔表。
- 台词短句化，单句不超过 18 字，方便竖屏字幕与配音。

## 连续性状态机（ep02 起强制）

完整规则、状态变量与 AI 失败对策见 `references/continuity-control.md`。最低要求：

1. **单一事实源**：角色卡 > `01_series/continuity/contracts.yaml` > 分镜 prompt；三处冲突先改上游，禁止在 prompt 里就地打补丁。
2. **每镜写状态**：`state` 按角色分组，未写变量继承 `scenes[].state_defaults`；合法取值在 `contracts.yaml`。
3. **变化必须被看见**：`cut`/`chain`/`insert` 不允许状态变化；摘头盔、换手、换装、添伤必须用 `state_change` 镜，跨时间/地点用 `time_jump`，并写 `transition.motivated_by`。
4. **不越轴**：同场 `axis_side` 固定 A 或 B；翻转必须配中性镜或新场。同场运动方向不得无故反转。
5. **Prompt 锁**：角色锚点逐字复制进 `prompt`，`contracts.yaml` 的 `forbidden_positive` 不得正向出现在 `prompt`；`present` 道具必须有道具锚点。
6. **三道图检**：G3 关键帧接触表、G4 视频首尾帧边界表、G5 成片切点对账；机检脚本只负责契约与拼图，签字仍由人做。G3 签字时逐镜产出**动态风险卡** `g4_watch`（复合件位置、握持关系、台面/背景陈设、道具颜色），G4 判读先核对风险项——静态合格的复合件常在动态暴露。
7. **状态类验收项要取证**：验收句里含操作状态（折/锁/转/拉开/盖住/拧…）的镜头，G3 判定行必须给出**落盘裁图路径**，不接受把验收项抄一遍当理由；由 `g3_state_gate.py` 机检。
8. **G4 投入顺序按锚点镜排**：一集最难最贵的那镜（高潮/反转镜）先渲先判，锚点 id 登记在 `G4_QC.md` 首行；它耗尽 take 预算仍 FAIL，铺垫镜就不必先花钱。锚点过了再抽它的首帧，前一镜用该帧作 `pictures[].role: end_frame` 走 FL2V/FL2VA **反向**接上（见 `references/continuity-control.md` 五-8/9）。此条的**先后顺序**暂无脚本兜底，靠 G4 签字时核对首行；该镜有没有判读记录、PASS 有没有落盘证据，由 `g4_verdict_gate.py` 机检。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/check_continuity.py \
  --project <project_root> --episode 2 --strict \
  --sheet <project_root>/09_logs/contact/ep02_keyframes.png \
  --video-sheet <project_root>/09_logs/contact/ep02_boundaries.png
```

退出码 1 = 有 error，不得进入下一阶段；warning 必须逐条处置并写进 `09_logs/agents.md`。

状态取证闸 `g3_state_gate.py` 只读，解析 `03_keyframes/epNN/G3_QC.md` 的「逐镜判定」小节（其他小节一律不认，否则手术表会被当成判定），对含状态条款的验收项检查判定列是否 PASS 开头且证据路径能在 `03_keyframes/epNN` / `04_video/epNN` 下按 basename 解析：

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/g3_state_gate.py \
  --project <project_root> --episode 4 --json <project_root>/09_logs/g3_state_gate_ep04.json
```

退出码 1 = 有状态镜缺落盘证据。**闸只认静态操作态**：「拇指起落一次」「笔尖点三下」这类视频期动作首帧里没有可裁证据，不该命中也不命中；「动作由谁执行」和「构图会不会中途改写」只能靠 G3 逐镜裁图看像素，别把本闸当成「状态项都过我了」。

G4 判读闸 `g4_verdict_gate.py` 只读，管「哪一镜可以进 G5」。视频镜读两个记录面——`09_logs` 下的 verdict JSON 和 `04_video/epNN/G4_QC.md` 的 `## epNN_sNNN（…）— 判定` 小节（同镜多小节按出现顺序，最后一个 take 说话）；ep04 实测 24 镜只有 2 镜有 JSON，其余判读只活在 md 标题里，所以两路都得认。但 JSON 那一路要先**绑定交付 take**：正文必须点名该镜在 `videos_manifest*` 里的成片（文件名 / `video_sha256` / `prompt_id`），否则不进采信面——G3 关键帧候选裁决用的是同一套 `{jid, verdict, findings}` schema，`jid` 折叠到镜号后旧的关键帧 FAIL 会盖掉已签字的视频 PASS，反向一个关键帧 PASS 能把没签过字的视频镜直接放行；实测盘上 64 份 JSON 没有一份点名 mp4（F37）。`video: false` 的静帧镜走第三路：交付物是 canonical 静帧，闸改认 `03_keyframes/epNN/G3_QC.md` 的逐镜判定表——静帧必须在盘上、判定必须在词表内且是 PASS、依据列不能为空，行里点名了证据文件就必须解析得到（一个都没点名只警告，G3 的证据文档规范归 `g3_state_gate.py`）；这类镜按视频口径会被整批误判成未产出（F35）。三件事：判定词必须在 PASS/FAIL 词表内且最新 take 是 PASS；每个 `ok: true` 的结论要有能在 `09_logs` / `04_video` / `03_keyframes` 下按 basename 解析到的落盘证据文件；正文出现「测不出 / 无法判定 / unmeasured」一律否掉或降级为警告（F28 同源）。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/g4_verdict_gate.py \
  --project <project_root> --episode 4 --json <project_root>/09_logs/g4_verdict_gate_ep04.json
```

退出码 1 = 有阻断项。缺记录的镜会分开报「有成片但未签核」和「尚未产出」，前者是漏签、后者是进度，别混成一条。静帧镜不落到这两条：它按第三路报「交付物未判读」或「canonical 静帧不在盘上」。被剔除的未绑定记录会汇总一条 `[note] N 份 verdict JSON 未绑定该镜交付 take，未采信` 并逐条 WARN——那不是闸在误杀，先看那份文件点名的是不是关键帧裁图。闸不替人看像素：它只能证明「这一镜的 PASS 指向了看得见的文件」，不能证明那个文件里的内容真的对。

跨集汇总用 `consistency_ledger.py`（只读，产出台账 JSON + Markdown）：逐镜记录关键帧尺寸/哈希与视频 fps/时长/覆盖余量，跨集对比画幅与 fps，核对成片时长与分镜合计，并输出角色状态跨集矩阵。ep01 为 legacy 基线，契约错误跳过；ep02 起沿用 `--strict` 规则。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/consistency_ledger.py \
  --project <project_root> --episodes 1,2 \
  --export ep02=07_exports/ep02_v1.mp4 \
  --json <project_root>/09_logs/consistency_ledger.json
```

## 漂移预算对账（F147）

各闸只回答「有没有证据」，不回答「容差是多少、当时用没用这一版」——容差写在分镜表的自由文本 `acceptance:` 里，阈值写在尺子的 CLI 默认值里，中间没有件。`drift_budget.py` 只做绑定与结算，不新造尺：读每镜的 `budget:` 块 + 各闸已有 `--json` 报告，按镜对账。`budget:` 每变量写 `{ruler, tol, pinned, take}`，`max_drift` 是本镜允许的非 PASS 变量数（默认 0）。判定七值，非 PASS 一律计入阻塞：`PASS / FAIL / UNMEASURED（尺子自报备不出）/ TOOL_DRIFT（报告阈值 ≠ pinned）/ NO_EVIDENCE / UNBOUND（变量没绑尺）/ AMBIGUOUS_TAKE（多 take 未点名，不猜）`。没写 `budget:` 的镜记为 `NO_BUDGET` 并计入汇总——覆盖率本身要露出来，否则一份只写了 15/25 镜的台账会读成「全片已量具化」。尺子必须在 `--json` 根回声当时阈值（`h3_frame_match.py` 与 `h3_camera_lock.py` 已加 `tolerances`），否则 `pinned` 无从证明；报告行还必须带**数值探针** `probes`（F148）——只在给人看的字符串里带数，对账件读不到，整条变量面会被判成 `UNMEASURED`。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/drift_budget.py \
  <project_root>/shotlist/ep05.yaml \
  --gates h3_frame_match=<project_root>/09_logs/frame_match_ep05_all.json \
  --out-json <project_root>/09_logs/drift_budget_ep05.json \
  --out-md <project_root>/09_logs/drift_budget_ep05.md
```

## H3 六段式 prompt 编译器（ep03 起强制）

手写 prompt 的单段散文会在镜与镜之间漂移锚点措辞，并把"三杯不动"这类保留约束稀释成形容词。`h3_prompt6.py` 从结构化 plan 编译六段式 prompt（subject_definitions / summary / retention_analysis / detailed_description / overall_soundscape / non_diegetic_music），身份措辞只写在系列 `anchors` 文件一处，编译时注入；同时跑随包 checklist（61 项，block 43 / warn 18）。block 失败退出码 1，不得提交生成；`REVIEW` 项是需要人工复核的项，不是通过。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/h3_prompt6.py \
  --plan <project_root>/01_series/continuity/prompt6_plans/ep03_s001.yaml \
  --anchors <project_root>/01_series/continuity/prompt6_anchors.yaml \
  --out-dir <project_root>/09_logs/prompt6
```

产出 `<shot>.prompt.txt` 六段全文（整段透传进 `MiniMaxH3ImageToVideo.prompt`，只传 detailed 段会让保留声明失效）、`<shot>.spec.json`（manifest 旁挂 `prompt_spec` + `prompt_sha256`）、`<shot>.check.{json,md}`。硬规则：

- 画面侧向断言（"on the right side of the image" 一类）禁止写进 prompt（DD-14），侧向一律走生成后抽帧核验。
- 可见文字收敛为 canonical 串（如 `#037`），由 `visible_text` 逐镜声明；空列表才允许写 `no readable text anywhere in frame`，二者并存被 DD-13 拦下。
- 末拍 `end_s` 必须 < `trim_seconds` ≤ `length_frames/24`（默认 124 帧 ≈ 5.167s），关键动作落在裁切尾巴里等于没拍（DD-15）。
- G4 提交闸：手写 prompt 不得直接提交 H3，G4 批次一律经 `h3_prompt6.py` 编译（ep03 regen8 手写 prompt 重犯 F20 否定枚举的反例）。
- 不对称标记按可见侧裁剪：人物侧脸朝画右时可见的是他右颊，解剖左颊的疤整句删除，也不写 "missing scar"（F22）。用 `h3_mark_side.py` 把朝向翻成两条派生断言（镜头看到哪侧、该侧该有标记还是该干净）：

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/h3_mark_side.py \
  <project_root>/01_series/continuity/prompt6_plans/ep05_s016.yaml \
  --anchors <project_root>/01_series/continuity/prompt6_anchors.yaml \
  --mark 'left=scar/path=below the eye toward the jaw' \
  --json <project_root>/09_logs/mark_side_ep05.json
```

  `--mark` 不是可选项：锚点里的疤位是散文（`prompt6_anchors.yaml` 的人物描述），不是 `marks:` 结构块，不传就整工具直接退出、一镜都不核（F60 同族）。`--anchors` 也不是可选项：ep05 s009 的 plan 文本既无 scar 也无 cheek，疤是随 chenmo 锚点抄进提示词的，只传 `--mark` 会漏判这一镜。

  只有真主张标记的镜才进判定（F61）：文本点名 scar/疤，或 cheek 与标记词落在同一句；或主体的 anchor 角色外观自带标记名。背影、纸上钢笔字、硬币、文件袋那类镜回 OK 的含义是「无主张，无需判定」，不是「侧别已核」——反过来给它们补 `face_facing` 只会让工具去派生一句描述不存在的疤。

  ep05 十个已交付关键帧实测（`09_logs/_qc_ep05_g4/ep05_scar_side_sheet.png`）：鼻尖朝画左 ⇒ 镜头见左颊（s004、s009 都渲对了）；朝画右 ⇒ 见右颊（s016/s018/s020 把疤画在朝向镜头的那颊，三次重渲都是措辞 bug）。未声明朝向的镜判 **MS-02 阻断**，不给默认值——两种默认都会把标记落在错颊。锚点写死解剖侧而关键帧落在可见侧时，覆盖句写在 plan 的 `features:`，不改锚点（F44）。
- **plan 文本与 canonical 帧同源同验**：写/改 plan 的固定顺序是 ①先算 canonical 的 sha ②原生分辨率看 canonical 本体（不是候选帧、不是缩略瓦片）③句子只描述第 ② 步看到的东西。sha 绑 A 帧、句子写 B 帧时编译器与哈希校验全都绿灯（ep04 s013 实例）；要按候选帧写词，就先晋升再改词。数量词与"无物"断言最容易失真（灯管条数要数、"nothing in the foreground" 得看底角）。
- 折叠态用厚度表达，不赌折痕：层叠纸口（一摞的切口）可画，折起的棱不可画（ep04 s011/s018 共 7 take × 2 引擎 × 7 策略全灭，F24）；同类验收项直接改判据，折纸语义交给 sfx。

输入 schema、plan 示例与规则见 `references/h3-prompt6-compiler.md`；检查表为 ORDER-05 交付的 59 项加本机按实测新增的 DD-19/DD-20（`references/h3_prompt6_checklist.json`）。

## Take 预算帽与镜头可行性分级（ep04 起强制）

返工是本产线最贵的环节（ep02 单集 ≈56 takes、单镜最多 8 次；ep03 s008/s009 幽灵脸两连败）。两条硬规则：

1. **预算帽**：每镜 H3 重抽 ≤3 次（含首次）。第 3 次仍 FAIL 强制确定性路线（静帧+编辑运镜 / 程序化复合 / 拆镜），并在 verdict 记录三次失败归因。第 2 次失败起，重抽必须改变性质（删锚点句 / 否定枚举改正向 / 改构图），仅换 seed 不算新尝试。
2. **G2 分级**：分镜阶段给每镜标 `h3_feasibility`——A 表演镜（单人表情/环境/情绪）直渲，预算 2 takes；B 复合交互镜（手-物交互、多人正面大脸同框、狭窄空间调度）设计即按确定性路线，或预算 3 takes 且第 2 次失败即降级；C 文字/屏 UI 镜不进 H3 表演生成，走空白载体 + 后期叠层。新场景首镜先行通过后才成批渲（场景探路）。

分级与处置依据 `references/failure-modes.md`（F19 幽灵脸、F20 否定枚举召景、F21 烧录字幕、F22 侧脸标记镜像、F23 细标记漏判）。

## 开渲前置：显存闸（ep05 起强制）

H3 吃满这张卡：75 个历史 take 的采样总占用落在 23783–24131 MiB（设备 24576），且每个 take 提交前都接近 900 MiB 空闲。别的进程不能与它共存——ep05 有 4 镜（s001/s003/s007/s008）因另一个 App 的模型服务占卡，让驱动在 `wait(prompt_id, 2400)` 上白等 40 分钟后失败，且不报占用者。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/gpu_preflight.py \
  --need-mib 23000 --json <project_root>/09_logs/gpu_preflight.json
```

- 只回答一个问题：此刻是否有 `need + headroom` 空闲。`go` 退出码 0、`refuse` 1、`unknown` **2**——nvidia-smi 不可用或返回不可信时绝不绿灯（把静默零当"空闲"就会把渲染投进占用的卡）。
- 在 ComfyUI 空闲时跑；若上一 take 的权重还驻留，读数含它，判 `refuse` 就去清卡或等待，**不要**下调 `--need-mib` 凑过。
- 占用者只列 pid，不报每进程字节：本机 compute-app 行的 used_memory 恒为 `[N/A]`，诚实信号是空闲量 + 谁还持有 context。`go` 且有 holder 仍然是 `go`，pid 列表用于失败后点名。

## G4 判读顺序（硬切先于相机锁定）

H3 在用当前景别拍不清一个动作时，不会改措辞，会**切镜**：s013 从正机位双人切进俯拍笔尖插入（n16），s017 从插入切进办公室广角（n51）。硬切同时污染一切逐帧测量——ORB 会报 scale 0.005~1.4、rot 上百度，看着像相机失控，其实是切的指纹。所以逐帧机检的固定顺序是 **cutdiff → ORB/锚点 → 裁图判读**，顺序颠倒会把切镜误读成运镜并写进结论。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/h3_cutdiff.py \
  --manifest <project_root>/09_logs/videos_manifest_ep04.json --only ep04_s013,ep04_s017 --json <project_root>/09_logs/_cutdiff.json
```

- 本机基线（768×1344、24fps、124 帧）：正常连续镜使用段最大 ≤8.6，硬切是 87~105 的**孤立**尖峰，阈值 20 分得开；换模型或分辨率要先用已知好/坏镜重校阈值。
- 尖峰落在使用段 `[start, round(trim·fps)]` 内即退出码 1，交付窗口无效；脚本同时给出 `max_cut_free_trim_s`，那是本条 take 不动 GPU 就能救回来的上限。
- 判 FAIL 之前必须看完 n(trim·fps) → n123 的**整条尾巴**：s018 take 2 的「抽屉合拢 + 钥匙转过」其实渲出来了，只在 n108/n112，被 3.5s 的 trim 切掉——不看尾巴就会把已达成的动作重渲一遍。
- 处置方向是**改构图或加大动作幅度**，不是加一句「不许切」：plan 里本来就写着 `no cut`，措辞压不住景别不够（ep04 s013 take 3 单变量提幅度，硬切只从 n16 挪到 n17，见 F26）。

确认没有硬切（或已按 `max_cut_free_trim_s` 收紧窗口）之后，才跑相机锁定：

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/h3_camera_lock.py \
  --manifest <project_root>/09_logs/videos_manifest_ep04.json --json <project_root>/09_logs/camera_lock_ep04.json
```

- 两条机制按 ORB 可信度自动择一，**不是**只按匹配点数：① 任一帧拟合失败或最佳拟合的匹配点 < `--low-matches`（60）→ 整条 ORB 数值作废；② 可信仿射拟合少于 **2** 帧 → 同样走锚点（`prefer_anchor()`）。第 ② 条补的是一个可复现的假绿：窗口塌成一两个可解码采样时（`--trim 0.08` 跑 ep04 s012 即 `used=[2,2] samples=1`），旧版 `moved` 恒空，直接打印 `anchor_locked` 退出码 0——单帧没有离散度，循环等于没跑。高纹理走 ORB+RANSAC 仿射，低纹理（如 s012 的白纸只有 22~28 个匹配点）改用首帧四角 240px `matchTemplate` 锚点；s012 按 ORB 原值会被误报越界（n28 给 rot −100°、dy +1311），锚点法报 `dx=+0 dy=+2 conf=0.998` → 正确判 locked。
- 阈值是量出来的，不是拍的（`09_logs/camera_lock_ep04.json`）：**九**个已判 PASS 的高纹理镜（s001/s003/s008/s010/s011/s018/s020/s022/s024）实测 scale 偏差 ≤0.0176、|dx| ≤12.9、|dy| ≤26.9、|rot| ≤0.36；锚点路线只有一个已接受样本 s012（|dx| ≤1、|dy| ≤3、conf 0.997），而动了的 s013/s017/s021 是 |dx| 321–502，所以 `--anchor-shift 40` 落在两簇之间。锚点比 ORB 宽是因为角块本身有量测噪声：s017 n32 在 conf 0.995 下仍位移 26px。换模型或分辨率要用已知好/坏镜重校。
- **三种结局，不是两种**：`locked`/`anchor_locked` 退出码 0、`not_locked` 退出码 1、`unmeasured` **也退出码 1**。后者是 0.5.11 加的诚实态：所选角模板灰度标准差 < `--anchor-texture`（3.0）、可比采样 < `--min-rows`（2）、或解码缺帧时，脚本拒绝说「锁了」。理由可复现——纯色视频在锚点路线打印八行 `dx=+0 dy=+0 conf=1.000` 并判 locked，那是平板块自相关恒满分，测到了零。ep04 最平板的真实角块 std 8.59（s021 br），门槛 3.0 不会噤掉真镜头；`unmeasured` 不等于机位动了，要定性就换 cutdiff 或人工抽帧。
- **本脚本不判「推镜还是硬切」**，只报越界帧与幅度。实测反证（`09_logs/anchor_spread_ep04.txt`）：静态 s012 角块置信度波动 0.002、硬切 s017 0.054、**单调推镜 s021 0.102**、硬切 s013 0.337——推镜比硬切波动更大，排序是反的，能分开的只有 cutdiff。推镜按 `PASS(注)` 接受（s021），硬切才是要重做的缺陷。
- trim-only 处置后要用 `--trim` 复跑一遍新窗口：s017 按批准的 2.0s 复跑即 `anchor_locked`、退出码 0，而 manifest 还记着 3.0 时会看见 n51 的切。

取景对照是第三步（F47）：`h3_cutdiff.py` 与 `h3_camera_lock.py` 都只比**成片帧之间**，所以 H3「换一个景别重画、镜内稳如三脚架」会一路绿灯——ep05 s007 的关键帧是柜台全景、成片是中近景（scale 1.696），cutdiff 读 `ok`、camera_lock 读 `locked`。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/h3_frame_match.py \
  <project_root>/04_video/ep05/*.mp4 --at 2,30,60,84 --json <project_root>/09_logs/frame_match_ep05.json
```

- 关键帧按布局推导 `04_video/epNN/<shot>_h3.mp4 → 03_keyframes/epNN/<shot>.png`，找不到就报 `unmeasured` 并说明路径，**不做 glob 猜测**——拿错关键帧比不量更坏。
- 阈值与 camera_lock 同源（`--max-scale-dev 0.05`、`--max-rot-dev 1.0`），另加 `--min-inliers 100`：薄拟合（s007 只有 23–58 内点）既不许说"动了"也不许说"没动"，报 `unmeasured`。`--min-kept 2` 沿用同一理由——单帧没有离散度。
- 两种形状按偏差出现在第几帧区分，不按跨度阈值：起点即偏离（s007 1.6965→1.6755，恒定）= 一次性重新取景；n2 同景别、后段偏离（s005 1.0001→1.0779）= 镜内推镜/漂移，与 camera_lock 的 1.0777 互为独立复核。只看跨度会把 s005 误报成静止。
- **G4 的 PASS 必须带 `kept`**；`reframed` 要区分授权运镜（`PASS(注)`）与未授权换景（重签 G3 或改 prompt 锁取景），`unmeasured` 必须在 G4_QC 写明为什么测不出（内点不足 / 关键帧缺失）。非 kept 的探针自动输出 `<shot>_kf_vs_n<帧>.png` 并排对照图作为人眼证据。

- 裁图判读只用 `h3_seq_crop.py`（单趟顺序解码），**禁止 `cap.set(CAP_PROP_POS_FRAMES)` 定点 seek**——seek 与顺序解码不同源，会给错位帧甚至假帧。**先 `--grid` 出原生整帧 + 每 96px 数字标签，从图上读框**，再 `--box` 裁；凭缩略图目测坐标会裁到墙面和手肘（ep04 s018 连错两次，两次都足以给出自信的错误结论）。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/h3_seq_crop.py \
  <project_root>/04_video/ep04/ep04_s018_h3.mp4 <out.png> --grid 115
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/h3_seq_crop.py \
  <project_root>/04_video/ep04/ep04_s018_h3.mp4 <out.png> --box 80 440 260 680 --zoom 4 96 115
```

## 标记外观判读（第四步，MC 闸）

前三步管「镜内有没有切、机位动不动、景别对不对」，都不回答**颊部那道疤在成片里长什么样**。已签口径是 `a muted beige-grey crease level with the skin`，它有两个可量维度：色相（beige-grey ⇒ 不饱和）与浮雕（level with the skin ⇒ 不凹陷）。`h3_mark_color.py` 只比**同一镜的已签关键帧 vs 成片帧**，光照·雨·调色对两帧同向，剩下的才是标记本身。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/h3_mark_color.py \
  <project_root>/03_keyframes/ep05/ep05_s005.png \
  <project_root>/04_video/ep05/ep05_s005_h3.mp4 \
  --box 572,490,70,70 --control 618,498,60,50 --trim 3.5 --samples 12 \
  --json <project_root>/09_logs/mark_color_ep05_s005.json
```

上面那对盒是 ep05 s005 在原生网格上取过框、并在 6/12/21/41 四种采样密度下恒 PASS 的。ep05 s020 早先写死的 `--box 348,300,40,54 --control 402,300,40,54` 两个盒都不可用（对照压在内眼角与鼻梁上，F67），不要照抄。

- `--box`（疤）与 `--control`（同颊无疤处）都是必填，`--trim` 必填且 >0。盒**必须在原生坐标网格上放**（先 `_qc_*_cheekgrid.py` / `h3_seq_crop.py --grid` 看图取框）：放歪的盒不报错，只安静回「颊部干净」（F63，ep05 s005 曾因此白跑一整轮标定）。窗口只取关键帧取景仍吻合的帧，锚定在关键帧上的盒一旦头转出画面就在量空气。
- 三条**涨幅**判据全部是差中之差，不是绝对值：MC-01 红度涨幅减去对照盒涨幅，MC-02 台阶涨幅比 `_gain(step_vid,step_key)` 减去对照比值，MC-04 浮雕同理。MC-04 在没有 `--control` 时永不触发——明度偏差没有参照就等于把转头当成疤（ep05 s005 疤盒梯度涨 1.89x、40px 外的干净皮肤盒涨 9.67x，旧版据此报的 MC-02 量的都是镜头，F64）。
- 涨幅判据有一个共同的盲区：**盒子里的标记没了，读数会变平，而平读数看着就是干净**。MC-05 专治这件事——疤盒浮雕塌到已签关键帧的一半以下（`relief_collapse=0.5`）即判 `UNKNOWN`（退出码 3），既不签 PASS 也不签 FAIL。它不看对照盒：ep05 s018 take 4 实测头转出颊部落到颞部时，疤盒 43.0→17.5、对照盒同批帧也只有 0.34–0.46x，两个盒一起塌，参照救不了。`relief_floor=20.0` 管住另一头：关键帧本来就没疤的盒（s007 关键帧浮雕 5.0）不会因为一次曝光起伏（0.40x）被说成「标记丢了」。判词行里的「盒内浮雕比」就是这个比值，复核时先看它。
- 对照盒要在**每一帧**都还在同一类组织上，只在关键帧上看着干净不算（F67）。判词落盘后先比两条序列：报告里 `relief_gain`（疤盒净涨幅）与 `control_relief_gain`（对照自身涨幅）如果同量级甚至对照更高，MC-04 就是**本尺不可判**——既不签 PASS 也不签 FAIL。ep05 s020 实测：同一疤盒同一批帧，鼻梁对照判 FAIL 11/12、裸颊对照判 PASS 1/12，而裸颊对照自己的浮雕涨幅 0.85–5.69 超过疤盒的 1.17–3.26，因为转头后口角扫进了对照盒下沿。
- 「不可判」时**不要**改挂不需要参照的尺（shade 场数细长暗脊、px@thr）：那两把尺同样把窗口钉死在关键帧取景上，转头后窗口里进来的是**眼睛**——`medianBlur` shade 场里眼球+睫线正是典型的高对比细长暗带（shade 42、area 600、aspect≥2 全部通过），ep05 s020 公布的那条「成片新增长脊」就是这么来的（F71，`ridges/s020_is_it_the_eye.png` 关键帧同框是裸颊、f40 同框是眼球）。任何锚在关键帧取景上的窗口，判词前必须逐帧把窗口画回帧上目视核定它还在颊部；核不出来就记 `unmeasurable`，既不签 PASS 也不签 FAIL，也不签「新增标记」。自动跟框不能替代目视核定：静态走廊在 s007 f40 量到墙和层架边，模板跟框在 s020 f40 把窗口搬低 29px 压到眼上，两版判词方向相反。
- 整镜判词由 `decide()` 折叠，门槛 `max(2, samples/3)`：**单帧不能定罪**。相机锁定可以最差帧优先（一次跳变=一次切），外观漂移不行（一帧对照盒滑进阴影就能减出假涨幅）；s005 曾在 12 采样 FAIL / 21 采样 PASS，加门槛后 6/12/21/41 恒 PASS（F66）。输出行的「越界帧=k/n（判据需 ≥floor）」就是这件事的证据。打印的那一行数字来自 `frame=` 指定的**单帧**（被控帧里漂移最大者，全 PASS 时是整窗漂移最大者），所以两次运行只有在 `frame` 相同时才可比（F68）。
- 浮雕用 p99 不用 p95：标记按定义是小面积结构，3×48px 的沟只占盒 4%，p95 落在平皮肤上读 0.0，看着干净实则没测（F65）。
- 与既有判据分工：`h3_mark_side.py` 答**哪一颊**（侧别，进 G2 提示词），`h3_mark_color.py` 答**那一颊长什么样**（外观，进 G4 验收）；后者不能替代前者，前者也永远看不出深浅红。px@thr（`h3_seq_crop.py` 量疤线越界像素）与 MC 判据口径独立，但**共用同一个锚在关键帧上的窗口**，所以两条一起 FAIL 只说明同一个窗口里出现了暗带，不等于疤坐实——先按上一条逐帧核定窗口还在颊部（F71：s020 的 WIN 与脊走廊同区，转头后框住的是眼睛）。
- 读结果先读 `key_tone`/`video_tone`：s005 实测 key excess_a 4.46、成片 3.62–5.71，全在 muted 区，`sat_a=12` 那条饱和线远未触及——即「目视深红」是场景红光与雨，不是标记违反口径。目视与量测冲突时按 F63→F64→F67 顺序先查被测盒、再查对照盒是否逐帧都在同类组织上，最后才谈阈值。

## 交付窗口对齐（五处窗口，一个闸）

同一个 trim 最多写在五个地方，没有任何东西保证它们同步：plan `trim_seconds`（提示词编译器读）、spec `trim_seconds` + `prompt_sha256`（提交渲染用）、videos manifest `trim_seconds`（渲染时被记录的值）、shotlist `duration`（**`build_timeline.py` 唯一读的字段**）、timeline `duration`。零 GPU 的 trim 改动手只落 plan 和 shotlist，改漏 shotlist 就静默剪错窗口——ep04 一次实测到两处漂移（s018 plan 4.8 vs shotlist 3.5、s017 2.0 vs 3.0）。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/h3_window_align.py \
  --shotlist <project_root>/shotlist/ep04.yaml \
  --plans <project_root>/01_series/continuity/prompt6_plans \
  --specs <project_root>/09_logs/prompt6_ep04 \
  --manifest <project_root>/09_logs/videos_manifest_ep04.json
```

- 退出码 1 的情形：plan≠spec（spec 没重编译）、shotlist≠plan、timeline≠plan、manifest `prompt_sha256`≠spec（盘上那份 mp4 不是当前 plan 编译出的提示词，逐帧结论一概不迁移）、trim 超出 `length_frames`、DD-15（末拍必须**严格早于** trim）。
- manifest 的 trim 与 plan 不一致只报 WARN：`generate_videos.py` 用 `shutil.copy2` 交付原始 124 帧，trim 只是记录值，trim-only 改动确实零 GPU。
- 判 PASS 的窗口必须等于交付窗口：判据覆盖 `[2, round(trim·fps)]` 而 timeline cut 更短，等于用一段没人会看到的像素背书成片。
- **改 `duration` 有连带后果**：`build_timeline.py` 的 overlays/subtitles 用全局绝对秒，任何一条 `duration` 变动会平移其后所有镜的起点。已有叠层表的集数改完必须重算这些绝对时间。

## 分镜与制作机检

以下是从 2026-11-25 团队技能包调研里筛出的硬能力，按本机产线改写为强制检查；其余条目多为提示词模板或平台绑定入口，不引入。

1. **时长闭合**：`sum(duration)` 必须精确等于 `duration_target`，不留容差。每句台词按 4.5 字/秒估算，镜头时长 ≥ 字数/4.5 + 0.2 秒；放不下就删字或拆镜，不靠加速人声硬塞。
2. **单镜一个表演节拍**：每个镜头只承载一个 `beat`，情绪或表演状态变化必须切新镜。视频镜头取 3–5 秒。依据：单镜塞多个 beat 时 H3 输出接近冻结帧（7 秒 9 beat 对照实验 PSNR 37–42 dB），拆成 2–3 秒每镜一 beat 后表情才会动。
3. **尾帧接力**：同一场景连续镜头用上一镜尾帧作下一镜首帧（`chain_from`），锁住光影、站位与伤势；换场景或时间跳跃才重新起关键帧。
4. **连续性台账**：`bible.md` 增设"连续性台账"段，逐集更新：服装编号、发色与标志物、伤势、关键道具位置、昼夜天气、场景朝向（180° 轴线）、伏笔状态。每集开渲前对照上一集成片核对。
5. **画风先定**：`00_brief.md` 先锁定画风基准（引用 `comfyui-image` 的风格段落），全系列逐字复用，中途不换。
6. **审稿闸门**：第一集投产前过"生死线"三问——前 3 秒有钩子、每 15 秒有信息增量、结尾留悬念；任一不过不得开分镜。

失败现象、机制与最便宜修法见 `references/failure-modes.md`。

镜头语法、空间九格、表演落地、视频提示词模板（单首帧 / 多参考 / 首尾帧）、三点停验收与 R1–R4 审阅见 `references/shot-and-video-craft.md`。多人物走位、复杂机位、跨轴或狭窄空间的镜头，在 G2 前补一次预演（Blender MCP 优先），产物写 `01_series/director/epNN_previs.md`；预演不参与 G3 签字，也不替代 G2。预演里凡靠姿态得出的结论，先断言一个**对旋转敏感**的量相对 rest 真变了（子骨世界平移、骨四元数角差、蒙皮顶点世界 AABB 三选一），断言不过就报「姿态未生效」并停下——`pose.bones[x].matrix.translation` 在绕骨头旋转时恒为常量，拿它当证据会把「尺子看不见」读成「画面没动」（F73）。headless 渲染引擎的可用性只能靠试赋值确认：5.2 的 `enum_items` 只报 `BLENDER_EEVEE`，而 `BLENDER_WORKBENCH` / `CYCLES` 实际可赋值，真集合在 `TypeError` 报错串里；CPU 机检用 Workbench，768×1344 单帧 1.83 s，比 headless EEVEE 快 5.6×。搭好任何一路像素机检后，投喂前必答三问：**阈值是不是随取景/焦距缩放的量**（同一对象在不同镜头上地板不同，推近会让绝对像素地板静默失去牙齿，F74）、**回归基线有没有自带相机**（没记 `camera` 的基件不能证同视图，弃权必须高于真 FAIL，F75）、**宿主进程的退出码能不能区分崩溃与成功**（Blender 对 `-P` 脚本抛异常仍 exit 0，相对 `render.filepath` 还会落到调用目录之外，F77/F78）。射线与像素两把尺打架时先分辨哪把在该尺度有分辨率，别加采样预算（F76）。

## 短镜头成套与断点续做（ep03 起强制）

生成模型对长镜头、多元素和画面文字的一致性不可靠，成片按 3–5 秒短镜头拼装，一致性靠契约与接力锁住。`short_shot_kit.py` 提供六个子命令，规则、schema 与已知限制见 `references/short-shot-kit.md`：

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/short_shot_kit.py \
  manifest --project <project_root> --episode 2 --prev <project_root>/09_logs/short_shot_manifest_ep01.json
```

- `manifest`：逐镜导出 `state_in/state_out/state_delta`、转场、`chain_from`、资产引用与验收要点；`--prev` 跨集比对状态继承与资产 sha256 漂移，`asset_report` 覆盖 `contracts.asset_locks`。
- `handoff`：抽最新导出件尾帧存 `01_series/continuity/handoff/epNN_tail.png`，记录时长/哈希/`end_state`；下一集从该尾帧与状态起跑，断点续做不重放全剧。
- `text`：透明 PNG 按四边形透视合成，分段四边形跟随慢速运镜；单次 ffmpeg 叠全部层、音频直拷，**必须**给输出 `-t`（`-loop 1` 图片输入是无限流）并回读时长校验。
- `qc`：多尺度模板匹配 + 空白区边缘密度，输出 JSON 与逐行判定；两者都是弱证据，阈值要用已知好/坏帧校准，签字仍由人做。
- `audio`：逐 take 读原生音轨的真实 RMS / 峰值 / >`--loud`（默认 0.05）响声段，用 `wave` 解析而非跳固定字节头（F45：ffmpeg 会写 `LIST/INFO` 注释块，`data` 从偏移 10576 起，`[44:]` 会让 RMS 虚高约 55×），并把口径 `32000Hz/2ch` 打进每一行与 JSON（F46：解码参数不落盘，两轮读数就不可比）。`--manifest` 必填、`--only` 逐镜，`--wav-dir` 指定导出。peak=1.00000 即满量程削波，登记给音轨线（ep05 s011）。
- `pace`：按静帧/运镜词/叠层审计 `long_static`、`long_shot`、`beat_missing`、`still_run`、`hook_gap`，给出建议裁切量与 `trimmed_total`。

生成画面一律不写可读文字（标签、号码、屏幕通知、UI），全部走 `text` 后期合成；近似侧对、无法稳定贴四边形的屏幕必须改构图或重拍，不得硬合。

## 成片拼装与混音（G5 本体）

时间线到成片的两步工具，从 `order37/09_logs/` 的逐集脚本提升而来（复盘 R00 §4-17：旧脚本在 import 期读时间线、写死单集路径，别的集跑不了也没法单测）。`g5_build_cut.py` 做「逐镜切片 → 拼接 → 字幕与首尾淡变母版（无声）」，`g5_mix.py` 做「H3 原生音床 + TTS 对白 + 环境声，side-chain 闪避后 mux 到母版」。默认值都是量出来的房内值，不是拍的。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/g5_build_cut.py \
  --project <project_root> --timeline <project_root>/09_logs/epNN_timeline.json \
  --output epNN_video_v1.mp4 --dry-run
```

- `--dry-run` 只打印 ffmpeg 命令、一个字节都不写；真跑前先彩排，核对镜数、叠层窗口与取值。
- 退出码：2 = 输入或工具问题（此时尚未写任何文件），1 = ffmpeg 自己失败。母版已存在默认拒绝覆盖，覆盖要显式 `--force`。
- 运镜词不在 `MOTION` 表内会直接报错，不会静默当固定镜处理。
- bt709 三标签只经 `-x264-params` 写入：在输出侧给 `-colorspace` 会让 swscale 静默做 bt601→bt709 矩阵转换（ep03 v5/v6 实测：167 帧、99.4% 像素改变、最大差 26/255）。
- 混音侧 `--native-duck s005:-3.5` 逐镜给闪避量，`--voice-fx` 逐行给 EQ：**镜头之间用 `;` 分隔**，滤镜链里的 `,` 才保留（`s009:highpass=f=120,treble=g=4;s011:treble=g=3`）。
- 台词行的键：时间线把一镜拆成 `s009a`/`s009b` 时用行 `id`，只有 `shot` 的集用镜号；两条路都在盘上跑过（ep03 与前几集）。
- 限幅天花板 0.89、闪避默认值、`VOICE_TILT`、`NATIVE_HP` 的来历写在 `g5_mix.py` 头部；改数值必须同时改那段实测依据。
- 混音完会打印逐行峰值余量普查（`voice headroom: …`）：台窗户口的采样峰贴到总线限幅顶（−0.4 dBFS）就逐条点名。整片真峰看不出这件事——ep03 交付件八条台窗户口的峰全是 −0.4 dBFS，而整片真峰仍在 −2.0 dBTP 线内。`--voice-tilt` 每加一分，这句就更可能变红，别绕过它。
- 契约由 `tests/test_g5_assembly.py` 锁住（纯函数建图 + 两条端到端 `--dry-run`）。

## 交付 QC 与母版派生（G5 后强制）

成片导出后先过 `delivery_qc.py`，再决定是否用 `delivery_master.py` 生成平台派生件。QC 只读主片，报告写 `09_logs/_delivery_qc/`；派生件写 `07_exports/delivery/`，视频流原样拷贝、只做音频归一与容器标签。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/delivery_qc.py \
  --input <project_root>/07_exports/epNN_vN.mp4 --profile house_vertical \
  --json <project_root>/09_logs/_delivery_qc/epNN_house.json --md <project_root>/09_logs/_delivery_qc/epNN_house.md
```

- 退出码 0 PASS / 10 WARN / 20 FAIL / 30 ERROR；**真峰超限是唯一 FAIL 项**，其余越界均为 WARN。
- 检查：编码/像素格式、画幅、帧率、BT.709 三标签、采样率/声道、响度（EBU R128/ITU-R BS.1770 算法）、真峰、黑帧、冻帧、头静音。
- 派生：两遍 loudnorm（内部真峰再留 1 dB 抵消 AAC 过冲）、bt709 容器标签、faststart；派生后自动复测同一档位。
- 档位数值与已知边界见 `references/delivery-qc.md`；−16/−14 LUFS 是房内默认，不是平台官方值，不得对外冒充。

## 合规叠层与 AIGC 元数据（G5 出口强制）

`compliance_overlay.py` 把 `compliance-cn.md` §2 要求的像素标识与容器标签一次生成，且**不改时长**：0–3 s 主标识条（法规原文 + 剧名/集号 + 编号占位 + 首集署名）+ 右上角常驻「AI生成」角标；视频重编、音频 stream-copy；随后 remux 写 `comment/AIGC/AIGC_Provider/AIGC_ContentID`（占位值保持 `PLACEHOLDER`，不编造真值）。每次构建自动复测时长/帧率/画幅/音频参数/标签，不复测不通过（退出码 20）。版式比例来自 ORDER-13 候选包（768×1344 / 24 fps 像素验证），其他竖屏尺寸按比例缩放。

```bash
<comfyui>/.venv/Scripts/python.exe <comfyui-studio>/skills/short-drama-pipeline/scripts/compliance_overlay.py \
  --input <project_root>/07_exports/epNN_vN.mp4 --output <project_root>/07_exports/epNN_ai.mp4 \
  --title 《剧名》 --episode EP01 --code 〔节目编号：待平台下发〕 --credit 编剧：〔待填〕 \
  --report <project_root>/09_logs/_delivery_qc/epNN_ai.json
```

- 顺序：先叠层再 `delivery_qc.py`；叠层改变像素与容器，QC 必须测最终交付件。
- 封面：`--cover in.jpg --cover-output out.jpg` 在底部安全区叠同句小字。
- 编号未下发保留占位槽；拿到编号只重编片头段并重跑 QC（`compliance-cn.md` §6）。
- 正式发布构建加 `--require-real-ids`：缺编号、缺署名行，或任一字段仍含「PLACEHOLDER / 待填 / 〔…〕」→ 判 FAIL（退出码 20），占位值不允许流出。
- 只用 `--metadata-only` 可对已叠层文件补标签；`--dry-run` 只打印 ffmpeg 命令、不建输出目录，但 **`--require-real-ids` 在 `--dry-run` 下同样生效**（彩排即出真结论，0.5.10 起），退出码 0 PASS / 20 VERIFY FAIL / 30 ERROR。

## 合规与现场交接（发布 / 对外交付前强制）

- 国内发布前按 `references/compliance-cn.md` 过 P0/P1 清单：备案层级与片头编号、AI 标识四位置 + 元数据（禁止清空 metadata）、内容红线、广告法、未成年人、音乐逐曲授权。三家平台均未公开成片技术规格，厂内母版值不得对外称平台规格；制度处于 2026-09 新规切换期，每 30 天复核。
- 对外交付（平台 / 甲方 / 剪辑 / 混音）前按 `references/production-floor.md` 核对：take log（`takes[]` + `ng_reason`）、`eyeline`/`screen_direction`、handles 头尾分记（校验 `head + tail + delivered == generated`）、stems 清单（与 mix 等长 + sha256）。27 项 dailies QC 中未机器化的板卡/条次项随 take log 落地。

## 第三方技能包引入红线

- MIT / Apache-2.0 / CC0 可引入，保留版权与 NOTICE；MIT-0 可省声明。
- 已引入：Toonflow v1.1.8 技能库（MIT）的镜头语法与视频提示词方法，按本机模型改写为 `references/shot-and-video-craft.md`，来源 commit eecf515；平台画布与节点操作未迁移。
- CC BY-NC-ND、All rights reserved、仓库无 LICENSE 一律不进商用产线；只可读思路，不复制文本、数据与资产。
- 平台绑定执行型 Skill（即梦、WorkRally、AI-HIVE 等）默认不装：会外发素材、写项目、产生计费；安装前须用户逐项授权并核对密钥与上传范围。
- README 自报的成本、测试数与样片效果不作验收证据；以本机跑通并留产物为准。
- **许可处置理由写进版本控制**：因许可排除某资产/依赖/数据时，理由落在承载该处置的文件里（`.gitignore` 行尾注释、`requirements` 段注释、或引入评估台账的对应条目），不落在聊天与 issue——下一个 agent 只能看见盘上的注释。正样本见 X 批 48：同一份代码用 `.gitignore` 注释、README 与文档三处一致写明第三方植被库「许可覆盖渲染图，不含网格与贴图」，并据此排除 `public/*.bin`、`public/tex/`、`public/pano.*`。
- 只查现头许可不够，要查**何时补**：仓库首证日期晚于引用日期即存在无证窗口（X 批 48 的 `LICENSE.md` 在帖时是 404，6.5 天后才补 PolyForm Noncommercial）。

## 与其它技能衔接

- 出图与角色一致性：`comfyui-image` 技能。
- 视频镜头：`comfyui-video` 技能，非阻塞提交。
- 剪辑：本机 `jianying` MCP 生成剪映草稿；导出后核对时长、字幕、音画同步。
- 屏幕/界面类文字（直播 UI、通知、状态栏）不进生成画面：关键帧 prompt 写明 no text/interface，另画透明 PNG 层 `{shot_id}_uionly.png`，剪辑时 overlay 合成。
- 发布流程骨架与合规项：`references/publishing.md`。**任何发布动作必须先获得用户显式授权**，不得自动点击发布。

## 验收清单

- [ ] 每集时长 60–90 秒，`sum(duration)` 与 `duration_target` 精确闭合，镜头数与分镜表一致
- [ ] 每镜只有 3–5 秒且只有一个 `beat`；台词估算时长（4.5 字/秒）不超镜头时长
- [ ] 每镜 takes ≤3；第 3 次失败已转确定性路线并记录三次归因（仅换 seed 的重抽不算新尝试）
- [ ] G2 已标 `h3_feasibility`（A/B/C）；B/C 类按对应路线设计，新场景首镜已探路
- [ ] G4 prompt 全部经 `h3_prompt6.py` 编译（block 0）；G3 动态风险卡 `g4_watch` 已逐项核对
- [ ] 脸部高度 ≥ 画面 15% 的镜已出**原生分辨率**面部裁剪（F23）；侧脸镜的不对称标记按可见侧核对（F22）
- [ ] 带不对称标记的镜已跑 `h3_mark_color.py`：`--box`/`--control` 都在原生网格上取过框（不是目测），`--trim` 等于交付窗口，整镜判词来自 `decide()` 的帧数门槛而不是单帧，逐帧比过 `relief_gain` 与 `control_relief_gain`（对照涨幅不低于疤盒即判「不可判」，F63–F68），且 `盒内浮雕比` 没有塌到 0.5 以下（塌了是 MC-05=量不到标记，不是颊部干净，F69）
- [ ] 每批 H3 提交前跑 `gpu_preflight.py` 得 `go`（`refuse`/`unknown` 不开渲，不下调 `--need-mib` 凑过）
- [ ] 每镜先 `h3_cutdiff.py` 探硬切，再 `h3_camera_lock.py` 跑 ORB/锚点漂移，最后 `h3_frame_match.py` 比**关键帧→成片**取景（前两条只比成片帧之间，看不见静默换景别，F47）；相机锁定失败但 cutdiff 干净 = 推镜，按 `PASS(注)` 接受（F26）；脚本判 `unmeasured`（退出码 1）时**不得**记成 locked，要换路线定性（F28）；G4 的 PASS 必须带 `kept`，`unmeasured` 要写明为什么测不出（F47）；判「拍点没发生」前已看完 n(trim·fps)→n123 的尾部抽帧（F27）；尖峰值贴近阈值时比**形状**不比大小——峰/邻域均值比 ≥10 且只持续 1–2 帧才是切镜，比值 <2 的长平台是运镜（F36）
- [ ] 音轨度量来自 `short_shot_kit.py audio`（`wave` 解析 + 每行带 `32000Hz/2ch` 口径），手算或跳字节的旧数字不作真值（F45/F46）
- [ ] `h3_window_align.py` 退出码 0：plan/spec/shotlist/manifest/timeline 五处窗口一致，且判 PASS 的窗口 == 交付窗口（F27）
- [ ] 定点裁图先 `h3_seq_crop.py --grid` 量框再 `--box` 裁；全程顺序解码，不用 `CAP_PROP_POS_FRAMES` seek
- [ ] take 之间能列出**变了什么**（prompt_sha / keyframe_sha / 构图），仅换 seed 不签新 take
- [ ] 每场有九格空间基准与轴线侧；相邻镜的位置、视线、持物手、动作进度可衔接
- [ ] 视频提示词按 `shot-and-video-craft.md` 的契约写：原台词、说话者口型、OS/VO 不张口、具体声源、起终状态齐全
- [ ] 同场景连续镜头已按 `chain_from` 做尾帧接力，相邻镜无光影/站位跳变
- [ ] G4 锚点镜已先渲并登记在 `G4_QC.md` 首行；前一镜已用锚点首帧按 `end_frame` 反向接上（锚点在开场时注明不适用）
- [ ] ep02 起 `check_continuity.py` 0 error；warning 逐条有处置记录
- [ ] 状态变化（摘盔/换手/换装/添伤）均有 `state_change` 或 `time_jump` 镜，且写 `motivated_by`
- [ ] 同场 `axis_side` 未无故翻转；运动/视线方向连续
- [ ] 角色锚点、道具锚点与 `contracts.yaml` 逐字一致；`forbidden_positive` 词未正向出现在 `prompt`
- [ ] G3 关键帧接触表、G4 首尾帧边界表已签字；G4 的 verdict JSON 正文点名了交付 take（不是关键帧裁图），否则该镜以 `G4_QC.md` 小节为准（F37）
- [ ] `g3_state_gate.py` 退出码 0：状态类验收镜的判定行都带可解析的落盘裁图路径
- [ ] `g4_verdict_gate.py` 退出码 0：每一镜的最新 take 判 PASS，且 PASS 的结论都能解析到落盘证据
- [ ] G3/G4 判定行里的每个数字都带口径（分辨率/帧对/eps、容器字节还是 gzip、实例化面数还是唯一几何、声明时长还是实测时长），见 `references/delivery-qc.md` 的「口径」表；裸数字按未签字处理
- [ ] 连续性台账与上一集成片核对通过（服装/伤势/道具/昼夜/朝向）
- [ ] 角色三项核对（发色/服装编号/标志物）全部通过
- [ ] 所有 `video: true` 镜头有对应 mp4，其余镜头为静帧+运镜；低动态 H3 镜头已改静帧+推拉
- [ ] H3 镜头从动态窗口起剪并有提速倍率记录；每镜帧数 `round(duration*24)` 精确闭合
- [ ] 道具尺度/品类/品牌目检通过（无巨型杯、无瓶罐混入、无真实品牌）
- [ ] 头盔贴纸位置（仅后壳、正面零出现）、持物手、单疤、雨衣 037 四项一致性通过
- [ ] 关键帧无模型烘焙的 UI/文字；界面文字来自透明 PNG 层且逐帧对位
- [ ] 短镜头清单时长闭合、`state_delta` 逐镜可解释；跨集 `state_out→state_in` 与资产哈希无未处置漂移
- [ ] 尾帧接力文件与 `end_state` 已落盘，中断集可从 handoff 直接续跑
- [ ] 节奏审计无未处置的 `long_static` / `still_run` / `hook_gap`
- [ ] 标签/号码/屏幕文字由 `short_shot_kit.py text` 合成，输出时长与底片一致（护栏通过）
- [ ] 配音逐句 ASR 复验无吞字，适配后仍在字幕窗内（atempo ≤ 1.3），且不与下一句重叠
- [ ] `tts_manifest.json` 每行 `text` 与时间线字幕逐字一致（改词必须重配该行）
- [ ] 字幕无错别字，配音与字幕逐句对齐
- [ ] 成片对白窗峰值 −4~−6 dB 无削波；每镜原生音轨与环境床已混入
- [ ] 成片通过 `delivery_qc.py`（无 FAIL）；需要平台交付时派生件已复测并登记 sha
- [ ] AI 标识齐全：片头 0–3 s + 每集片内 + 封面/简介 + 元数据未清空（`compliance-cn.md` §2）
- [ ] 发布前 `compliance-cn.md` §5 P0 清单全通过；编号未下发时片头保留占位槽
- [ ] `08_publish/epNN.md` 状态与实际发布状态一致
