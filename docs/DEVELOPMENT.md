# 开发指南

从仓库根目录执行下列命令。Pólya 按源码目录运行，Python 运行时只用标准库。编辑器直接加载 `web/static/`，改完前端刷新页面即可。修改 Python、规则文件或环境配置后请重启服务。

## 一次性准备

需要 Python 3.9 以上、Node.js 20 以上、npm 和 make。开发工具的版本见 [pyproject.toml](../pyproject.toml) 和 [web/package-lock.json](../web/package-lock.json)。Ruff 可装在项目虚拟环境里。

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install --group dev
npm --prefix web ci --ignore-scripts
make check
```

旧版 pip 若不支持依赖组，可用 `python3 -m pip install 'ruff==0.14.14'` 安装同一版本。Makefile 优先使用项目 `.venv/bin/` 下的 Python 和 Ruff，之后在新终端里也可以直接执行 `make check`。使用其他版本时可指定 `make check PYTHON=python3.12 RUFF=/path/to/ruff`。

安装好依赖后，常规检查都可以离线执行。完整的 PDF 回归还需要 TeX、latexmk、BibTeX 和 Poppler。缺少工具时，依赖这些工具的测试会按条件跳过。浏览器端到端测试另行执行。

## 常用命令

| 命令 | 作用 |
| --- | --- |
| `make check` | 检查格式和导入，运行 Python 与前端测试，检查类型、构建和两份离线对照页 |
| `make test` | 只运行 Python 与前端测试。可单独运行 `make test-python` 或 `make test-web` |
| `make lint` / `make format` | 检查或统一 Python、JavaScript 的格式。格式化还会整理 Python 导入 |
| `make typecheck` | 用 TypeScript 检查原生 JavaScript 与浏览器接口类型 |
| `make build` | 从两个 HTML 入口复制浏览器所需资源到 `web/dist/` |
| `make types` | 从 [Python 接口定义](../src/polya/core/contracts/) 生成 [web/contracts.d.ts](../web/contracts.d.ts) |
| `make examples` | 从两份示例稿和网页渲染器生成 `examples/output/*-comparison.html` |
| `make e2e` | 在临时目录启动本机服务，用 Chromium 演练科研和编辑器操作 |

接口或渲染器变动后，把相应的生成文件和源码一起提交。`make check` 会报告过期的生成文件。常规回归用合成数据和模拟响应，不需要模型密钥。

只安装 Python 时也能运行全部 Python 测试。按模块排查时用完整包名。

```sh
python3 -B -m unittest discover -s tests -t . -v
python3 -B -m unittest -v tests.unit.test_architecture tests.integration.test_application
node --test tests/unit/web/state.test.mjs
```

[持续集成配置](../.github/workflows/check.yml) 在推送和拉取请求时使用 Linux、Python 3.12 与 Node.js 22，安装 TeX、Poppler 和 Chromium，运行 `make check` 与 `make e2e`。

## 代码放在哪里

| 目录 | 职责 |
| --- | --- |
| [core](../src/polya/core/) | 项目路径、序列化、错误、校验和浏览器接口定义 |
| [manuscript](../src/polya/manuscript/) | TeX 索引、选区冻结、原文保护、写回、撤销和 PDF |
| [providers](../src/polya/providers/) | 模型服务的配置与请求传输 |
| [review](../src/polya/review/) | 编辑器和批处理共用的阅读上下文、文献证据、润色与复核 |
| [editor](../src/polya/editor/) | 接收审阅请求、调度角色、记录任务、处理重试和作者反馈 |
| [research](../src/polya/research/) | 课题配置、研究流程、文献、命题、用量、论文和检查点 |
| [api](../src/polya/api/) | 本机 HTTP 服务、会话、路由、文件选择与下载 |
| [cli](../src/polya/cli/) | 启动本机服务、科研命令及批量审阅 |

- 依赖从入口指向业务模块，再到基础模块。`editor` 和 `research` 独立使用共用代码。业务模块不导入 CLI 或 HTTP 路由。新增跨层依赖时先核对[依赖测试](../tests/unit/test_architecture.py)。
- 根目录的 `polya`、`polya.py`、`review.py`、`api_contract.py` 仅负责定位源码和调用入口。内部导入使用 `polya.*`。解析项目资源统一用 [core/paths.py](../src/polya/core/paths.py)，不要依赖启动时的工作目录。
- 单元测试放在 [tests/unit](../tests/unit/)，跨模块或需要真实文件系统的场景放在 [tests/integration](../tests/integration/)，浏览器操作放在 [tests/e2e](../tests/e2e/)。共用数据和驱动放在 [tests/fixtures](../tests/fixtures/)，测试模块之间不互相导入。
- [web/static](../web/static/) 中的 `app.js`、`research.js` 是两个页面的入口。编辑器、科研和共用代码分别放在 `editor/`、`research/`、`shared/`。新增脚本用相对路径静态导入，构建会检查依赖缺失和循环。第三方文件和许可证保留在 `vendor/`。
- 浏览器只从静态目录加载前端资产。手稿、密钥、研究数据和日志都应置于静态目录之外。离线测试使用临时副本，开发时也可以用 `./polya --data /path/to/dev-data` 指定独立的编辑器数据目录。

### 从旧目录查找代码

原有启动和批处理命令保持可用。直接导入旧模块的本地脚本需要更新导入路径。下面的 Python 路径都相对于 `src/polya/`。

| 原位置 | 现在的位置 |
| --- | --- |
| `polya.py` | `cli/main.py` 启动服务，`api/application.py` 分发请求，`api/server.py` 处理 HTTP |
| `tasks.py` | `editor/tasks.py` 调度，`editor/store.py` 存取任务，`editor/workflow.py` 执行审查，`editor/retries.py` 处理重试 |
| `manuscript.py`、`workspace.py`、`tex_index.py` | `manuscript/analysis.py`、`manuscript/workspace.py`、`manuscript/tex_index.py` |
| `model_config.py`、`providers.py`、`openai_api.py` | `providers/config.py`、`providers/codex.py`、`providers/openai_api.py` |
| `review.py`、`polishing.py`、`polish_review.py` | `cli/review.py`、`review/polishing.py`、`review/polish_review.py` |
| `research/cli.py`、`research/web.py` | `cli/research.py`、`api/research.py`。诊断和后台启动共用 `research/operations.py` |

网页入口移到 `web/static/app.js` 和 `web/static/research.js`。多文件稿件从 `example/` 移到 `examples/multi-file/`，离线对照页从 `output/` 移到 `examples/output/`。根目录的 `test_*.py` 分到 `tests/unit/` 和 `tests/integration/`。

## 已有课题升级

研究工作区记录了创建检查点时的引擎版本。引擎指纹涵盖启动脚本、`src/polya/` 下的 Python 源码和 `resources/STYLE.md`。目录变化或 Python 格式调整也会改变指纹。开发时先暂停正在运行的课题，等研究进程退出再改代码。

如旧课题提示「引擎版本已变化」，先在原目录核对状态。可在科研工作台选择「测试并升级」，也可以用以下命令。把 `W` 改成实际课题路径。

```sh
W=/path/to/existing-workspace
./polya research status --workspace "$W"
./polya research upgrade --workspace "$W"
./polya research history --workspace "$W"
```

升级在当前软件目录运行离线 Python 测试，核对源码版本和原检查点，通过后才写入新检查点。旧版源码快照、检查点和用量记录继续保留。升级本身不会请求模型或自动续跑。恢复研究前请核对[研究阶段、资料授权和预算](RESEARCH.md)。普通编辑器的任务记录和写回日志沿用原数据目录，无需科研升级。

对于已经完成数学复核、尚未交付且缺少[文献溯源](RESEARCH.md#逐条核查已有结果和证明思路)的旧稿，升级后暂停在 `prior_review`。历史数学复核继续有效，旧的空引文检查不能替代溯源。恢复后先逐条比对原文，再按核实的署引要求组稿。已有交付稿和验收记录继续保留。旧版待验收稿若缺少溯源，请在「论文与验收」选择「补查文献并重新组稿」，或执行 `./polya research sync --workspace "$W" --rewrite`，核对预算后再启动。

## 额外验证

### 浏览器端到端测试

端到端浏览器测试需要允许监听回环端口并能启动 Chromium。已有 Chrome 时可以设置 `POLYA_BROWSER_CHANNEL=chrome`。此测试使用临时目录，禁止发起科研模型调用。它检查问题文件导入、资料授权、保存和重新打开、四档页面宽度，以及原有的一键润色与撤销。

```sh
web/node_modules/.bin/playwright install chromium
make e2e
```

### 单独盲测 OpenAI 复核员

带 `--run` 的命令会向真实服务发送合成样本，可能产生费用。它们与常规检查分开运行。

```sh
python3 tests/model_smoke.py --review
python3 tests/model_smoke.py --review --run
```

第一条命令只在本地检查测试材料。第二条命令读取项目的 OpenAI 复核配置，发送两份合成证明的原稿、改稿和 `math-writing`。写作和返修使用预先准备的文本，只有复核请求调用模型，通常两次，最多三次。盲测不读写用户论文。

第一轮在 Dini 定理的改稿中颠倒有限子覆盖的包含方向，同时保留一份正确的一致极限定理证明。复核员收到与正常润色相同的指令，不知道哪里有错。只有复核定位到这处变化、放行正确的对照，并在全新的请求中放行修正后的两份改稿，测试才通过。要连同写作一起测试，可运行 `python3 tests/model_smoke.py --run`。
