# jhp.cv, jhp.drafts and render/ (WP5)

CV pipeline: the user's own `.tex` is parsed into slots; the model returns fact ids and plain wording only; a
deterministic renderer escapes and substitutes it; the fact gate and `cv_guard` check it; the render sidecar
(no network, no shell escape) compiles it; any failure falls back to the base CV.

| Piece | Module |
|---|---|
| Escaping, text projection | `cv/latex_text.py` |
| Static LaTeX policy (copied byte-for-byte to `render/texpolicy.py`) | `cv/latex_policy.py` |
| Slots and renderer (`identity_payload` renders byte-equal) | `cv/slots.py` |
| Fact gate and claim extraction | `cv/fact_gate.py`, `cv/claims.py` |
| Structure guard (legacy `backend/cv_guard.py` port) | `cv/cv_guard.py` |
| Facts: cards, quote check, confirm rules | `cv/facts.py`, `cv/parse.py` |
| Tailoring (`CvBuilder`) | `cv/builder.py` |
| Which entry owns a bullet, key spellings, dates | `cv/fact_groups.py` |
| Page fit of a generated CV: layouts, then what is left out and in which order | `cv/fit.py` |
| Generated CV for PDF/DOCX users; page target; fallback when a user's file does not compile | `cv/bootstrap.py`, `cv/base_cv.py` |
| Rebuild the CVs of prepared jobs (`python -m jhp.cv.regenerate [--tailor] [--job J-0001]`) | `cv/regenerate.py` |
| Drafts: answers, outreach (<=120 words), optional cover | `drafts/service.py`, `drafts/grounding.py`, `drafts/sheet.py` (fact sheet), prompts in `llm/prompts/*.j2` |
| Draft again without scoring: `docker compose exec worker python -m jhp.drafts.redraft J-0001` | `drafts/redraft.py` |
| Spool client / render service | `cv/render_client.py` / `render/watcher.py` |
| Routes / task handler | `api/routers/cv.py` / `worker/handlers/cv.py` |

A generated CV aims at one page below three years of experience, else two. When it is too long, the layout gets tighter and then
the least important facts are left out; the guard report lists them (`left_out_to_fit`) and no wording is changed. `max_cv_pages: 3`
or more in the profile asks for a two-page CV; 2 cannot, because it is the stored default. A user's own `.tex` is never cut.

A draft the fact gate blocks gets one more try with the rules it broke. An answer that is blocked twice is left out; the last part
of `answers.md` names the facts behind each answer and why an answer was not drafted. The step fails only when nothing passes.

Tests (from `backend/`): `python -m pytest tests/cv tests/drafts tests/render tests/api_cv -q -p no:cacheprovider`.
Tests marked `slow` compile real LaTeX and are skipped when `latexmk`/`pdflatex`/`pdftotext` are missing.
All sample CVs are generated at test time (`tests/cv/sample_tex.py`, `tests/cv/pdfs.py`); the repo stores no PDFs.
