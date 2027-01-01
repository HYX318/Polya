"""Allowed TeX commands and syntax for research input and article fragments."""

import re

from polya.core.errors import must

# Agents write article fragments, never a preamble, package or BibTeX code.
COMMANDS = set(
    """
begin end label ref eqref cite emph textit textbf textnormal textrm textup textsc text mathrm mathbf
mathcal mathbb mathsf mathfrak mathit mathop mathbin mathrel mathord operatorname
left right middle Big bigg Bigg big bigl bigr Bigl Bigr biggl biggr Biggl Biggr limits nolimits
displaystyle textstyle scriptstyle scriptscriptstyle substack overset underset atop frac dfrac tfrac
binom dbinom tbinom sqrt overline underline overbrace underbrace hat widehat tilde widetilde bar vec dot ddot
prime partial nabla infty int iint iiint oint sum prod coprod lim liminf limsup min max inf sup arg exp log
ln sin cos tan arctan sinh cosh tanh det dim ker gcd mod bmod pmod equiv le leq leqslant ge geq geqslant
neq ne geqq leqq ll gg lesssim gtrsim prec succ preceq succeq sim simeq approx asymp cong propto
subset subseteq subsetneq supset supseteq supsetneq in notin ni cap cup bigcup bigcap setminus emptyset
varnothing forall exists nexists neg not land lor wedge vee implies iff therefore because to mapsto
longmapsto gets rightarrow leftarrow leftrightarrow longrightarrow longleftarrow longleftrightarrow
Rightarrow Leftarrow Leftrightarrow Longrightarrow Longleftarrow Longleftrightarrow xrightarrow xleftarrow
uparrow downarrow nearrow searrow rightharpoonup hookrightarrow rightsquigarrow cdot cdots dots ldots vdots
ddots ast star circ bullet times div pm mp oplus otimes perp parallel mid vert Vert lvert rvert lVert rVert
langle rangle lceil rceil lfloor rfloor lbrace rbrace top bot triangle bigtriangleup triangleq
alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi varpi rho
varrho sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi
Psi Omega ell Re Im hbar aleph colon qquad quad enspace ldotp notag nonumber qedhere
noindent item smallskip medskip par newline allowbreak intertext
""".split()
)
ENVIRONMENTS = set(
    """
equation equation* align align* aligned alignedat multline multline* gather gather* gathered split
cases matrix pmatrix bmatrix vmatrix Vmatrix smallmatrix array enumerate itemize
""".split()
)
TOKEN = re.compile(r"\\([a-zA-Z@]+|.)|[{}%#]|\\$", re.S)
LABEL_ID = re.compile(r"[a-zA-Z][a-zA-Z0-9:._-]*")


def fragment(value):
    must(
        "^^" not in value and "\x00" not in value and "\x7f" not in value and chr(96) * 3 not in value,
        "不允许代码块或 TeX 转义序列。",
    )
    depth, stack = 0, []
    for token in TOKEN.finditer(value):
        command = token[1]
        if command is None:
            must(token[0] in "{}", "正文不能含注释、宏参数或不完整命令。")
            depth += 1 if token[0] == "{" else -1
            must(depth >= 0, "正文括号不匹配。")
        elif len(command) == 1 and not command.isalpha():
            must(command in r"\,;:! ()[]{}|%&#_$/'" + '"', "不允许的 TeX 控制符。")
        else:
            must(command in COMMANDS, "正文包含未授权的 TeX 命令 " + command[:60] + "。")
            if command in {"begin", "end"}:
                match = re.match(r"\s*\{([a-zA-Z*]+)\}", value[token.end() :])
                must(match and match[1] in ENVIRONMENTS, "只允许正文数学和列表环境。")
                if command == "begin":
                    stack.append(match[1])
                else:
                    must(stack and stack.pop() == match[1], "正文环境不匹配。")
            if command in {"label", "ref", "eqref", "cite"}:
                match = re.match(r"\s*(?:\[[^\]{}]*\]\s*)?\{([^{}]+)\}", value[token.end() :])
                must(
                    match and all(LABEL_ID.fullmatch(k.strip()) for k in match[1].split(",")),
                    "请使用字面标签和引用键。",
                )
    must(depth == 0 and not stack, "正文含未闭合环境或括号。")
    return value.strip()
