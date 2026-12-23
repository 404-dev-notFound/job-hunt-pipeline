import pytest

from jhp.cv.latex_policy import is_safe_spool_name, scan_tex
from jhp.cv.latex_text import UnrenderableText, brace_group, escape_latex, latex_to_text, mask_comments

GOOD = r"""\documentclass[11pt]{article}
\usepackage[empty]{fullpage}
\usepackage{enumitem,hyperref}
% \usepackage[sfdefault]{FiraSans}
\input{glyphtounicode}
\begin{document}
Hello \href{https://example.com}{site}
\end{document}
"""


def test_escape_covers_all_special_characters():
    assert escape_latex(r"R&D 50% $5 #1 a_b {x} ~ ^ \ ") == (
        r"R\&D 50\% \$5 \#1 a\_b \{x\} \textasciitilde{} \textasciicircum{} \textbackslash{}"
    )


def test_escape_typography_and_refusals():
    assert escape_latex("it\u2019s \u201cquoted\u201d caf\u00e9") == "it's ``quoted'' caf\u00e9"
    for bad in ("\u4e2d", "a\x00b", "\U0001f600"):
        with pytest.raises(UnrenderableText):
            escape_latex(bad)


def test_latex_to_text_projection():
    src = r"\textbf{Cut} latency by 41\% \& saved \$2M~a year \vspace{-2pt} % hidden"
    assert latex_to_text(src) == "Cut latency by 41% & saved $2M a year"
    assert latex_to_text(r"\href{https://example.com}{\underline{site}} 2016--2020") == "site 2016-2020"


def test_mask_and_brace_group():
    masked = mask_comments("a % {x\n{b \\} c}")
    assert len(masked) == len("a % {x\n{b \\} c}")
    span = brace_group(masked, masked.index("\n"))
    assert span is not None and masked[span[0]:span[1]] == "b \\} c"
    assert brace_group("{open", 0) is None


def test_good_file_passes():
    assert scan_tex(GOOD) == []


CORPUS = [
    (r"\write18{curl evil}", "forbidden_macro"),
    (r"\immediate\write18{id}", "forbidden_macro"),
    (r"\input{/etc/passwd}", "forbidden_macro"),
    (r"\input{../../run/jhp-secrets/master.key}", "forbidden_macro"),
    (r"\input /etc/passwd", "forbidden_macro"),
    (r"\include{secret}", "forbidden_macro"),
    (r"\openin5=/etc/passwd \read5 to\x", "forbidden_macro"),
    (r"\openout3=x.tex", "forbidden_macro"),
    (r"\catcode`\%=12", "forbidden_macro"),
    (r"\csname wri\string te18\endcsname{id}", "forbidden_macro"),
    (r"\scantokens{\write18{id}}", "forbidden_macro"),
    (r"\directlua{os.execute('id')}", "forbidden_macro"),
    (r"\ShellEscape{id}", "forbidden_macro"),
    (r"^^5cwrite18{id}", "obfuscation"),
    (r"\verb|%| \write18{id}", "forbidden_macro"),
    (r"\includegraphics{/etc/passwd}", "forbidden_macro"),
    (r"\usepackage{shellesc}", "forbidden_package"),
    (r"\usepackage[a=b]{minted}", "forbidden_package"),
    (r"\usepackage{enumitem,catchfile}", "forbidden_package"),
    (r"\RequirePackage{write18}", "forbidden_package"),
    (r"\documentclass{../../x}", "forbidden_package"),
    (r"\url{a%b} \usepackage{evil}", "ambiguous_comment"),
    (r"\href{x%y}{z}", "ambiguous_comment"),
    # review item 4: bypasses found against the first version of the policy
    (r"\@@input /etc/passwd ", "forbidden_macro"),
    (r"\@input{/etc/passwd}", "forbidden_macro"),
    (r"\@nameuse{immediate}\@nameuse{write}18{id}", "forbidden_macro"),
    (r"\@nameuse{openout}3=x", "forbidden_macro"),
    (r"\verbatim@readfile{/etc/passwd}", "forbidden_macro"),
    (r"\ExplSyntaxOn \sys_shell_now:n {id} \ExplSyntaxOff", "forbidden_macro"),
    (r"\use:c{write}18", "forbidden_macro"),
    (r"\file_input:n {/etc/passwd}", "forbidden_macro"),
    (r"\pdffiledump offset 0 length 100 {/etc/passwd}", "forbidden_macro"),
    (r"\pdfcatalog{/OpenAction << /S /JavaScript /JS (app.alert(1)) >>}", "forbidden_macro"),
    (r"\pdfannot width 1pt height 1pt {/Subtype /Link /A << /S /Launch /F (/bin/sh) >>}", "forbidden_macro"),
    (r"\pdfobj{<< /S /JavaScript >>}", "forbidden_macro"),
    (r"\href{javascript:app.alert(1)}{x}", "forbidden_url"),
    (r"\href{run:/bin/sh}{x}", "forbidden_url"),
    (r"\href{file:///etc/passwd}{x}", "forbidden_url"),
    (r"\Acrobatmenu{Print}{x}", "forbidden_macro"),
    # re-review blocker 2: name builders (the forbidden names never appear in the file)
    (r"\UseName{immediate}\UseName{pdfobj} file {/etc/passwd}", "forbidden_macro"),
    (r"\UseName{immediate}\UseName{pdfobj} file {/var/spool/jhp/in/00000000-0000-0000-0000-000000000000/main.tex}", "forbidden_macro"),
    (r"\ExpandArgs{c}\foo{write}", "forbidden_macro"),
    (r"\IfCsExist{write}{yes}{no}", "forbidden_macro"),
    (r"\ifcsname write\endcsname x\fi", "forbidden_macro"),
    (r"\expandafter\string\csname write\endcsname", "forbidden_macro"),
    (r"\@ifundefined{write}{}{}", "forbidden_macro"),
    (r"\scantokens{\pdfobj}", "forbidden_macro"),
    (r"\filecontents{x.tex}", "forbidden_macro"),
    (r"\input|cat /etc/passwd", "forbidden_macro"),
    (r"\catcode`\\=12 ", "forbidden_macro"),
    (r"\cs_if_exist:cT{write}{x}", "forbidden_macro"),
    (r"\usepackage{import}", "forbidden_package"),
    (r"\usepackage{tikz}", "forbidden_package"),
]


@pytest.mark.parametrize(("snippet", "code"), CORPUS)
def test_injection_corpus_is_rejected(snippet, code):
    violations = scan_tex(GOOD.replace(r"\begin{document}", snippet + "\n" + r"\begin{document}"))
    assert code in {v.code for v in violations}, violations


def test_bad_bytes_and_size():
    assert scan_tex(b"\xff\xfe")[0].code == "bad_input"
    assert scan_tex("a\x00b")[0].code == "bad_input"
    assert scan_tex("x" * 1_000_001)[0].code == "too_large"
    assert scan_tex(b"x" * 1_000_001)[0].code == "too_large"


def test_commented_primitives_on_full_comment_lines_are_not_live():
    assert scan_tex(GOOD + "% \\write18{x}\n") == []
    assert scan_tex(GOOD + "text % \\write18{x}\n") != []


@pytest.mark.parametrize("name", ["main.tex", "cv.pdf", "a-b_c.1.txt"])
def test_spool_names_ok(name):
    assert is_safe_spool_name(name)


@pytest.mark.parametrize("name", ["-shell-escape", "../x.tex", "a/b.tex", "Main.tex", "request.json", "result.json", "", "x" * 65, ".hidden"])
def test_spool_names_rejected(name):
    assert not is_safe_spool_name(name)


def test_acceptable_links_and_pdf_settings_still_pass():
    ok = GOOD.replace(r"\begin{document}", "\\pdfgentounicode=1\n\\begin{document}\n\\href{mailto:a@example.com}{a} \\href{https://example.com/x}{b} \\url{http://example.com}\n")
    assert scan_tex(ok) == []
