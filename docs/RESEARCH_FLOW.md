# 从课题到论文的工作流

下图展示模型论文和含辅助引理的论文如何组稿。在「论文与验收」可以先查阅[数学正文](RESEARCH.md#先核对数学正文)，查看章节目录和独立审查意见。正文经复核后才补写摘要与引言。只有单条定理、未锁定模型且未选择应用数学模式时，系统可以在一次写作中完成短稿。

```mermaid
flowchart TB
    taste["跨稿偏好 · resources/STYLE.md<br/>作者约定与数学论文写作规范"]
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
    referee -->|依赖闭合| prior["逐条文献溯源<br/>比对相同或更强结果、方法和定义<br/>无登记引文也要核查"]
    prior -->|需查出处| locate["定位授权原文<br/>核实版本、原句、页码和适用范围"]
    locate -->|条目跨页| continued["逐页定位引句，核对承接关系<br/>三次补查后限一次本机相邻页续读"]
    continued -->|分别核实定义出处和证明用途| prior
    continued -->|仍缺原文| supply
    locate -->|已核实| prior
    locate -->|原件缺失或有疑问| supply["作者补充原文或授权"]
    prior -->|缺少对照资料| supply
    supply -->|重新核查| prior
    prior -->|按已核实的出处署引| draft --> body["独立审查数学正文<br/>核对模型、分节、陈述与证明<br/>逐条核对署引原句与位置"]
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
    class topic,author,supply human
    class taste,memory shared
    class referee,prior,locate,body,check,review,finalcheck independent
```
