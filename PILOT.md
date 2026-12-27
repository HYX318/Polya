# 审查样例 · Lemma 2.4 的证明能省到哪一步

**结论**　保留引理及最后的平移差论证。现稿已经说清借用的是构造。建议再点明原证明前两步所需的假设，其他推导可以保留。相近结果的检索仍未穷尽，不能据此宣称首次证明。

本次在对话中并行做了文献核查、证明设计与独立审查，合并后又单独复核了下方两句英文。对象为稿件版本 3fcd3f8 的 lem:strong-limiting-waves。未写回手稿。这是一次真实的局部审查，未执行整篇命令行批处理。

## 1　先看下一条引理需要什么

要得到同一列单调函数的两组平移极限、两波的速度序 \(c_-\ge c_+\)，以及两波都未直连时的
\[
0<\alpha_-=\phi_-(+\infty)\le \phi_+(-\infty)=\alpha_+<\beta.
\]
只有“两个极限可比”仍可能有反向的严格序，下一条引理的分类会漏掉一种情形。

| 后续位置 | 实际使用 |
| --- | --- |
| lem:strong-wave-speed-order | 在没有直连波时，分为内端点相等且不稳、相等且稳定、严格有序三类 |
| lem:weak-adjacent-bistable-waves | 借端点强稳定的构造，另核对所取子区间的双稳性 |
| lem:weak-wave-speed-order | 借两波构造和定向的序关系，要在弱竞争假设下重核端点条件 |

## 2　哪些可以引用

[Fang–Zhao (2015)，原文](https://ems.press/content/serial-article-files/32063?nt=1) · [DOI](https://doi.org/10.4171/JEMS/556)

| 核对位置 | 本文对应 | 处理 |
| --- | --- | --- |
| p. 2248，(A1)–(A4) | 平移不变、紧开连续、保序和紧性在 Lemma 2.3 首句 | 可用。紧性可由核的 \(L^1\) 平移连续性及局部 Arzelà–Ascoli 补出 |
| p. 2248，(A5) 的端点条件 | 对 \(z=0,\beta\)，\(\rho(DG(z))<1\)，取 \(e_z=(I-DG(z))^{-1}\mathbf1\gg0\)，归一化后仍有 \(DG(z)e_z\ll e_z\) | Taylor 展开给端点单侧强稳定，Lemma 2.1 给隔离性 |
| (A5) 其余部分 | 本文有 \(\alpha_2<\beta_1<\alpha_1\)，中间不动点并非两两不可比 | 不能直接套 Theorem 3.1 |
| pp. 2252–2256，Lemmas 3.1–3.3、Theorem 3.1 的证明 | 回查辅助引理的证明。上下解迭代、平移取极限、外端点判定只用上面已具备的条件 | 借前两步。第三步用到了无序性及 (A6)，留给本文后续分类处理 |

**建议替换原来引出构造的那一句**

~~~tex
We follow the first two steps in the proof of \cite[Theorem~3.1]{FangZhao2015}.
These steps use only (A1)--(A4) of that paper, which hold by the first
assertion of Lemma~\ref{lem:strong-counter-propagation}, and the one-sided
strong stability of $0$ and $\beta$ verified above.
~~~

## 3　尝试推翻最关键的一步

若 \(d_n=b_n-a_n\ge0\) 不趋于无穷大，就有有界子列。再取子列使 \(d_n\to d\)。由同一子列上的局部一致收敛以及 \(\phi_-\) 连续，对固定 \(x\) 有
\[
\phi_+(x)=\lim_n\phi_n(a_n+x+d_n)=\phi_-(x+d).
\]
令 \(x\to+\infty\) 得 \(\alpha_-=\beta\)，与无直连波矛盾。故 \(d_n\to\infty\)。对固定 \(R>0\)，最终有 \(a_n+R\le b_n-R\)。先令 \(n\to\infty\) 得 \(\phi_-(R)\le\phi_+(-R)\)，再令 \(R\to\infty\) 即得所需方向。

**复核意见**　推导成立。不能在局部一致收敛中直接令空间点随 \(n\) 趋于无穷，也不能把 \(\le\) 润色成 \(<\)。本文已经避开这两个问题。

## 4　检索边界

本轮用公开论文题名、monotone semiflows、multistable propagating terraces、unordered、integrodifference systems 等词检索，并查阅 Fang–Zhao 原证明。[Giletti (2024)，§4、Theorem 4.1](https://proceedings.centre-mersenne.org/item/10.5802/jedp.677.pdf#page=13) 讨论合作反应扩散系统，不能直接代入这里的离散时间卷积映射。[Ding–Li–Liang (2025)](https://www.sciencedirect.com/science/article/pii/S0022123624003999) 只核到公开摘要，仍需查其抽象部分有无更直接的结果。此处未做数据库穷尽检索。
