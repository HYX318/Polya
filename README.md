# Pólya · 数学研究与论文润色

**从课题开始**　[科研工作台与命令行](RESEARCH.md) 共用独立本机目录，记录文献依据、命题依赖、推导、失败路线、审稿和费用。研究默认使用 OpenAI Responses API，可按课题[手动切换到 Codex 订阅](RESEARCH.md#手动切换科研执行方式)。创建时不联网，默认预算为零。研究可能以反例、部分结果或缺少资料结束。通过核查并编译的论文由作者最终验收。

**已有 TeX**　[浏览器一键润色](#在浏览器中润色) 和 [批处理](#命令行) 保留原有入口。选中一条证明，Pólya 自动整理上下文，加载本机的 `math-writing`，由写作 agent 改稿，再由独立的复核 agent 对照原文逐项检查。必要时局部返修，原文已经合适时可以保留原样。

## 科研工作区

在项目根目录运行下列命令，即可打开[本机科研工作台](http://127.0.0.1:8765/research.html)。也可以从原编辑器顶栏进入。

```sh
./polya --research
```

1. 点击「新建课题」，选择上级目录并填写新目录名，或直接指定一个空目录或新路径。位置由你决定，`.research` 只是示例。已有课题用「打开研究目录」。
2. 在「参考文件」中从不同文件夹分批多选或拖入资料，填写研究问题或导入问题文件。核对文字和待复制清单后创建课题。清单里的文件会原样复制到新课题的 `ref/`，保留源文件。同名的不同版本会自动编号。
3. **本地文献只需选文件，无需填写书目。** 在「资料与证据」中设置用途和授权。仅用于说明方程的稿件可选「模型参考」。默认先研究问题，只在需要时查找片段。拟引用的依据经独立核查后才能进入证明。
4. 在「模型与预算」选择科研执行方式，再选择研究与写作模型、独立审稿模型和各自的推理级别。下拉菜单与终端共用[模型目录](RESEARCH.md)。API 模式自动匹配 [OpenAI Standard 单价](https://developers.openai.com/api/docs/pricing)，包括 Astra 和 Sol 的短、长两档价格。Codex 订阅使用本机 CLI 登录的 ChatGPT 账号，调用次数和 token 与 API 共用累计上限。核对预算与工具权限后保存。
5. 回到「研究概览」检查待补事项，核对授权范围和费用后明确确认启动。可查看研究目标、当前难点和本轮步骤分布。规划时可以补查跨页定义，查完继续设计路线。已核查的局部结论和未解决的问题分别保留。之后可以关闭浏览器、暂停或从同一目录续跑。

如果参考稿只提供方程中的一部分，可在「问题与条件」[锁定主方程和研究范围](RESEARCH.md#锁定主方程和研究范围)。非局部扩散课题可预览时空周期修订，确认保存后才会按新范围重新研究。

也可以完全使用命令行。下例中的 `W` 可以换成自己的完整路径。可在 `init` 后重复添加 `--ref "文件路径"` 复制多份资料。已有工作区请跳过初始化。

```sh
W=.research/nonlocal-continuity
./polya research init --workspace "$W" --brief examples/research/nonlocal-continuity.json
./polya research status --workspace "$W"
./polya research models --offline
./polya research configure --workspace "$W" --pick-models
./polya research doctor --workspace "$W"
./polya research report --workspace "$W"
```

非局部扩散模板保留了待作者补充的方程、行波定义、速度约定和资料清单，不预设连续性成立。请先按[运行指南](RESEARCH.md)补全输入、授权来源、配置模型和费用。查询模型目录只读取元数据，不发送课题或论文。只有明确确认网页运行、恢复或单次测试，或显式执行对应的 `research run`、`resume`、`probe`，才可能产生科研推理费用。科研工作台不会自动打开或恢复最近的课题。

## 从课题到论文的工作流

下图展示模型论文和含辅助引理的论文如何组稿。在「论文与验收」可以先查阅[数学正文](RESEARCH.md#先核对数学正文)，查看章节目录和独立审查意见。正文经复核后才补写摘要与引言。只有单条定理、未锁定模型且未选择应用数学模式时，系统可以在一次写作中完成短稿。

```mermaid
flowchart TB
    taste["跨稿偏好 · STYLE.md<br/>作者约定与数学论文写作规范"]
    topic(["作者给出课题<br/>已知什么，想回答什么？"])
    memory["本篇共享记忆 · 按版本维护<br/>假设、记号、出处与依赖<br/>证明进度和失败原因"]
    team["Pólya 按子命题分工<br/>各阶段依次遵循本次要求、<br/>本篇约定和跨稿偏好"]
    taste -.-> team
    topic --> team
    memory <--> team

    subgraph explore["前人做到哪里，本文还差哪一步？"]
        direction LR
        lit["文献检索<br/>查到原文的定理和页码<br/>逐项核对假设与证明"] <-->|能直引，还是只能借构造？| research["研究<br/>从特例与临界情形试探猜想<br/>寻找反例，圈定待证命题"]
    end
    subgraph route["先拟主定理，再倒推证明路线"]
        direction LR
        plan["路线设计<br/>按结论分支列出所需引理<br/>说清每条引理用在哪里"] <-->|只需可比，还是得证谁大？| prove["证明推导<br/>分开处理构造与分类<br/>写出关键估计及所用假设"]
    end
    subgraph draft["怎样让读者先看清主结果？"]
        direction LR
        notation["记号与定义<br/>沿用原稿符号，先定义再用<br/>写清变换前后的对应关系"] <-->|哪些记号能省去？| editor["定理与证明编排<br/>主定理前置，按用途组织引理<br/>按数学难点拆分长证明"]
    end
    subgraph scope["全文的说法是否与主定理一致？"]
        direction LR
        align["统稿<br/>从已有结果的局限引出问题<br/>据已证结果写引言与摘要"] <-->|模型论文再核对各分支| model["applied-math-writing<br/>用原模型的量逐项解释结论<br/>数值观察单独陈述"]
    end
    team --> explore --> route --> referee["逐条独立复算<br/>核查命题和依赖，验证候选反例"]
    referee -->|依赖闭合| draft --> body["独立审查数学正文<br/>核对模型、分节、陈述与证明"]
    body -->|写作结构需修订| draft
    body -->|实质缺口| fix
    body -->|通过| scope
    referee -->|有缺口| fix

    scope --> check["独立数学审稿<br/>只看本版稿件和原始依据<br/>逐项复算推导，核对引用<br/>核查量词、端点与极限次序"]
    check -->|指出哪一步缺什么依据| fix["自动补证或另找路线<br/>前提改变就重查相关推导<br/>未决命题仍列为猜想"]
    fix -->|重查受影响的命题| route
    fix -->|反例成立或须改命题| author["作者决定是否调整目标"]
    author -->|确认新目标| team

    polish["润色 · math-writing<br/>点明关键选择的动机<br/>压缩叙述，保留数学推导"]
    review["独立润色复核<br/>只审改动，核对原意与逻辑<br/>逐条检查技能中的写作要求"]
    check -->|通过| polish
    polish -->|有改动| review
    review -->|标出原句与条款，局部返修| polish
    review -->|通过| finalcheck["新上下文复算润色后整稿"]
    finalcheck -->|仍有实质异议| fix
    finalcheck -->|通过| paper(["编译、检查引用、逐页渲染<br/>TeX、Bib、PDF 和证据待作者验收"])
    polish -->|原文未改| paper

    classDef human fill:#fdf0dd,stroke:#b27631,color:#553511
    classDef shared fill:#eaf2fb,stroke:#527aa7,color:#153f64
    classDef independent fill:#e4f4ed,stroke:#318069,color:#114737
    class topic,author human
    class taste,memory shared
    class referee,body,check,review,finalcheck independent
```

## 先看一页证明

可以直接用浏览器打开 [Dini 定理的并排对照](output/dini-comparison.html) 或 [一致极限定理的并排对照](output/uniform-limit-comparison.html)。两页都可以展开定理、隐藏高亮、复制润色后的 TeX。另有 [Dini 定理的两页 PDF](output/pdf/dini-comparison.pdf)，第一页为原稿，第二页为润色稿。

- **Dini 定理**　逐点收敛允许每个点用自己的下标，一致收敛需要一个共同下标。润色稿先提出这个目标，再用开集记录哪些点已经满足误差界。最后用紧性选出有限子覆盖，用嵌套性留下最大下标。
- **一致极限定理**　先解释为什么要用同一个连续函数逼近两个函数值。三角不等式右边的两端由一致收敛同时控制，中间一项才需要选择邻域。

两份样稿使用英语。每个示例的 `main.tex` 是可独立编译的原稿，`after.tex` 是按技能写出的证明环境。日常「一键润色」和默认批处理都不会把样稿的参考答案发给模型。下文的复核盲测会专门用这两份样稿构造测试材料。

## 在浏览器中润色

用 Python 3.9 或更新版本，在项目根目录运行

```sh
python3 polya.py
```

服务只监听本机。默认打开 [本机编辑器](http://127.0.0.1:8765)。可用 `--no-browser` 禁止自动打开，用 `--port 8766` 更换端口。按 Ctrl-C 停止服务。启动时不需要 npm 或 TeX。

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
- 「写作偏好」可修改界面任务的长期偏好与本篇约定。默认偏好来自 `STYLE.md`。仅在论文标签匹配时才采用 `PAPER.md` 的专用约定。

## 命令行

```sh
# 离线复现 Dini 定理的对照
python3 -B tests/model_smoke.py

# 用当前服务和真实 math-writing 重新润色同一份原稿
python3 -B tests/model_smoke.py --run

# 自动选择短稿中唯一的证明，不要求标签
python3 review.py run --paper examples/uniform-limit/main.tex

# 只润色指定文件的正文，支持多个证明，也可以没有主文件
python3 review.py run --file example/sections/limits.tex

# 从主稿获取上下文，只润色其中的一个子文件
python3 review.py run --paper example/main.tex --file sections/limits.tex

# 列出论文标签，按标签选择证明
python3 review.py list --paper example/main.tex
python3 review.py run lem:inner-order --paper example/main.tex
```

`--file` 单独使用时按当前目录解析路径。和 `--paper` 同用时，路径相对主文件所在目录，目标须在该主稿的引用链内。没有指定文件范围或标签时，`review.py run` 只处理能唯一选中的证明。指定标签时，默认润色匹配的证明，没有匹配证明时才选陈述。可指定多个标签，或用 `--all` 逐条处理带标签的命题。结果存放在 `.runs/<本次运行>/`，每项包含 `before.tex`、`after.tex`、`review.md`。命令行不会覆盖论文。加 `--demo` 仅运行固定离线规则。

如需旧版的编辑与复核报告，显式指定 `--language-flow`。完整数学与文献审查使用 `--full-review`，该模式会扩大上下文并可能启用外部检索。`--idea` 保留原有研究问题流程。历史审查记录仍保存在本机。

## PDF 与本地数据

本地浏览器用 KaTeX 排版数学公式。未能排版的公式可以查看原式。正式版面请用 PDF 页签。编译需要本机 TeX 引擎，服务会检测 pdfLaTeX、XeLaTeX 和 LuaLaTeX。仅对可信项目确认编译。编译在单独的临时目录中运行，禁用 shell escape 和项目 latexmkrc。项目在外部修改时，未编辑的缓冲区会自动刷新，存在本地编辑时可比较并合并。

macOS 默认数据目录为 `~/Library/Application Support/Pólya/`，其他 POSIX 环境使用 `$XDG_DATA_HOME/polya` 或 `~/.local/share/polya`。可用 `--data /path/to/app-data` 或 `POLYA_DATA` 指定位置。请放在论文目录之外，一个数据目录同时供一个服务进程使用。`tasks.sqlite3` 与 `workspaces/` 下的恢复日志、编译缓存可能含未发表内容。移除最近记录只移除入口。

## 开发验证

```sh
python3 -B -m unittest discover -v
npm --prefix web install
npm --prefix web run typecheck
npm --prefix web test
npm --prefix web run build
node examples/preview.mjs
```

前端直接使用 `web/` 的源文件，构建会另存到 `web/dist/`。常规测试包含内存 HTTP 处理器、编辑器脚本与日志的联合测试，使用临时副本和模拟模型响应，无需联网。TeX 和 Poppler 检查按本机安装情况执行。`node examples/preview.mjs` 重建两份离线 HTML 对照。

### 单独盲测 OpenAI 复核员

```sh
python3 tests/model_smoke.py --review
python3 tests/model_smoke.py --review --run
```

第一条命令只在本地检查测试材料。第二条命令读取项目的 OpenAI 复核配置，发送两份合成证明的原稿、改稿和 `math-writing`。写作和返修使用预先准备的文本，只有复核请求调用模型，通常两次，最多三次。盲测不读写用户论文。

第一轮在 Dini 定理的改稿中颠倒有限子覆盖的包含方向，同时保留一份正确的一致极限定理证明。复核员收到与正常润色相同的指令，不知道哪里有错。只有复核定位到这处变化、放行正确的对照，并在全新的请求中放行修正后的两份改稿，测试才通过。要连同写作一起测试，可运行 `python3 tests/model_smoke.py --run`。

### 浏览器端到端测试

端到端浏览器测试需要允许监听回环端口并能启动 Chromium。已有 Chrome 时可以设置 `POLYA_BROWSER_CHANNEL=chrome`。此测试使用临时目录，禁止发起科研模型调用。它检查问题文件导入、资料授权、保存和重新打开、四档页面宽度，以及原有的一键润色与撤销。

```sh
(cd web && npx playwright install chromium)
npm --prefix web run e2e
```

