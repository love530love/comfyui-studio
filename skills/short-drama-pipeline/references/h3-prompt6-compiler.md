# H3 六段式 prompt 编译器

`scripts/h3_prompt6.py` 把结构化的镜头 plan 编译成 MiniMax H3 的六段式 prompt
（`subject_definitions / summary / retention_analysis / detailed_description /
overall_soundscape / non_diegetic_music`），并对照随包 checklist
（`references/h3_prompt6_checklist.json`，61 项，ORDER-05 交付 59 项 + 新增 DD-19/DD-20）跑机检。
编译器的目的不是"写得好看"，而是让 13 镜之间不可能出现锚点措辞漂移、保留声明
缺行、可见文字自相矛盾这类结构性错误。

## 两个输入文件

### 系列锚点 `anchors`

一个系列一份，身份/道具/场景的措辞只在这里写一次。**画面侧向断言禁止写入**
（`on the right side of the image` 一类）：侧向由生成后抽帧核验，文字侧向不可靠
（DD-14）。解剖学措辞（"on his left cheek"）可以。

```yaml
schema: h3-prompt6-anchors/v1
characters:
  chenmo:
    appearance: "28-year-old Chinese man, short black buzz cut, ... one old pale healed scar on his left cheek ..."
props:
  ice_bag: "transparent bag of ice cubes, completely plain, no label, no print, meltwater dripping"
```

`appearance` 里不出现 `#037` 这类服装编号——编号属于"本镜是否要求可见文字"的
逐镜决定，见下面的 `visible_text`。

### 镜头 plan

```yaml
schema: h3-prompt6-plan/v1
shot: ep03_s001
task_types: [keyframe completion]        # 可组合，用 + 连接，不重复
trim_seconds: 4.0                        # 成片裁切时长；末拍必须 < trim
length_frames: 124                       # 生成片长，124 帧 @24fps ≈ 5.167s
keyframe_shot_size: MS                   # G3 签署时实测的取景档（ECU/CU/MS/WS），DD-19 用它对账
pictures:
  - n: 1
    role: first_frame                    # first_frame | keyframe_anchor | end_frame | storyboard
    file: 03_keyframes/ep03/ep03_s001.png
    description: "medium shot of the man at the doorway, ..."
subjects:
  - n: 1
    anchor: chenmo                       # 从 anchors 注入
    noun: young man
    appears_in: ["Shot 1"]
    features: "soaked yellow delivery raincoat #037"   # 服装等逐镜特征
summary_text: "Convert the keyframe into a five-second hold at the doorway: ..."
retention:
  - label: "<Picture 1>"
    context: "[Shot 1] first frame"
    marker: fully_preserved
    note: "the composition and prop placement of the keyframe hold for the whole shot"
  - label: "<Subject 1>"
    marker: fully_preserved
    note: "identity, wardrobe and the single old scar"
  - label: "<Subject 2>"
    marker: partially_preserved
    note: "meltwater may drip more, the bag stays exactly where it is"
style: "Cold teal night light, shallow depth of field, natural skin tones."
shots:
  - text: "The door holds open; he stands just inside the threshold ..."
    camera: "The camera pushes in very slowly, a small steady amplitude, no pan, no tilt, no cut."
    beats:
      - end_s: 1.5
      - end_s: 3.6
soundscape: "door hinge creak settling, water dripping into the puddle, faint fluorescent buzz"
music: N/A
visible_text: ["#037"]                   # 空列表 = 全画面不可读文字
single_person: true
invariants:
  - "the transparent bag stays on the hallway floor the whole shot"
```

规则：

- `retention` 必须给每个标签恰好一行（编译器缺行直接报 PLAN-ERROR）；标记只能用
  官方固定值，音频行用 `fully_copy / partially_copy / reference / weak_reference`。
- `visible_text` 空 ⇒ 正文写 `no readable text anywhere in frame`；非空 ⇒ 写
  "the only readable text ... is exactly ..." 例外声明。两边同时成立会被 DD-13 拦下
  （ANCHOR 时代的 `#037` 矛盾就死在这里）。
- 运镜写"类型 + 幅度 + 速度"；锁定镜头必须 `no pan / no zoom / no tilt / no cut`。
- `shots[].camera` 直传 shotlist 的 `camera` 字段语义，不得默认改写成 locked-off。ep05 s009 的
  shotlist 写 `handheld follow`、plan 写成「three-second locked-off hold」，渲染忠实跟随 plan，
  机位口径在 G2→plan 这一步就丢了；shotlist 是 `camera` 的唯一真源，plan 只负责把它翻成英文措辞。
- `beats[].end_s` 只用于时长达标校验：末拍 < `trim_seconds` ≤ `length_frames/24`。
  关键动作落在 trim 之后等于拍完被裁掉（DD-15）。
- plan 自述景别必须等于 G3 记录的 `keyframe_shot_size`：只对账 first_frame 描述 / `<Picture 1>` note /
  `style` 三处，正文描述运动不描述取景。写了 `close-up` 又是一句 `medium shot` ⇒ 两条档同现，DD-19 封
  （F56：ep05 s007 的三处 medium 配一张全身 wide，H3 靠重新取景兑现文字，两代 take 都破 locked-off）。
- 细白皮肤标记（scar/blemish/mole/freckle/birthmark/scratch）在否定词 70 字窗口内累计出现 ≥2 次 ⇒ DD-20 封
  （F57：ep05 take 2 三镜 `scarNeg` 2–3 全部因疤 FAIL，同批 print/helmet 否定 3–4 次的 11 镜全过；文本编码器
  不解析否定，禁令=注入）。1 次记 REVIEW。要压住特征就正向描述它该有的样子，`wound`/`bruise`/`cut` 不在词表——
  前者是本管线「never a fresh wound」标准条款，后者由 DD-06 强制。首帧已带的特征只能改像素。

## 用法

```bash
python h3_prompt6.py --plan ep03_s001.yaml --anchors 01_series/continuity/prompt6_anchors.yaml \
    --out-dir 09_logs/prompt6
```

产出 `<shot>.prompt.txt`（六段全文，整段透传进 `MiniMaxH3ImageToVideo.prompt`）、
`<shot>.spec.json`（manifest 的 `prompt_spec`，含 `prompt_sha256`）、
`<shot>.check.json / .check.md`（61 项结果）。block 级失败退出码 1，不得提交生成；
warn 记录不阻断；`REVIEW` 表示该项需要人工复核，不冒充机检通过。

## 接入视频脚本

- `prompt` = 六段全文原样透传，只传 `detailed_description` 会让保留声明退化成散文。
- manifest 里旁挂 `prompt_spec` + `prompt_sha256`；`keyframe_sha256` 变化时强制
  复核 prompt（换图不换词 = 静默漂移）。
- 侧向检查（疤在哪侧、白角是否贴袋）不进 prompt，走生成后像素核验。