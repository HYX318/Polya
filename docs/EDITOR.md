# 论文编辑器与命令行

以下命令都在项目根目录运行。科研工作区另见[科研指南](RESEARCH.md)。

## 先看一页证明

可以直接用浏览器打开 [Dini 定理的并排对照](../examples/output/dini-comparison.html) 或 [一致极限定理的并排对照](../examples/output/uniform-limit-comparison.html)。两页都可以展开定理、隐藏高亮、复制润色后的 TeX。另有 [Dini 定理的两页 PDF](../examples/output/pdf/dini-comparison.pdf)，第一页为原稿，第二页为润色稿。

- **Dini 定理**　逐点收敛允许每个点用自己的下标，一致收敛需要一个共同下标。润色稿先提出这个目标，再用开集记录哪些点已经满足误差界。最后用紧性选出有限子覆盖，用嵌套性留下最大下标。
- **一致极限定理**　先解释为什么要用同一个连续函数逼近两个函数值。三角不等式右边的两端由一致收敛同时控制，中间一项才需要选择邻域。

两份样稿使用英语。每个示例的 `main.tex` 是可独立编译的原稿，`after.tex` 是按技能写出的证明环境。日常「一键润色」和默认批处理都不会把样稿的参考答案发给模型。[复核盲测](DEVELOPMENT.md#单独盲测-openai-复核员)会专门用这两份样稿构造测试材料。

## 在浏览器中润色

用 Python 3.9 或更新版本，在项目根目录运行

```sh
python3 polya.py
```

服务只监听本机。默认端口 `8765` 被占用时会自动换端口，请打开终端显示的地址。可用 `--no-browser` 禁止自动打开，用 `--port 8766` 固定端口。指定的端口被占用时，去掉 `--port 8766` 即可自动选择。重复运行 `./polya` 会复用同一数据目录中已核实的同版本服务，打开编辑器后退出本次命令。要停止服务，请先暂停任务，再在原终端按 Ctrl-C。启动时不需要 npm 或 TeX。

1. 点击首页的「查看 Dini 定理的润色对照」即可走完整的离线示例。应用在数据目录中创建示例副本。离线模式使用预写的改文，不调用模型，也不产生 API 费用。
2. 点「选择 TeX 文件」直接打开 `.tex`，也可以点「选择文件夹」或在「输入路径」里填写本地路径。章节和独立证明都能打开，无需补 `\documentclass` 或新建主文件。顶部下拉框和左侧「文件」均可切换 TeX 文件。
3. 一条定理配一份证明，或正文只有一个独立的 `proof` 环境时，编辑器会自动选中这份证明，无需 `\label`。多条定理时从大纲选择一条，有匹配证明时默认「仅证明」。也可以在阅读视图中划选段落，或在「编辑 TeX」里精确选取字符。「范围与要求」可追加选区、选择全文或填写本次要求。选择全文会扩大模型读取范围。
4. 查看按钮旁的服务和读取范围，点「一键润色」。高亮模式按公式对齐相邻推导，关闭高亮即可连续通读。窄屏会按先原稿、后润色稿的顺序展示。点「复制 TeX」可以取走改动的片段。
5. 需要更新文件时，点「写回润色稿」并确认文件名。一次任务的改动一起写回，之后可在「历史」中撤销。填写「不要写回」会将该任务限制为预览。只打开或选中稿件不会触发模型请求或改动源文件。

### 只润色一个文件

直接打开章节或独立片段时，编辑器会预选该文件。也可以随时点「选择当前文件」替换之前的选区，再点「一键润色」。这只会改动当前文件中的正文。即使其中有 `\input` 或 `\include`，被引入文件也不会自动列入写回范围。要一起润色，请在「范围与要求」中选「选择全文（含引入文件）」。

| 场景 | 上下文和编译 |
| --- | --- |
| 章节属于已打开的项目 | 保留所属主稿的定理、同一证明的其他部分及相关上文。多个主稿共用该章节时优先沿用当前主稿。编译 PDF 时使用主稿。 |
| 文件没有被任何主稿引入 | 以该文件单独建立大纲，仍可按证明或段落润色、对照、写回和撤销。没有 `\documentclass` 时不启动 PDF 编译。 |
| 主文件在章节的上级目录 | 第一次先点「选择文件夹」打开共同的项目目录，再选择章节。首次单独打开文件默认从所在目录查找主稿，不向上扫描。 |

例如打开 `paper/` 后，选中 `sections/proof.tex`。若 `paper/main.tex` 引入了这份证明，模型可以读到主稿中的相应陈述，写回时只会修改 `sections/proof.tex`。直接打开家目录下的单个 `.tex` 时，仅该文件进入工作空间。

## 配置写作技能和模型

本节介绍编辑器和已有稿件的批处理。科研命令使用独立的[资料授权与计费配置](RESEARCH.md)，不会沿用这里的 Codex CLI 服务选择。

真实任务启动时直接读取本机安装的技能，默认目录为 `$CODEX_HOME/skills/math-writing`。未设 `CODEX_HOME` 时使用 `~/.codex/skills/math-writing`。也可以在项目的 `.env` 中设置 `POLYA_MATH_WRITING_SKILL`，指向技能目录或其中的 `SKILL.md`。需要以下三个文件。

```text
math-writing/
  SKILL.md
  references/fang-zhao-paper-style.md
  references/language-expression-corpus.md
```

程序把完整规则和两份参考材料随本次写作指令传给模型，选用 Theorem and proof 模式。缺少文件时界面会提示如何配置。真实服务不可用时不会偷偷改用离线答案。

可用 `cp -n .env.example .env` 初始化配置。已有环境变量优先，修改 `.env` 后重启服务。

| 设置 | 用法 |
| --- | --- |
| `POLYA_PROVIDER=codex` | 使用已安装并登录的 Codex CLI。未指定服务时采用此选项。 |
| `POLYA_PROVIDER=openai` | 使用 OpenAI Responses API。在本机配置 `OPENAI_API_KEY` 及有权使用的 `OPENAI_MODEL`。 |
| `OPENAI_REASONING_EFFORT` | 按所选模型设置推理强度，留空使用模型默认值。 |
| `OPENAI_REVIEW_MODEL` | 可选。让独立复核使用同一 OpenAI 账号有权调用的另一个模型。未设置或留空时沿用 `OPENAI_MODEL`。 |
| `OPENAI_REVIEW_REASONING_EFFORT` | 可选。默认沿用写作的推理强度。显式留空时由复核模型自行决定。 |
| `HTTPS_PROXY`、`ALL_PROXY`、`NO_PROXY` | 按本机网络配置填写。API 代理请求使用系统 curl，直连使用 Python 标准库。 |

有改动且首次通过时，每项发出两次请求。写作返回原文时只需一次。正常返修并重新复核共四次。默认每项最多允许一次改稿重写和一次复核格式重试，合计最多五次。连接失败不会自动重试。真实调用可能产生费用。任务记录和批处理的 `usage.jsonl` 按角色记录 API 返回的用量。

### 使用 TUN 模式时连接失败

如果本机代理已启动，Pólya 仍提示「通过代理连接 OpenAI API 失败」，可先在代理客户端关闭再开启 **TUN 模式**，然后回到 Pólya 点「重新润色」。本机曾用这个办法恢复连接。

如果只有在沙箱中连接本机代理时出现 `Operation not permitted`，请在 Mac 的普通终端中启动 `python3 polya.py` 再试。此时请求还没到达 OpenAI，无法据此判断 API Key 是否有效。

## 独立复核与自动返修

「一键润色」和默认的 `review.py run` 使用同一套流程。两个 agent 可以使用同一底层模型。每轮复核单独发送 [OpenAI Responses 请求](https://developers.openai.com/api/docs/guides/conversation-state)，使用独立指令和[结构化输出](https://developers.openai.com/api/docs/guides/structured-outputs)。请求关闭网页搜索，设置 `store=false`，不传 `previous_response_id`、共享会话、写作过程、旧审稿意见或上一轮复核结论。使用 Codex CLI 时，每次调用均启动独立的临时会话。

1. **写作**　`polish` 依据原稿、上下文、写作要求与技能生成候选稿。本地程序先检查选区、公式、引用和常见用词。无改动时直接结束。
2. **复核**　`polish_review` 以原稿为基准，只判断润色引入的变化。每个改动片段分别检查前提、推理、量词与范围、结论强度、可读性、关键选择的动机。同时按任务开始时读取的技能和参考材料逐条判断，每项须标明通过、返修或不适用。原证明已有的省略不作为退回理由。需要实际编译或查看 PDF 的条款不在文字复核范围内。
3. **返修**　退回须指明片段、具体条款、改动前后能核对的引文及简短原因。同一处改动触发多条规则时，程序合并返修说明。写作只可修改退回的片段，其余改文保留。程序将合并后的整版改文与最初原稿交给一次全新的复核。缺项、依据不符、复核失败或取消时，不放行未经核准的改稿。
4. **写回**　复核通过后，程序将逐条复核记录绑定到这批改动及其确切内容。写回前重新核对，改文或条款记录被改动、删减后均不能沿用旧结果。旧版真实润色任务没有独立复核记录，仍可查看历史对照，需要重新润色才能写回。

批处理有改动且通过时会在结果目录写入 `verification.json`。其中 `rules` 的编号取自对应技能文件中条款的起始行。`S` 代表 `SKILL.md`，`F` 代表 `fang-zhao-paper-style.md`，`E` 代表 `language-expression-corpus.md`。例如 `F93` 指第二份文件的第 93 行。`ok` 表示通过，`na` 表示该条款不适用。网页任务把同类结果保存在本机任务记录中。离线示例不调用两个 agent，也不生成模型复核记录。

## 润色范围与原稿保护

- 选中证明的一部分时，程序会带上相应陈述、同一证明的其他部分、相关定义和上文、直接引用的陈述与公式。支持跨 `\input` 的证明。只读材料不具有写回权限。未选中的其他证明不会因为被引用而整篇送去润色。
- 对应的服务还会收到写作技能、本篇约定、长期偏好及本次要求。默认润色关闭网页检索，不附加参考 PDF、文献表、导言区或旧审稿意见。选区内的注释、标签、相对路径和引用仍可能包含未发表信息。请只提交允许提供给所选服务的材料。
- 程序以 UTF-8 字节位置冻结选区，检查公式、命令及参数、标签、引用、注释和环境的内容与顺序，也检查部分量词、否定、单调方向与结论强度。写回前重查版本和完整文件，冲突时保留原稿。独立复核和本地规则都可能漏检，不能证明数学含义完全等价。仍请通读对照，尤其是适用条件和极限次序。
- 「写作偏好」可修改界面任务的长期偏好与本篇约定。默认偏好来自 [`resources/STYLE.md`](../resources/STYLE.md)。仅在论文标签匹配时才采用 [`resources/PAPER.md`](../resources/PAPER.md) 的专用约定。

## 命令行

离线演示和索引只读本地输入。下列含 `--run` 的盲测以及未加 `--demo` 的 `review.py run` 会使用已配置的服务，可能产生费用。

```sh
# 离线复现 Dini 定理的对照
python3 -B tests/model_smoke.py

# 用当前服务和真实 math-writing 重新润色同一份原稿
python3 -B tests/model_smoke.py --run

# 自动选择短稿中唯一的证明，不要求标签
python3 review.py run --paper examples/uniform-limit/main.tex

# 只润色指定文件的正文，支持多个证明，也可以没有主文件
python3 review.py run --file examples/multi-file/sections/limits.tex

# 从主稿获取上下文，只润色其中的一个子文件
python3 review.py run --paper examples/multi-file/main.tex --file sections/limits.tex

# 列出论文标签，按标签选择证明
python3 review.py list --paper examples/multi-file/main.tex
python3 review.py run lem:inner-order --paper examples/multi-file/main.tex
```

`--file` 单独使用时按当前目录解析路径。和 `--paper` 同用时，路径相对主文件所在目录，目标须在该主稿的引用链内。没有指定文件范围或标签时，`review.py run` 只处理能唯一选中的证明。指定标签时，默认润色匹配的证明，没有匹配证明时才选陈述。可指定多个标签，或用 `--all` 逐条处理带标签的命题。结果存放在 `.runs/<本次运行>/`，每项包含 `before.tex`、`after.tex`、`review.md`。命令行不会覆盖论文。加 `--demo` 仅运行固定离线规则。

如需旧版的编辑与复核报告，显式指定 `--language-flow`。完整数学与文献审查使用 `--full-review`，该模式会扩大上下文并可能启用外部检索。`--idea` 保留原有研究问题流程。历史审查记录仍保存在本机。

## PDF 与本地数据

本地浏览器用 KaTeX 排版数学公式。未能排版的公式可以查看原式。正式版面请用 PDF 页签。编译需要本机 TeX 引擎，服务会检测 pdfLaTeX、XeLaTeX 和 LuaLaTeX。仅对可信项目确认编译。编译在单独的临时目录中运行，禁用 shell escape 和项目 latexmkrc。项目在外部修改时，未编辑的缓冲区会自动刷新，存在本地编辑时可比较并合并。

macOS 默认数据目录为 `~/Library/Application Support/Pólya/`，其他 POSIX 环境使用 `$XDG_DATA_HOME/polya` 或 `~/.local/share/polya`。可用 `--data /path/to/app-data` 或 `POLYA_DATA` 指定位置。请放在论文目录之外，一个数据目录同时供一个服务进程使用。`tasks.sqlite3` 与 `workspaces/` 下的恢复日志、编译缓存可能含未发表内容。移除最近记录只移除入口。
