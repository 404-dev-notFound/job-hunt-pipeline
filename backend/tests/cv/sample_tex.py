"""A fictional sample CV (.tex) generated at test time. Persona and employers are invented; email uses example.com."""
from __future__ import annotations

EMAIL = "alex.rivera@example.com"

PREAMBLE = r"""\documentclass[letterpaper,11pt]{article}
\usepackage{latexsym}
\usepackage[empty]{fullpage}
\usepackage{titlesec}
\usepackage[usenames,dvipsnames]{color}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{fancyhdr}
\usepackage[english]{babel}
\usepackage{tabularx}
\input{glyphtounicode}
% \usepackage[sfdefault]{FiraSans}
\pagestyle{fancy}
\fancyhf{}
\renewcommand{\headrulewidth}{0pt}
\addtolength{\oddsidemargin}{-0.5in}
\addtolength{\textwidth}{1in}
\addtolength{\topmargin}{-.5in}
\addtolength{\textheight}{1.0in}
\urlstyle{same}
\setlength{\tabcolsep}{0in}
\titleformat{\section}{\vspace{-4pt}\scshape\large}{}{0em}{}[\titlerule \vspace{-5pt}]
\pdfgentounicode=1
\newcommand{\resumeItem}[1]{\item\small{#1 \vspace{-2pt}}}
\newcommand{\resumeSubheading}[4]{
  \vspace{-2pt}\item
    \begin{tabular*}{0.97\textwidth}[t]{l@{\extracolsep{\fill}}r}
      \textbf{#1} & #2 \\
      \textit{\small#3} & \textit{\small #4} \\
    \end{tabular*}\vspace{-7pt}
}
\newcommand{\resumeSubHeadingListStart}{\begin{itemize}[leftmargin=0.15in, label={}]}
\newcommand{\resumeSubHeadingListEnd}{\end{itemize}}
\newcommand{\resumeItemListStart}{\begin{itemize}}
\newcommand{\resumeItemListEnd}{\end{itemize}\vspace{-5pt}}
"""

SUMMARY = ("Data engineer who builds reliable batch and streaming pipelines for logistics teams. "
           "At Northwind Freight I led the migration of 40 nightly jobs to a managed orchestrator.")

EXPERIENCE = r"""\section{Experience}
  \resumeSubHeadingListStart
    \resumeSubheading
      {Data Engineer}{Jan 2022 -- Present}
      {Northwind Freight Ltd}{Springfield, USA}
      \resumeItemListStart
        \resumeItem{Led the migration of 40 nightly jobs to Airflow, cutting failed runs by 35\% over six months.}
        \resumeItem{Built a Kafka ingestion service handling 2,000 events per second for shipment tracking.}
        \resumeItem{Wrote runbooks and trained three analysts on the new warehouse models.}
        \resumeItem{Maintained the Postgres replicas and nightly backups.}
      \resumeItemListEnd
    \resumeSubheading
      {Junior Analyst}{Jun 2019 -- Dec 2021}
      {Contoso Retail Group}{Riverton, USA}
      \resumeItemListStart
        \resumeItem{Supported the weekly sales dashboard used by 12 store managers.}
        \resumeItem{Automated the supplier invoice check in Python and SQL.}
      \resumeItemListEnd
  \resumeSubHeadingListEnd
"""

REST = r"""
\section{Education}
  \resumeSubHeadingListStart
    \resumeSubheading
      {Fabrikam State University}{Riverton, USA}
      {B.S. in Information Systems}{2019}
  \resumeSubHeadingListEnd

\section{Technical Skills}
 \begin{itemize}[leftmargin=0.15in, label={}]
    \small
    \item
    {
     \textbf{Languages:} Python \textperiodcentered{} SQL \textperiodcentered{} Bash \\
     \textbf{Platform:} Airflow, Kafka, PostgreSQL, Docker
    }
\end{itemize}
"""


def sample_cv(summary: str = SUMMARY, experience: str = EXPERIENCE, email: str = EMAIL) -> str:
    return (
        PREAMBLE
        + "\n\\begin{document}\n\n"
        + "\\begin{center}\n    \\textbf{\\Huge \\scshape Alex Rivera} \\\\ \\vspace{1pt}\n"
        + f"    \\small +1 555 010 0100 $|$ \\href{{mailto:{email}}}{{\\underline{{{email}}}}}\n\\end{{center}}\n\n"
        + "%-----------SUMMARY-----------\n\\section{Summary}\n\\begin{flushleft}\n"
        + summary
        + "\n\\end{flushleft}\n\\vspace{-15pt}\n\n"
        + experience
        + REST
        + "\n\\end{document}\n"
    )


MODERNCV = r"""\documentclass[11pt,a4paper,sans]{moderncv}
\moderncvstyle{banking}
\moderncvcolor{blue}
\usepackage[utf8]{inputenc}
\name{Sam}{Okafor}
\email{sam.okafor@example.com}
\begin{document}
\makecvtitle
\section{Profile}
\cvitem{}{Backend engineer with a focus on payment systems and careful operations work for small teams.}
\section{Professional Experience}
\cventry{2020--2024}{Backend Engineer}{Tailwind Payments}{Springfield}{}{
\begin{itemize}
\item Built the refund service used by 8 merchants.
\item Reduced settlement errors by 22\% with a reconciliation job.
\end{itemize}}
\section{Skills}
\cvitem{Languages}{Go, Python, SQL}
\end{document}
"""
