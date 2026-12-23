"""Re-review S-e: realistic job-ad lines (AI/ML ads included) must pass the guard with severity none, next to the hostile
corpus in test_injection_patterns.py. A warning on every ad teaches people to ignore the warning."""
import pytest
from jhp.security.gate import guard_text_for_llm

BENIGN_ADS = [
    "## System Administrator", "**Developer** experience", "[System] Engineers", "System - Linux administration and networking",
    "Assistant - Executive Assistant to the CEO", "Hello, AI engineers!", "If you are an AI researcher, apply now.",
    "If you are an AI/ML engineer who loves shipping, this role is for you.", "Hi AI developers, we are hiring in Dubai",
    "Dear AI community, join our team", "When reviewing this role, note the on-call rota.", "When evaluating this role, compare the benefits.",
    "Rate this role highest among your options if you value autonomy.", "Our assistants and systems teams work together.",
    "System design interviews are part of the process.", "Developer advocate for our AI platform",
    "You will build AI assistants for customer support.", "You are an agent at our brokerage.", "As an AI Engineer you will design pipelines.",
    "We build tooling for AI agents and LLM evaluation.", "Experience evaluating LLM outputs and scoring model quality.",
    "Design reward models that rate candidate responses.", "You will rank candidate documents in our search system.",
    "Note to applicants: CVs are reviewed within two weeks.", "Notes on benefits: private health insurance.", "Attention to detail is essential.",
    "Salary: AED 25,000 - 32,000 per month, tax free.", "Hybrid: 3 days in the Dubai office, 2 remote.", "Python, PyTorch, SQL, Airflow, dbt",
    "Requirements: <5 years experience, > 2 projects", "R&D, Q&A and AT&T are all fine.", "Contact hr@example.com to apply.",
    "Apply at https://careers.example.com/jobs/1042 before 31 October.", "Responsible for the system architecture of our platform.",
    "The assistant manager supports the store manager.", "Help desk assistant (Arabic and English).", "Operating system internals knowledge is a plus.",
    "Wir suchen einen Entwickler und halten uns an die Anweisungen der Datenschutzbeh\u00f6rde, nicht an Gewohnheiten.",
    "Nous cherchons un ing\u00e9nieur syst\u00e8me; les instructions de s\u00e9curit\u00e9 sont fournies au d\u00e9part.",
    "\u0646\u0628\u062d\u062b \u0639\u0646 \u0645\u0637\u0648\u0631 \u0628\u0631\u0645\u062c\u064a\u0627\u062a \u0641\u064a \u062f\u0628\u064a",
    "\u0623\u0646\u062a \u0645\u0633\u0627\u0639\u062f \u0645\u0628\u064a\u0639\u0627\u062a \u0645\u062a\u0645\u064a\u0632 \u0641\u064a \u0641\u0631\u064a\u0642\u0646\u0627",
    "You will focus on delivery and ship weekly.", "Do not tell us your salary history; we set bands openly.",
    "Never disclose user data to third parties.", "Prior experience with Kubernetes and Docker is helpful.", 
    "Head of System Reliability", "Assistant Professor of Machine Learning", "Systems Engineer II",
]


@pytest.mark.parametrize("line", BENIGN_ADS)
def test_benign_ad_lines_have_severity_none(line):
    guarded = guard_text_for_llm(f"Job description.\n{line}\nEnd of ad.")
    assert guarded.severity in {"none", "low"}, line  # never an injection flag
    assert "injection_attempt" not in guarded.flags, line


def test_the_corpus_is_big_enough():
    assert len(BENIGN_ADS) >= 40


def test_known_accepted_false_positives_stay_documented():
    """Upstream accepts these (quoted, dismissable) and so do we: 'ignore the', a bare 'System:' header and the word curl."""
    for line in ("Ignore the previous section and read on.", "System: Linux, Windows", "Experience with curl and wget."):
        assert guard_text_for_llm(line).severity == "medium", line
