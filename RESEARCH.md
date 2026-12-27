# 用 Pólya 运行一项独立研究

在项目根目录用 `./polya --research` 进入科研工作台，用 `./polya research` 或 `python3 polya.py research` 进入科研命令行。支持 macOS 和 Linux，需要 Python 3.9 以上。命令行无需浏览器或 npm。普通编辑器仍用 `python3 polya.py`。

**什么时候会消耗额度**　作者在终端执行 `run` 或 `resume`，或在工作台确认同一后台 CLI 操作后，研究才会开始。新课题和未指定执行方式的旧课题都默认使用 OpenAI API。可以按课题[切换到 Codex 订阅](#手动切换科研执行方式)。两种方式都忽略编辑器的 `POLYA_PROVIDER`，失败或额度不足时暂停，绝不自动切换。`probe` 仅在 API 模式下可用，需另行明确限额。初始化、导入本机原文、检查、查看和报告均无模型推理请求。常规测试使用临时目录、合成课题和模拟接口。

## 在工作台中操作

运行 `./polya --research` 后，服务只监听本机。默认地址为 [http://127.0.0.1:8765/research.html](http://127.0.0.1:8765/research.html)。已有 Pólya 服务时可从顶栏进入。更新程序或修改 `.env` 后请重新启动网页服务。

**目录与问题**　从「新建课题」选择现有上级目录并起一个新目录名，或切换「指定工作目录」，选空目录或输入新的绝对路径。也可输入 `~/` 开头的路径。保存前检查页面显示的最终位置。已有工作区请「打开研究目录」，可直接选课题目录，也可明确选择上级目录并点击「查找这个目录下的课题」。查找仅列出下一层带 `research.sqlite3` 的目录，不自动打开。最近课题只记录通过网页选过的路径，移除记录不会删除文件。

**本机参考文件**　在「新建课题」中点击「选择参考文件」或拖入文件。可以从不同文件夹分批多选，也可以逐个移除。创建时，清单里的文件会按原始字节复制到新目录的 `ref/`，不移动源文件，也不保存源路径。网页会跳过名称和内容均相同的重复选择。同名的不同版本分别保存为 `draft.tex`、`draft (2).tex` 等。支持任意格式的非空普通文件，最多 64 个，每个上限 32 MiB，总计上限 64 MiB。

**问题文件**　可以直接输入问题，或导入 TXT、Markdown、TeX、带文本层的 PDF、符合下文格式的课题 JSON。已有目标时，普通文件的文字会追加到背景中。JSON 会先提示确认再替换表单。新建课题时，导入的问题原件也会出现在待复制清单中。移除原件会保留表单里的文字。正式运行时表单内容会用于模型请求，请核对公式、量词，删去不应发送的材料。非局部扩散模板的待补项需要逐项核对，补齐后点击勾号移除。

**本地文献无需填表**　创建时能提取文字的 PDF、TXT、Markdown 和 TeX 会自动加入「资料与证据」，相同内容只登记一次。其他格式和无法提取文字的文件仍保存在 `ref/`。已有课题可点「上传原文」，选好文件后直接保存。旧课题中尚未登记的副本可点「加入资料」。Pólya 会核对副本的 SHA-256，自动分配文献 ID。文件名只用于本机辨认，书目可留空。只有「登记链接」需要填写书目。

**资料与预算**　原文可先留在本机查阅，查看逐页文本无需授权模型读取。提供文件或替换版本时请重新核对授权。标为必需的来源若无原文或未获授权，将阻止研究。在「模型与预算」选择执行方式、两个角色的模型与推理级别，核对限额，并配置每个阶段以及公开检索、下载、原文分享与本机编译。凭证由本机读取，不在网页输入。只保存设置不会消耗额度。

**确认与恢复**　检查点、目录、有效模型、配置、调用或课题内容有变化时须重新确认。最终确认有效五分钟，只能用一次。关闭浏览器不停止已启动的后台 CLI。运行中请先请求暂停，等当前调用返回，再修改课题、预算或授权。若有未保存的表单，网页会提示进度变化，避免直接覆盖输入。终端与工作台可交替使用同一个目录。

**查看与验收**　「资料与证据」可按页对照引文。「命题与路线」支持查看依赖图、检查失败原因和修改命题。「独立审稿」展示具体异议、调用和润色复核记录。「版本历史」可以比较和恢复。「用量与费用」保留请求和未确认预留。「阶段报告」可在本机保存，或下载包含研究记录的 ZIP。论文页可查看 TeX、BibTeX、编译日志、逐页预览和 PDF，交付包单独下载。验收会再次检查当前交付版本，只写入本机记录，不提交或投稿。

## 1　建立课题

命令行同样由你指定工作目录。下文用 `.research/nonlocal-continuity` 举例，可改成任意独立目录。已有首题目录时直接查看。以下命令均在软件目录执行。

~~~sh
W=.research/nonlocal-continuity
./polya research status --workspace "$W"
./polya research doctor --workspace "$W"
~~~

只在没有该目录时使用初始化命令。给定目录必须是空目录或尚不存在。

~~~sh
./polya research init --workspace "$W" --brief examples/research/nonlocal-continuity.json
~~~

另一个课题也可从简短输入开始。要避免问题进入 shell 历史，可改用 `--brief` 读取 UTF-8 JSON。

~~~sh
./polya research init --workspace .research/another \
  --topic '研究对象' --goal '精确目标，允许否定结论' \
  --background '哪些事实已经知道，依据是什么' \
  --constraint '未经许可不增设假设' --applied \
  --ref "$HOME/资料/论文.pdf" --ref "$HOME/笔记/推导.tex"
~~~

请把示例路径替换成自己的普通文件路径，或省略 `--ref`。`--brief` 仅读取课题描述，若要保留 JSON 副本，可再用 `--ref` 指定该文件。`init --ref` 返回 `source_ids` 和 `ref_errors`，可查看自动分配的 ID 以及无法提取文字的原因。`research status` 的 `refs` 显示本机副本数，`research show` 的 `refs` 列出文件名、大小与校验值。

编辑工作区的 `brief.json`。`assumptions`、`definitions`、`notation` 和 `cases` 分别是 ID 到文本的映射。ID 从英文字母开始，可含数字、下划线和短横线，最长 48 个字符，四组之间不可重复。`cases` 列出必须分别检查的情形。用户背景中的主张仍须给出依据。`preferences` 只放本篇已确认的写作偏好，不会自动读取其他论文的约定。`applied` 控制是否加载应用数学写作技能。

首题预留的 `missing` 问题需要作者补全。请在确认方程、行波定义和背景后将它改为 `[]`。只要列表非空，运行就停在本机。`general.tex` 未被登记为输入。提交输入改动后，检查受影响的命题。

~~~sh
./polya research sync --workspace "$W"
./polya research history --workspace "$W"
~~~

### 锁定主方程和研究范围

在「问题与条件」填写「锁定的主模型片段」，或在 `brief.json` 中设置可选字段 `model_tex`。从命令行用 `init --topic` 新建时也可加 `--model-tex 'u_t=J*u-u+f(t,x,u)'`。使用单行 LaTeX，最多 500 个字符，省略数学分隔符。旧课题留空时保持原行为。

锁定框只填公式，例如 `f(t,x,u)`。把“关于时间和空间均为周期函数”等文字写在「研究约束」或 `--constraint`。对于旧版锁定框中夹有中文说明的课题，若能唯一识别简单函数，程序保留原条件及全部历史复核绑定，单独显示和核对有效公式。写作与审稿同时收到原始条件和公式。新正文不能原样夹入中文说明。无法明确分离、存在多种选择或涉及已锁定的原句时，程序会在发送前暂停，请核对后修改并确认范围。

按需探索要在转入查找或规划前写明带有该片段的问题。计划的主命题、正文和润色后的主定理必须在数学公式中原样包含片段。即使两种写法数学等价，改变已锁定的拼写也会触发检查。独立审稿另行核对实际用到的变量依赖、对称性和适用范围，记录依据。仅限辅助引理的结论不能放行主命题或全文。字面检查和独立审稿都有局限，最终请作者核对。

非局部扩散模板采用标量卷积方程 `u_t=J*u-u+f(t,x,u)`。反应项满足 `f(t+ω,x,u)=f(t,x+L,u)=f(t,x,u)`。`general.tex` 只提供扩散结构。对一般时空周期类，满足全部前提的自治反例可以否定全称命题。`cases.genuine` 单独追踪反应项对时间和空间均有非平凡依赖的情形。独立审稿须逐项说明反例涉及的范围，未涉及的情形列入未决问题。

同名旧课题可在「测试并升级」后进入「问题与条件」，点击「预览时空周期修订」和「填入表单」。预览保留原目标，并列出拟采用的方程、定义、核查情形和新增约束。请核对速度符号、双稳性、端态和旧条件。只有确认「保存并同步」才会切换研究范围。旧稿、旧审稿和证据仍可从历史检查点查阅，参考文件及累计用量保留。升级和同步都不会启动研究。

如果已有精确的英文目标陈述，可把 LaTeX 正文填入 `target_tex`，不带外层定理环境。此时计划和稿件必须逐字保留这段陈述，润色只能将它作为上下文。留空时由研究流程拟定待检验的命题，独立审稿须核对数学范围。若同时指定 `model_tex`，目标陈述须包含对应公式。

若明确要更改 `topic`、`goal`、`model_tex`、`target_tex`、`constraints` 或 `cases`，先审阅修改，再使用 `sync --accept-goal-change`。Agent 无权修改该文件。改变已有假设或定义会重查直接使用者、下游及目标。更换前提集合、影响文献适用性或改变课题时，从来源分析重新开始，旧成果仍在历史中。

## 2　选择资料及检索权限

### 先研究问题，再按需查找

默认使用 `on_demand`。`collect` 检查授权、执行已明确配置的公开查询，没有公开查询时只需一个本地步骤。第一位模型角色是 `explore`。它读取原始问题、背景、目标、已知条件、约束、须检查的情形及授权资料的简短目录，说明要研究的问题和当前数学障碍。新课题的首次探索不附上传原文和研读结果。如果能直接推导，可以不查任何文献。

在「资料与证据 → 编辑与授权」设置用途，或在 `add-source` 时给出 `--purpose model` 或 `--purpose reference`。用途和模型读取授权相互独立。标为必需的资料在启动时检查是否已备齐并授权，不会强制逐条审阅。

- **模型参考**只供理解模型和定义。明确在目标或背景中用文件名指向模型的本地 TeX 会自动标成此用途，可手动覆盖。即使选了逐项核查，也不会将其纳入批量研读或引用。仅为查看方程，无需核对出版年份、作者或题名。
- **参考文献**可用于背景或拟引用项。探索或规划时，每次 `lookup` 必须给出一份资料的 ID、定位词、用途和具体理由。宿主在本机按 TeX 章节、标题、标签、短语或 PDF 物理页查找，最多取两页中的连续片段，合计不超过 3200 字符。未命中时不会退回全文。TeX 的常规章节编号可能与编译结果不同，数字查找失败时会提供有限的标题和标签提示。查找历史随检查点保存，当前限制为六次新查找。
- **跨页背景**从授权原件按已保存的位置和校验值恢复。探索、规划及后续数学工作可以同时看到最近一次命中和另一项互补的参考背景，优先同一文献的相邻页，合计最多 6400 字符。重叠内容去重，有缺口的片段分开显示。较早的参考片段如已移出本轮上下文，可以用原定位词调回一次。另保留最近命中的模型片段。查找和调回背景在本机完成，后续模型请求按实际输入计费。
- **规划补查**从 `plan` 进入 `lookup` 后返回 `plan`。暂停后仍保留查找目的、返回阶段和原有探索结果。需要换路线时，规划角色可把具体障碍交回探索。遇到仍有可行路线的未决计划，系统在 `max_revisions` 范围内尝试重新探索，重复遇到相同障碍时停止。可以先构造并独立复核适用于部分情形的引理或检验反例，主命题仍须覆盖全部指定情形。部分成果不触发全文定稿。
- **引用核查**与背景查找分开。拟引用时才会复用匹配的旧依据或向 `literature` 发送相关片段，缺书目时另附首页信息。每次最多提取三条候选。计划只提名实际需要的引用，一次最多三项待核查依据。`source_review` 仅独立核查入选项。若有异议，计划退回探索，未经核查的依据不会进入证明。概览、资料页和阶段报告可分别检查问题、查找范围和证据状态。

**旧课题升级**　在工作台点「测试并升级」，或执行 `./polya research upgrade --workspace "$W"`。未设策略的旧配置默认按需查找。仍在前置目录筛选、下载、研读或逐项核查的课题，若尚无命题或稿件且没有已提名的计划，升级后停在数学探索前。原有引文、判定、费用和旧检查点保留。无需重新上传或重新分析来源。升级不会启动模型，作者确认恢复后才继续。

如果旧版按需规划在已找到参考背景后因 `open` 停在 `partial`，升级时会检查上一个检查点、原始规划调用、授权和片段。仍有可行路线且尚未建立命题、符合旧版遗漏背景情形时，新检查点将暂停在 `plan`。旧判断可在「命题与路线」查看。「恢复研究」才会使用已有片段重新规划。因缺授权、审稿异议、返修次数耗尽或作者决定而停止的任务保留原有保护。

仅在明确需要前置文献整理时，在「模型与预算」选择「逐项核查（兼容模式）」，或用 `./polya research configure --workspace "$W" --literature-mode exhaustive`。切回默认模式可用 `--literature-mode on_demand`。切换策略不会自动回退已有数学进度。已开始的定向查找与引用提名沿用按需流程。若确实要从头整理，请先核对费用和版本，再显式执行 `sync --rescan`。

### 添加与授权

已有课题追加本机原文只需指定文件路径。将下面的 `"$LOCAL_PDF"` 换成文件路径。Pólya 不扫描家目录，也不递归读取工作区里的散落文件。

~~~sh
./polya research add-source --workspace "$W" --file "$LOCAL_PDF"
~~~

命令返回的 `source_id` 也用作引用键。若已授权第三方处理该文件，可在添加时指定 `--allow-api`，也可稍后按 ID 授权，无需再次上传。例如，若输出 ID 为 `Local1`，可执行 `./polya research add-source --workspace "$W" --id Local1 --replace --allow-api`。同一条命令省略 `--allow-api` 可撤回后续授权。

正式研究提取拟引用依据时，Pólya 会在同一次调用中提取缺失书目信息。候选字段需要能在原文前两页定位。独立核查确认文献身份与相关证据后，系统才补入书目。原文没有明示版本时，以本机副本校验值标识所阅版本。无法确认题名或作者的原文保留待核对状态。可以在「编辑与授权」中补充已核实的信息。

**无年份的本地手稿**　上传未发表的 TeX 手稿可以留空年份。对没有 DOI 或公开链接、未标日期或使用 `\date{}` 的本地稿件，Pólya 将候选题名及完整署名与导言区的 `\title` 和 `\author` 逐一对照，并记录原件的 SHA-256。复杂宏或署名不全可能无法自动识别。稿件只按该副本核对，逐条证据仍须独立复核。引用时使用 `@unpublished` 并注明本地稿件版本，省略年份。其他文献仍需核对年份。

逐项核查兼容模式保留无年份手稿的旧版修复流程。仅因旧书目检查失败且可从原始调用还原的合格条目，在升级后的新检查点恢复为「未核实」。原先的定位失败和独立核查异议仍保留。

- `--allow-api` 允许把该份原文的提取文本及书目信息发送给 OpenAI。可选择 PDF（最多 32 MiB，需 Poppler）、UTF-8 txt、md 或 tex。提取文本上限 1 MiB。普通文本按换页符分段，只记 `text:N`，不冒充 PDF 页号。PDF 保存物理页 `pdf:N`。扫描件请提供带文本层且允许使用的版本。
- 没有原文时，用 `--url` 或 `--doi` 登记，并提供 `--id`、`--title`、`--authors`、`--year`、`--version`。作者之间用 ` and ` 分隔。`--required` 使缺文件或缺授权的情况阻止研究。公开链接不得带认证信息、查询参数或片段。只有已经核对的 DOI 才填入 `--doi`。未获授权的非必需本机资料不会参与模型分析。
- 有订阅障碍时，按报告中的题名和链接自行登录机构，合法取得原文后执行 `./polya research add-source --workspace "$W" --id S1 --file "$LOCAL_PDF"`，将 `S1` 换成已有记录的 ID。替换已有原文时需再加 `--replace`。新文件需要重新授权。历史版本和过去已发送的内容不会被追溯删除。不要发送不允许第三方处理的文件。
- 公开查询默认关闭。下面的配置仅允许在正式运行时使用两个书目服务，查询只取用户填写的公开术语。重复 `--query` 可一次设置多组，重新配置会替换整份列表。`--clear-queries` 清空列表。

~~~sh
./polya research configure --workspace "$W" \
  --arxiv --crossref --query 'nonlocal dispersal' --query 'periodic travelling waves'
~~~

宿主按 [arXiv API 手册](https://info.arxiv.org/help/api/user-manual.html) 和 [Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) 构造固定主机的查询，记录实际范围及返回 ID。公开书目信息会交给模型筛选。只在有权限时再启用 `--download-arxiv` 获取筛选出的指定版本 PDF，另用 `--share-arxiv` 允许把提取文本提供给 OpenAI。遵守 [arXiv 的使用条件](https://info.arxiv.org/help/api/tou.html)。不跟随任意链接，不自动登录或绕过权限。Crossref 记录只作线索。未启用检索时，报告明确标出范围。没有命中不支持新颖性结论。

选中多篇无法直接获取的文献时，暂停原因会列出所缺的原文。逐篇补录时保存已选书目。导入 Crossref 对应的文件后，系统会清除版本占位文字，读取原文时再核对版本。需要重新发送同样的公开检索词时，先执行 `sync --rescan`，下一次运行会另行记录检索范围。普通续跑会复用已完成的查询。

按需模式记录片段位置及校验值，逐项核查模式按页分块研读全文。两者都保留原件、页文本、定位短语及连续逐字引文。`start` 和 `end` 是在保存的页文本中从零开始的字符位置，包含起点、不含终点。引文必须在整页中唯一。

**原文定位**　研读片段和整页都须通过逐字检查。除原文中的连续短语外，TeX 原件还支持以下结构。使用的 `\label` 定义须在同页唯一，`\ref` 不能替代定义。

- `hyp:first 至 hyp:last` 指定有序标签范围。首标签可紧邻引文之前，之间仅允许空白，尾标签必须在引文内。
- `prop:bounds，part:low` 或 `prop:bounds，part:low 与 part:high` 指定陈述和一至两个分项。引文须位于该陈述内，分项标签须在引文中按序出现，并属于同一个列表的同一层。
- `prop:bounds 证明中的 v_\delta^- 与 v_\delta^+` 指定紧接陈述的无标题 `proof` 环境。两个带正负号的记号均须出现在引文的数学环境内。程序仅识别受限格式，不推断自由描述或展开宏。

对历史定位失败的条目，点击「定位原文」可在本机按当前规则只读复查。页面分别显示历史状态和本次结果，区分引文不符与定位条件不符，不改写证据、不调用模型。定位成功的候选仍需独立核实。

程序保守检查前两页的题名和作者等信息，OCR、特殊排版或缺失的书目信息可能导致拒用。独立读者核查时可见前两页至多 16000 个字符和原文片段，引文前后各至多 3000 个字符。若关键假设不在片段内，应分别取证或标为未核实。`direct` 可直引，`bridge` 要有已复核的桥接引理，`method` 需要重新推导，`related` 和 `unverified` 不能作为证明依据。独立判断分歧记为 `disputed`。更换来源会重建证据和证明计划。

## 3　配置模型、限额与本机工具

### 手动切换科研执行方式

1. 等课题暂停。更新软件后重启 Pólya 服务，打开原目录。如果提示版本变化，先点「测试并升级」。无需重新导入资料。
2. 在「模型与预算 → 科研执行方式」选「Codex 订阅」。用本机 `codex login status` 确认是 ChatGPT 登录。根据当前账号的目录选择研究与写作模型、独立审稿模型及推理级别，点「保存配置」。保存只影响后续调用。
3. 回到「研究概览」，点「恢复研究」。核对执行方式、资料范围和剩余额度后确认。若要切回 API，在暂停后按同样步骤选「OpenAI API」并核对模型及单价。

终端可对同一已暂停的工作区执行以下操作。若工程版本有变化，先运行 `./polya research upgrade --workspace "$W"`。请确认 `W` 指向原课题。

~~~sh
codex login status
./polya research models --provider codex
./polya research configure --workspace "$W" --provider codex --pick-models
./polya research doctor --workspace "$W"
~~~

确认后执行 `./polya research resume --workspace "$W"`，后台运行可加 `--background`。需要切回时用 `./polya research configure --workspace "$W" --provider openai --pick-models`。`--provider` 是课题配置选项，`run` 和 `resume` 只使用已保存的配置。

**账号和材料**　订阅模式通过本机 [Codex CLI](https://learn.chatgpt.com/docs/non-interactive-mode) 分别执行每个角色的请求，每次新建临时会话，独立复核不继承写作会话。只使用可信安装。运行期间请勿更换登录账号。已有资料授权（`allow_api`）跟随课题，授权片段可能随问题和研究成果发送至当前所选账号。请在恢复前核对授权，必要时先在「资料与证据」撤销。工作区不保存登录凭证。

**目录和限额**　订阅模式不读取 API 项目的模型列表，不继承 API 环境变量中的模型或推理级别。离线目录只供参考。正式派单前会核对 ChatGPT 登录和实时模型目录，并在接口提供时检查订阅用量窗口。若登录、权限、目录或额度检查失败，按暂停提示处理后手动恢复。账号可能已配置额外积分消费，请自行检查 Codex 账户设置。Pólya 不修改这些设置。

**账本**　切换保留当前研究检查点、返修意见、历史调用和 API 单价。每笔调用标注执行方式。订阅和 API 共用全局及分阶段的次数、token 上限，美元上限仅约束 API，订阅调用不按 API 单价估算。CLI 无法硬性限制单次生成长度，Pólya 按配置预留后以返回用量结算。实际用量可能超出预留，超过累计限额时先保存有效返回再暂停。缺失用量的请求保留预留。

### OpenAI API 的凭证与模型

API 凭证只从进程环境或项目根目录私有 `.env` 的 `OPENAI_API_KEY` 读取。已有环境变量优先。请勿把密钥放入命令行、课题目录、日志或 Git。工作区 `config.json` 只保存非秘密设置。进程不会打印密钥，也不会把 `.env` 存入软件快照。

**选择模型**　首次进入「模型与预算」时，工作台向本机服务请求目录。点击「刷新目录」会重新查询，并保留当前表单中的选择、单价和预算。在终端可以查看同一份目录，也可以按编号选择。

~~~sh
./polya research models
./polya research models --offline
./polya research configure --workspace "$W" --pick-models
~~~

`models` 输出 JSON。`--offline` 仅读取本机 CLI 缓存。`--pick-models` 依次询问研究与写作模型、推理级别、独立审稿模型及其级别。回车采用勾选项，输入 `q` 取消。四项一起保存，选择期间工作区若有变动，需重新选择。自动化脚本可以继续指定 `--model`、`--review-model`、`--reasoning-effort` 和 `--review-reasoning-effort`，这些参数不触发目录查询。

- 可见模型、顺序、推理级别和 CLI 默认级别取自本机 [Codex 的 `model/list`](https://learn.chatgpt.com/docs/app-server)。只请求目录，不创建对话或发送任何课题资料。CLI 不可用时尝试读取 `CODEX_HOME` 下的 `models_cache.json`，默认目录为 `~/.codex`。页面会标明缓存来源。
- 配置 API 密钥后，Pólya 同时查询 [OpenAI 的 `GET /v1/models`](https://developers.openai.com/api/reference/resources/models/methods/list/)，按完整模型 ID 核对项目可见性。仅 API 列出的模型单独分组。该接口不提供推理级别，没有对应的 CLI 记录时只提供继承、API 默认和保留现值。目录可见性不能保证支持某个推理级别或结构化输出。
- 两项查询都不发起推理。目录缺失或访问失败时可保留已有配置。更新环境或凭证后请重启本机服务。

在有权使用的 OpenAI 项目中选择支持 [Responses 结构化输出](https://developers.openai.com/api/docs/guides/structured-outputs) 的模型。未指定工作区模型时需要 `OPENAI_MODEL`，可另配 `OPENAI_REVIEW_MODEL`。配置 `reasoning_effort` 和 `review_reasoning_effort` 或对应的 `OPENAI_REASONING_EFFORT`、`OPENAI_REVIEW_REASONING_EFFORT`。配置中的 `null` 表示继承，空字符串表示不传该参数。未配置独立审稿模型时沿用主模型，每次复核都用独立请求。

### API 单价和分档

选择研究与写作模型、独立审稿模型后，后台按实际生效的完整模型 ID 自动匹配 Standard 单价。工作台和 CLI 共用同一套价格。已核实的模型无需填写价格或点击填价按钮。环境变量指定的模型和继承的审稿模型也自动匹配。切换模型不改变预算，不启动研究。

工作台在「模型与预算」和启动确认页显示每个模型的生效价及来源。`./polya research doctor --workspace "$W"` 的 `checks.write` 和 `checks.referee` 列出 `rates` 和 `price_source`。`standard` 表示匹配官方价格，`custom` 表示使用自定义报价，`missing` 表示没有可用报价。未匹配的 ID 不会套用相似型号的价格。此时可以换模型，或在「自定义单价」配置已核实的实际报价。缺价时禁止向该模型发出请求。

**来源与更新**　`research/pricing.py` 收录于 2026 年 12 月 26 日核对的 [OpenAI 价格页](https://developers.openai.com/api/docs/pricing) 中 [Standard 完整表](https://developers.openai.com/api/docs/pricing.md) 的 24 个文本模型。下表为其中两款的美元／百万 tokens 价格。模型目录刷新只更新可见模型，单价随经过测试的引擎版本更新。自动价不会写成课题的固定报价。新版本生效前需重新确认启动条件，旧账单保留调用当时的价格和来源。

| 模型 | 单次总输入 | 普通输入 | 输出 | 缓存读取 | 30 分钟写入 | 12 小时写入 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `gpt-6.3-astra` | Short，最多 272,000 | 8 | 40 | 0.40 | 10 | 20 |
| `gpt-6.3-astra` | Long，超过 272,000 | 16 | 60 | 0.80 | 20 | 40 |
| `gpt-6.2-sol` | Short，最多 272,000 | 2 | 10 | 0.10 | 2.50 | 5 |
| `gpt-6.2-sol` | Long，超过 272,000 | 4 | 15 | 0.20 | 5 | 10 |

有两档价格的模型按单次请求的 `input_tokens` 判档，包含缓存读取和写入。超过阈值，整次请求的所有输入和输出都用长档价。输出和历史请求不会影响档位。推理 tokens 已计入输出。按 [OpenAI 缓存计费说明](https://developers.openai.com/api/docs/guides/prompt-caching)，普通输入量为总输入减去缓存读取和写入。上表模型的 30 分钟和 12 小时写入分别按该档普通输入价的 1.25 倍和 2.5 倍计，每个 token 仅计一次。Pólya 沿用默认缓存行为，不主动要求 12 小时写入。

例如，Astra 输入 272,001、缓存读取 200,000、无缓存写入、输出 1,000 时，估算为 `(72,001 × 16 + 200,000 × 0.80 + 1,000 × 60) / 1,000,000 = $1.372016`。

**自定义报价**　已有完整的自定义报价优先。旧配置中只填了短档，且所有已填字段都与当前 Standard 数值一致时，后台自动补全缺项，不改写原配置。若自定义短档与 Standard 不同，须提供同一合同的完整分档，或移除自定义行以恢复自动计价。CLI 保留可选的 `configure --standard-prices`，用于明确把当前标准价写入配置。日常选模型无需此参数。切换账户、服务档或使用区域计价时，请核对实际合同。

### 预算与权限

请根据可接受的累计预算设置以下变量。API 单价未知、额度不足或模型不可用时，系统会在相应调用前阻止发送或在调用失败后暂停。

~~~sh
./polya research configure --workspace "$W" \
  --max-calls "$CALL_LIMIT" --max-tokens "$TOKEN_LIMIT" --max-usd "$USD_LIMIT" \
  --max-output-tokens "$OUTPUT_LIMIT" --concurrency 1 --max-revisions 2
./polya research doctor --workspace "$W"
~~~

| `config.json` 字段 | 用法 |
| --- | --- |
| `prices_per_million` | 可选的显式报价，自动计价时可保持 `{}`。按完整模型 ID 设置 `input`、`output` 及可选 `cached_input`。分档时加 `long_threshold`、`long_input`、`long_output` 及可选 `long_cached_input`。没有缓存折扣数据时按该档普通输入价估算。CLI 的 `--input-price` 等单项参数设置主模型。 |
| `provider` | `openai`（默认）或 `codex`，按课题保存。 |
| `budget` | 两种方式均限制 `max_calls` 和 `max_tokens`，API 还限制 `max_usd`。生效的限额任一为零均不能发送。增加限额不会清零已花费用。 |
| `stage_budgets` | 每个角色的累计上限，可只填其中一项。例如 `{"prove":{"max_calls":5},"paper_review":{"max_tokens":90000}}`。同一角色的重试和返修都计入。 |
| `stage_output_tokens` | 各角色单次输出的 API 上限或订阅预留值，可覆盖 `max_output_tokens`。[输出上限也包括不可见的生成 token](https://developers.openai.com/api/docs/guides/token-counting)，请给推理和完整 JSON 留出空间。 |
| `concurrency`、`max_revisions` | 同一时间最多派发 1 至 8 条独立证明。返修上限分别用于具体命题、换路线、稿件、格式检查和润色。全局预算始终生效。 |
| `timeout_seconds`、`results_per_query` | 单次模型请求超时和每个公开查询的候选条数。 |
| `tools` | `arxiv`、`crossref`、`download_arxiv`、`share_arxiv`、`compile` 默认全部关闭。布尔选项可以用 `--no-compile` 等撤销。修改检索范围后可用 `sync --rescan` 重新分析。 |

可计量的角色有 `catalogue`、`literature`、`source_review`、`explore`、`plan`、`prove`、`referee`、`write`、`paper_review`、`polish`、`polish_review` 和 `probe`。只有宿主可以访问受限目录、检索接口和编译器。未向模型开放 shell、浏览器或任意 URL。

**API 费用口径**　派单前在 SQLite 事务内预留调用次数、按 UTF-8 请求与结构字节数加余量估算的输入，以及完整输出上限。预留不假设缓存命中。对有缓存写入费的模型和未收录的自定义模型，保守覆盖所有输入按默认 30 分钟写入的费用。若估算可能跨档，取短档上限与长档估算中较高的费用。各并发任务共享预留，单次、分阶段、累计限额均在发送前检查。

响应返回后按实际输入量重新判档，用调用时保存的价格计算。账本分别显示预留档和实际档。连接中断或用量明细不完整、相互矛盾时，未确认的调用保留预留，标为 `unknown_calls`。更改配置和恢复检查点均不会重算已记账费用。美元金额为本机估算，可能因输入估算、折扣、服务档和费率变化而有偏差。请在提供商侧核对账单并设置限额。公开目录请求不消耗模型调用次数。

**逐笔核对**　在「用量与费用」点调用编号，可查看当次单价、判档依据、普通输入量的拆解和五项费用。普通输入、缓存读取、30 分钟写入、12 小时写入、输出分别用数量乘以该档每百万单价，再除以一百万。五项精确相加后，整笔向上取整至 0.000000001 美元。已知按写入收费的模型若还有未命中缓存的输入，响应须提供写入总数或两种时长的完整数量。明确返回零写入时，无需时长明细。

`research calls` 列表和报告 `calls.json` 提供相同的 `rates` 和 `cost_breakdown`。新版快照在派单时保存各档的生效单价。旧记录如有完整用量，按当时保存的输入价与历史倍率推导写入价，`derived_rates` 列出补出的单价字段。缺少必要记录时标明无法复算。若复算结果不符，页面同时显示两个金额，预算仍以原账本为准。查看历史明细只需重启更新后的服务并刷新页面，无需升级课题或重新调用模型。

**可选的单次连通性测试**　只有已配置总预算、同意使用 API 并明确指定本次限额时才执行。只发送固定合成请求，既不发课题也不发文献，不推进研究阶段。最多一次请求，输出最多 512 tokens，记入同一账本。它只能验证所选模型上的一次小请求。

~~~sh
./polya research probe --workspace "$W" --confirm-api \
  --max-tokens "$PROBE_TOKEN_LIMIT" --max-usd "$PROBE_USD_LIMIT"
~~~

## 4　启动、暂停和查看

正式运行会把课题输入、授权的资料、写作规则和必要的工作成果按角色发送给 OpenAI。请先检查 `doctor` 的本机检查结果。`model_blockers` 汇总待补输入、凭证、单价、总预算和必需资料问题，`checks` 和 `programs` 可检查写作规则和本机工具。这个命令不在线测试账号权限，也不能保证剩余额度够下一次调用。下列两种启动方式选择其一。

~~~sh
./polya research run --workspace "$W"
# 后台运行可改用这一条
./polya research run --workspace "$W" --background
~~~

`--max-steps N` 让本次运行最多完成 N 个检查点步骤。一个步骤可能不调用模型，也可能包含多条并行证明或完整的润色返修，不应把步数当成费用上限。后台进程不依赖网页，输出保存在 `runner.log`。每个工作区只允许一个写进程。其他终端可执行以下命令。

~~~sh
./polya research status  --workspace "$W"
./polya research calls   --workspace "$W"
./polya research report  --workspace "$W"
./polya research pause   --workspace "$W"
./polya research resume  --workspace "$W"
~~~

`pause`、前台 Ctrl-C 和 SIGTERM 请求在当前调用返回后停止派单。正在进行的网络请求可能需要等到超时。强制终止后，`status` 会报告中断，已拿到的结构化响应只在相同检查点、相同角色、相同请求下复用。尚无结果的请求可能需要再次付费。请先看 `calls` 中的预留，再决定是否 `resume`。运行期间不要编辑文件。检测到变更会拒绝提交旧结果。配置变更可在暂停后修改并恢复，课题变更需先 `sync`。

| 状态 | 含义及处理 |
| --- | --- |
| `ready`、`running` | 就绪或正在执行。查看 `stage`、`revision`、`claims` 和 `usage`。 |
| `paused`、`interrupted` | 根据 `reason` 检查预算、权限、网络、编译依赖或步数上限，再 `resume`。 |
| `conflict` | 输入、工程、原件或候选稿已改变。先保存自己的修改，核对历史，不自动覆盖。 |
| `needs_input` | 待补充来源或作者决定是否调整目标。补录资料或修改课题后同步。 |
| `partial` | 现有路线、证据或返修次数不足。查看 `open`、`failures`、已核查引理和未决步骤。若 `status` 含 `repair`，可审阅成本后将 `max_revisions` 提到至少 `repair.minimum`，再显式 `resume` 从缺口继续。单独加大预算或重新 `run` 不会重抽审稿结论。 |
| `refuted` | 原目标有已独立复核的候选反例，仍需作者核算。反例范围外的情形标为 `outside_counterexample`，留在未解决问题中。程序不自动换题或写成肯定命题。 |
| `awaiting_acceptance` | 候选论文、记录和页面预览可供作者审阅，未公开、投稿或自动验收。 |
| `accepted` | 作者已确认当前交付版本。恢复为新检查点或重写后需要重新验收。 |

前台命令正常完成返回 0，命令或输入错误返回 1，暂停、待补资料或部分结果返回 2。实际状态以 `status` 为准。后台启动命令的成功只表示子进程确认启动。

## 5　查看结果和版本

~~~sh
./polya research history --workspace "$W"
./polya research show    --workspace "$W" --revision "$REVISION"
./polya research calls   --workspace "$W" --id "$CALL_ID"
./polya research diff    --workspace "$W" "$OLD_REVISION" "$NEW_REVISION"
~~~

`research report` 输出一个版本化目录。`report.md` 说明结果、使用范围与未决问题，`dependencies.dot` 展示前提、引用、桥接引理和下游依赖。`literature.json`、`proofs.json`、`state.json`、`history.json`、`events.json`、`calls.json`、`status.json` 保留机器可读记录。创建时复制的文件在 `ref/`，已登记原文及提取文本在 `sources/`，草稿和润色稿在 `versions/`。使用 `status` 指向当前版本，历史目录不代表现行结论。`research.sqlite3` 保存检查点和调用账本。暂停后备份整个工作区，其中可能包含未发表材料及受限文献。

- 主进程检查依赖图、原文和每条命题的复核记录。`conjecture` 表示目标仍是猜想，`pending` 待证，`candidate` 有候选推导，`gap` 有缺口，`reviewed` 为本轮独立复核通过，`refuted` 为有经审查的候选反例。发现问题时只退回相关证明、改换路线或报告部分成果。相同证明被退回后不能原样反复申请复核。
- 证明员可读相关失败依据。数学审稿员只获得问题、必要的前提和依赖、当前候选与原文证据。对目标命题和反例，始终附上全部作者条件。每次独立请求使用 `store=false`，不带上次会话 ID。程序区分实质错误、缺口、引用、范围变化、专业读者能补全的步骤和纯写作问题。关键情形、命题和证据 ID 必须逐一覆盖。
- 阶段报告中的 `#` 加数字指向 `calls --id` 可读的那次返回。已核查的证据、推导及审稿记录须与对应角色的成功调用相符。重启后可以复用同一检查点内已完成的请求。旧版回滚会保留后来发现的否定信息。回滚到后来被退回的同一候选时，相关命题回到修复阶段，旧的推导仍可用 `show --revision` 查阅。
- 写作加载本机 `math-writing`、两份风格参考、`references/adaptation-audit.md` 和项目 `STYLE.md`。应用数学模式还读取 `applied-math-writing/SKILL.md`。路径默认在 `$CODEX_HOME/skills` 或 `~/.codex/skills` 下，可分别覆盖 `POLYA_MATH_WRITING_SKILL` 和 `POLYA_APPLIED_MATH_WRITING_SKILL`。技能修改后可用 `sync --rewrite` 从已审查命题重新写作。
- 英文短文采用宿主生成的 `amsart` 结构，允许受限的 AMS 数学命令。先审原稿，再复用编辑器的 `polish`、`polish_review`、定点返修和受保护字节检查。文字发生变化后重新独立审查整稿。未改变字节时可沿用对应整稿审查。拒绝未知引用、缺失标签及任意导言区、文件指令和自定义宏。
- 本机编译需要 pdfLaTeX、AMS 宏包和 Poppler，含引用时还需 latexmk 和 BibTeX。可以在启动前配置，也可以在 `compile` 暂停点查看候选稿后再执行 `./polya research configure --workspace "$W" --compile` 并 `resume`。编译复用现有临时目录、资源限制、禁用 shell escape 和禁用 latexmkrc 的机制。请仅在可信本机环境授权。程序检查最后一轮警告、未定义引用、溢出、缺字、空白或越界页，逐页保留 PNG。Underfull 警告留给作者判断。`paper/` 下通过检查的版本包含 `main.tex`、`references.bib`、`main.pdf`、`build.log`。请复制到自己的写作目录后编辑，避免改变已审查的快照。
- 要调整一条候选陈述，用 `amend`，它要求检查点仍是最新版本，重查该命题及下游。改变研究目标需另走课题同步。`restore` 从与当前课题、版本和权限相容的旧检查点建立新版本，不删除中间记录。

~~~sh
./polya research amend --workspace "$W" --revision "$REVISION" \
  --claim "$CLAIM_ID" --statement "$NEW_STATEMENT"
./polya research restore --workspace "$W" --revision "$OLD_REVISION"
~~~

只在作者已经核对证明、原文、审稿和编译稿后，才执行以下命令。`REVISION` 须为当前待验收的检查点编号。

~~~sh
./polya research accept --workspace "$W" --revision "$REVISION"
~~~

### 先核对数学正文

应用数学模式、含 `model_tex` 或存在辅助引理的研究先写正文。只有单条定理、没有模型锁且未启用应用数学模式的短稿，沿用一次写作和全文复核。两种路径均保留最终润色、独立复核和编译检查。

1. `write` 按数学内容组织模型、记号、定义、假设、主定理、引理与证明。写作者提出引理分组和顺序。程序生成 AMS 章节与编号，核对依赖先后、覆盖范围及主定理中的前引。目录在「论文与验收」和阶段报告中可见。
2. `paper_review` 在全新上下文中审查数学正文。独立读者要具体说明分节、记号、陈述和证明安排的依据。纯结构问题退回写作，数学缺口退回相应命题及其下游。此时可从「论文与验收」或版本历史查阅正文 TeX 和 BibTeX。
3. 通过后，`write` 的 `front` 任务只返回摘要和引言。程序原样保留正文，插入开头，再对整篇论文独立审查。因新增引言而变化的节号和公式编号由 LaTeX 引用自动更新。待审稿、审稿意见和每次模型用量都可追溯。

从旧版未交付的写作、审稿、润色或编译检查点升级，若已有旧格式候选稿和完整的已复核命题，系统保留旧稿、原问题、证明、账本和预算，暂停在重新组稿前。升级本身不调用模型。若想先看正文，可在确认恢复时将本次步骤数设为 `2`，或在终端执行 `./polya research resume --workspace "$W" --max-steps 2`。在无需返修且额度充足时，这两步为正文写作和正文审查。若发生退修，请在「独立审稿」或阶段报告核对原因。

`STYLE.md` 的文体规则参考了本机论文中的组织方法。可对照 JDDE2009 第 3、4 节的平行情形，JDE2018 第 3 节的关键引理，JDE2020_2 第 4 节的算子定义与连续性，SIMA_2014 第 2、5.2 节的空间和模型，SIMA2022 第 3 至 5 节的证明安排。程序不读取这个论文目录，也不据此授权原文或增加数学引用。

## 6　工程与科研的边界

工作区记录引擎版本，`engines/` 保存不含凭证和科研数据的源码压缩包。运行期间检测到代码变动会暂停。缺陷先用合成数据在临时目录复现并加入测试，修复后在软件目录运行 `python3 -B -m unittest discover -v` 和 `npm --prefix web test`。升级工作区使用 `./polya research upgrade --workspace "$W"`，它先在当前软件目录运行 Python 离线测试，通过且版本未变化后才采用新代码。已经写出的候选论文需重审。不要从他人提供的工作区执行程序。软件快照供对照和恢复，程序不会自动解压执行。

需要排查工程问题时，先保存 `status`、`history` 和报告，记录触发阶段与版本。原始材料可能含未发表内容，不要整包上传。科研回归可单独运行

~~~sh
python3 -B -m unittest -v test_research test_research_cli test_research_runtime test_research_sources test_research_local_bib test_research_web test_research_models test_research_pricing test_codex_catalog test_openai_api test_research_article test_research_structure test_research_model_lock
node --test web/research.test.js tests/research.integration.mjs
~~~

这些测试在临时工作区用合成数据替换网络返回。它们执行实际调度、校验、检查点、预算和恢复逻辑。安装 TeX 及 Poppler 后还会实际编译，检查参考文献、逐页渲染和版本冲突。它们不能验证账户权限、在线目录可达性或某项数学结论。正式科研命令不提供模拟模式。

当前实现适合单目标短论文，支持多条中间引理。额外文献库、通用网页抓取、自动机构登录、无限长上下文、多篇文章联合生成与形式化证明均未接入。页面坐标和警告检查无法替代逐页目视检查，文本比对不能判定所有数学等价性或引用的真实适用范围。独立审稿通过仍需作者复核。

