"""Fictional posting texts long enough to be judged (jhp.domain.description.MIN_DESCRIPTION_CHARS)."""

ML_TEXT = (
    "About the role: you will build and ship ranking models. Python, PyTorch, SQL. 3+ years of experience. "
    "Responsibilities: train and evaluate models, own the feature pipeline, work with product and data engineers. "
    "Requirements: strong software engineering skills, a degree in a quantitative field or equivalent experience. "
    "The office is in Dubai, hybrid, two days a week from home."
)
FILLER = (
    " The team is friendly and works in small groups. You join a stand-up every morning and a review every second week. "
    "We write things down, we ship in small steps and we help each other. Lunch is on us on Thursdays, the coffee is good, "
    "and the building is close to the metro. The interview has three short conversations and no homework."
)


def long_enough(text: str) -> str:
    """`text`, followed by neutral sentences when it is too short to be evaluated."""
    return text if len(text) >= 300 else text + FILLER


WHOLE_PAGE = (
    "Acme Example Recruitment Home Jobs About Sectors Contact Machine Learning Engineer \u2013 Payments "
    + ML_TEXT + " Contact \u00a9 Acme Example 2026"
)
