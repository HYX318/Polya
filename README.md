# Pólya · 数学研究与论文润色

Pólya 在本机运行。已有 TeX 稿件可以按证明或段落润色，查看逐项对照，再决定是否写回。新课题使用独立目录，保存文献依据、命题依赖、失败路线、审稿记录和模型用量。

## 快速开始

在 macOS 或 Linux 上使用 Python 3.9 或更新版本。在项目根目录执行下面任意一条命令。

```sh
./polya               # 打开论文编辑器
./polya --research    # 直接打开科研工作台
```

两个页面共用一个本机服务，可从顶栏切换。默认使用本机端口 `8765`，被占用时改试 `8766`，两者都被占用时由系统分配空闲端口。请以终端打印的地址为准。

同一数据目录已有同版本服务时，重复运行命令会打开相应页面，原有任务继续运行。加 `--no-browser` 只打印地址，不打开页面。第一次启动时用 `--port 0` 可让系统分配端口，用 `--port 9000` 可固定端口。要更新代码或更换端口，先暂停任务，在启动服务的终端按 Ctrl-C 后重新运行。也可以用 `python3 polya.py` 启动。

**先试离线示例**　在首页点击「查看 Dini 定理的润色对照」。程序会在应用数据目录创建示例副本，可以在副本上试写回和撤销。启动服务和查看示例都无需安装 npm、TeX 或配置模型。也可直接打开 [Dini 定理](examples/output/dini-comparison.html)、[一致极限定理](examples/output/uniform-limit-comparison.html) 或 [两页 PDF](examples/output/pdf/dini-comparison.pdf)。

**处理自己的稿件**　按[编辑器指南](docs/EDITOR.md#配置写作技能和模型)设置写作技能和模型。真实润色会把选段、相关上下文和写作规则发给所选服务。请只提供已获授权的材料，并在写回前核对改稿。可以先离线列出[多文件示例](examples/multi-file/main.tex)的定理标签。

```sh
python3 review.py list --paper examples/multi-file/main.tex
```

**开始研究**　从「新建课题」选择新目录，或用下面的命令创建一个待补全的示例。已有课题直接打开原目录，跳过 `init`。

```sh
W=.research/nonlocal-continuity
./polya research init --workspace "$W" --brief examples/research/nonlocal-continuity.json
./polya research status --workspace "$W"
```

初始化和查看状态均不调用模型。新课题默认预算为零。请先核对问题、资料授权和预算，再确认启动。已有课题如提示引擎版本变化，按[升级说明](docs/DEVELOPMENT.md#已有课题升级)操作。

写稿前，每条命题都要经过[文献溯源](docs/RESEARCH.md#逐条核查已有结果和证明思路)，即使推导中没有登记引文。打开「独立审稿」可查看结论是否已有、证明借鉴了哪些思路、原文位置和稿件中的署引说明。检索范围限于获授权资料与作者批准的公开查询。

## 按需阅读

| 目标 | 文档 |
| --- | --- |
| 选区、独立复核、批处理、PDF 与撤销 | [论文编辑器](docs/EDITOR.md) |
| 新建课题、授权资料、模型和预算、暂停与恢复 | [科研工作区](docs/RESEARCH.md) |
| 了解命题如何经过证明、审稿和组稿 | [从课题到论文](docs/RESEARCH_FLOW.md) |
| 修改代码、运行测试、更新类型和示例 | [开发指南](docs/DEVELOPMENT.md) |

## 项目布局

- [`src/polya/`](src/polya/) 放 Python 包。根目录保留启动脚本和类型生成入口。
- [`web/static/`](web/static/) 放浏览器直接加载的页面、样式和脚本。
- [`tests/`](tests/) 放单元测试、集成测试、浏览器测试和共用样本。
- [`resources/`](resources/) 放程序读取的写作规范和角色说明。
- [`examples/`](examples/) 放示例稿件、研究模板和离线对照页。

开发环境安装完成后运行 `make check`。运行项目不需要安装开发依赖。
