"""Alex Example (fictional): the 44 confirmed facts a one-page CV PDF really parses into. Keys, kinds and order match
what the parser returns (role/start_date/end_date, a numeric year, one list-valued key per skills line, bullets that do
not name their employer); every name, number and address is made up."""
from __future__ import annotations

from contracts.models import FactCard

ROWS: list[tuple[str, dict]] = [
    ("contact", {"name": "Alex Example", "phone": "+1 555 010 0100", "email": "alex.example@example.com"}),
    ("link", {"linkedin": "linkedin.com/in/alex-example"}),
    ("link", {"github": "github.com/alex_example"}),
    ("education", {"institution": "Fabrikam Institute of Technology, Springfield", "degree": "Bachelor of Engineering in Computer Science", "year": 2026, "cgpa": "9.12"}),
    ("bullet", {"text": "Coursework: machine learning, databases, operating systems & networks"}),
    ("experience", {"role": "AI Engineer", "employer": "Northwind", "start_date": "Jun 2026", "end_date": "Nov 2026"}),
    ("bullet", {"text": "Cut record-review time by 91% by building a detection service that scans 3 million support messages a day, masks account numbers before storage and routes uncertain cases to a person, with audit logs for every decision and a rollback path the operations team uses"}),
    ("bullet", {"text": "Built a retrieval assistant over 1,200 policy pages with hybrid search and reranking, raising answer accuracy from 64% to 88% on a hand-labelled set of 400 questions kept by the compliance team"}),
    ("bullet", {"text": "Shipped an evaluation harness in Python that replays 5,000 logged conversations on every prompt change and blocks a release when the regression score drops by more than 2%, now used by 3 squads"}),
    ("bullet", {"text": "Lowered inference cost by 37% by moving short requests to a distilled model, batching embeddings and caching repeated prompts in Redis, without a measurable change in customer satisfaction"}),
    ("bullet", {"text": "Wrote the on-call guide for the model gateway"}),
    ("experience", {"role": "Machine Learning Intern", "employer": "Contoso Logistics (CX)", "start_date": "Jan 2026", "end_date": "May 2026"}),
    ("bullet", {"text": "Built a document pipeline with Tesseract and FastAPI that reads bills of lading in 6 layouts, extracts 42 fields and reaches 96% field accuracy, replacing a manual step that took clerks 11 minutes per file"}),
    ("bullet", {"text": "Trained a layout classifier in PyTorch on 18,000 scanned pages, reaching a 0.94 F1 score on unseen carriers"}),
    ("bullet", {"text": "Containerised 4 services with Docker and added GitHub Actions checks, cutting release time by half"}),
    ("bullet", {"text": "Designed a routing rule engine that assigns 100+ document types to reviewers by licence and region, with tests for every rule"}),
    ("bullet", {"text": "Added tracing to the extraction API, which exposed a slow query and reduced p95 latency by 43%"}),
    ("experience", {"role": "Security Data Intern", "employer": "Tailspin Cybersecurity", "start_date": "May 2025", "end_date": "Jul 2025"}),
    ("bullet", {"text": "Analysed 2 TB of firewall logs with SQL and pandas to find 14 misconfigured rules, and presented the fixes to the network team"}),
    ("bullet", {"text": "Built an anomaly detector for login events with isolation forests, reducing false alerts by 28% over the rule-based baseline"}),
    ("bullet", {"text": "Automated weekly vulnerability reports for 9 clients with Python scripts and templates"}),
    ("project", {"name": "Neural Rainfall Downscaling & Flood Risk Maps for Coastal Cities", "date": "Dec 2025"}),
    ("bullet", {"text": "Trained a U-Net to downscale rainfall grids from 25 km to 5 km, improving RMSE by 22% over bicubic interpolation on 10 years of data"}),
    ("bullet", {"text": "Processed 1.4 TB of climate reanalysis files with xarray and Dask on a single workstation, with checkpoints that let a failed job resume, and published the data card and the preprocessing code"}),
    ("bullet", {"text": "Quantified uncertainty with Monte Carlo dropout and calibrated intervals to within 3% of nominal"}),
    ("bullet", {"text": "Presented the results at a student symposium with 120 attendees"}),
    ("project", {"name": "Robust Perception for Delivery Robots", "date": "May 2025"}),
    ("bullet", {"text": "Defended a traffic-sign classifier against patch attacks with input purification and ensembling, restoring accuracy from 31% to 84%"}),
    ("bullet", {"text": "Benchmarked 5 attack types and 3 defences in one reproducible suite, with fixed seeds and versioned configurations"}),
    ("project", {"name": "Receipt Reader API", "date": "Jan 2025"}),
    ("bullet", {"text": "Served an OCR and entity-extraction model behind FastAPI, with request validation, rate limits and a small web page that lets users correct a field before export"}),
    ("skill", {"languages": ["Python", "SQL", "C++", "Bash"]}),
    ("skill", {"ml_deep_learning": ["PyTorch", "TensorFlow", "scikit-learn", "Transformers (BERT, ViT)", "OpenCV", "XGBoost", "CNNs", "U-Net", "Time series"]}),
    ("skill", {"llm_engineering": ["RAG", "Prompt design", "Fine-tuning", "LoRA", "Evaluation", "Guardrails", "Agents", "Embeddings", "Reranking", "Vector search"]}),
    ("skill", {"document_ai": ["OCR", "Tesseract", "Layout models", "Table extraction", "NER"]}),
    ("skill", {"data_mlops": ["Docker", "GitHub Actions", "FastAPI", "Redis", "PostgreSQL", "MLflow", "Airflow", "pandas", "Spark", "Dask", "AWS", "Linux", "Git", "Grafana", "DVC"]}),
    ("skill", {"security_privacy": ["PII detection", "Threat modelling", "Adversarial robustness", "Access control"]}),
    ("certification", {"name": "Fabrikam Certified Cloud Practitioner"}),
    ("certification", {"name": "Deep Learning Specialisation, Example Online Academy (5 courses)"}),
    ("certification", {"name": "Contoso Associate: Data Engineering"}),
    ("award", {"name": "Winner, Springfield AI Hackathon", "date": "March 2026"}),
    ("bullet", {"text": "Placed 1st of 85 teams with a triage assistant for clinics, built in 36 hours with two teammates"}),
    ("award", {"name": "Dean's Research Scholarship", "date": "April 2025"}),
    ("bullet", {"text": "One of 6 students funded for a semester of supervised research on robust vision models"}),
]
SKILL_QUOTES = {
    "ml_deep_learning": "ML & Deep Learning: ", "llm_engineering": "LLM Engineering: ", "data_mlops": "Data / MLOps: ",
}


def alex_cards(first_id: int = 1) -> list[FactCard]:
    cards = []
    for n, (kind, data) in enumerate(ROWS):
        quote = None
        if kind == "skill":
            key, items = next(iter(data.items()))
            quote = SKILL_QUOTES[key] + ", ".join(items) if key in SKILL_QUOTES else None
        cards.append(FactCard(id=first_id + n, kind=kind, data=data, status="confirmed", provenance="cv_quote", source_quote=quote, ord=n))
    return cards


_CLAUSES = (
    ", documented for the support desk and reviewed with two senior engineers before every monthly release of the service",
    ", with dashboards that show daily volume, error classes and response times to the operations and compliance teams",
    ", after comparing three designs in a short written study that the group still uses when it plans similar work",
)


def alex_long_cards() -> list[FactCard]:
    """The same 44 facts with longer bullets under the jobs and projects: some ten lines too many for one page, even in the smallest layout."""
    out, n = [], 0
    for card in alex_cards():
        if card.kind == "bullet" and 6 <= card.id <= 30 and card.id % 3:
            card = card.model_copy(update={"data": {"text": card.data["text"] + _CLAUSES[n % len(_CLAUSES)]}})
            n += 1
        out.append(card)
    return out
