# Using a Gemini key

## Free keys and your privacy

With a free Google AI Studio key, Google may use what the app sends (your CV and the job texts) to improve its products. A key
from a project with billing enabled does not have this. For your CV, prefer a billing-enabled key.
Source: [Google's price page](https://aistudio.google.com/docs/pricing), row "Used to improve our products".

## Which model does what

| Work | Model |
|---|---|
| Screening, scoring, reading your CV, suggesting keywords | `gemini-3.1-flash-lite` |
| Tailoring a CV, while more than 4 requests of its day are left | `gemini-3.8-flash` |
| Answers, cover letter, messages, while more than 12 are left | `gemini-3.8-flash` |
| Anything above when that model is used up or stays overloaded | `gemini-3.1-flash-lite`, then `gemini-3.5-flash-lite` |

We have not compared the writing of these models yet. Each CV, draft and score records the model that made it (`model_used` in the
check report, `model` in the score).

## Google's limits

Google limits requests per minute, input tokens per minute and requests per day. It counts per **project** and model, not per
key. If other tools use the same project, they share the limits: make a separate project and key for this app. The daily count
starts again at midnight Pacific time.

The app has the limits of a free key built in, as Google's dashboard showed them on 25 December 2026:

| Model | Requests per minute | Input tokens per minute | Requests per day |
|---|---|---|---|
| `gemini-3.1-flash-lite` | 15 | 250,000 | 500 |
| `gemini-3.5-flash-lite` | 15 | 250,000 | 500 |
| `gemini-3.8-flash` | 5 | 250,000 | 20 |

It stays below them (80% per minute, 90% per day) and waits when it has to. When the day is used up, it stops and goes on after
midnight Pacific time. No job is lost.

### Put in your own limits

1. Open <https://aistudio.google.com/rate-limit> and read the three numbers of each model. Paid keys have higher ones.
2. Write them in a file called `compose.override.yaml` next to `compose.yaml` (Docker reads it by itself), on one line, as
   `model=per minute/tokens per minute/per day`:

   ```yaml
   services:
     worker:
       environment:
         JHP_GEMINI_LIMITS: "gemini-3.8-flash=1000/2000000/10000, gemini-3.1-flash-lite=4000/4000000/150000"
   ```

3. Run `docker compose up -d`. If the line cannot be read, the worker log says so and the free limits apply.

## When Google is busy

"High demand" (error 503) means Google has no room for a model right now. It is not your limit. The app waits 5, 15, 45 and 90
seconds between attempts, then uses the next model. All numbers are in `backend/jhp/llm/pacing.py`.

## Later

Google's Flex service costs half, but an answer can take 15 minutes. The app does not use it.
