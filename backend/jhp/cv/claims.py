"""Claim extraction for the fact gate: numbers, tool names, named entities, scope verbs, reach phrases.

Derived from the verify-cv-facts gate of the upstream job-search agent project (c) Santiago Fernández de Valderrama, MIT licence. Python port of the
behaviours of its verify-cv-facts.mjs (count/metric claims with magnitude folding, spelled numbers, tool-shaped
tokens, scope-verb tiers, adoption/reach phrases, delegated authorship), not of its code.

Everything here is pure string analysis: no I/O, no model calls. English only; other languages are reported by
the gate as "not checked" rather than silently passed.
"""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

_FOLDS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})

# --------------------------------------------------------------------------- numbers

_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
NUMBER_RE = re.compile(
    rf"(?<![\w.])(?<![A-Za-z]-)[$€£]?(?P<num>{_NUM})"
    r"(?:\s?(?P<word>thousand|million|billion)\b|(?P<suf>[kKmMbB])\b)?"
    r"(?:x\b)?\s?(?P<pct>%|percent\b|per\s?cent\b)?(?![\w])",
    re.IGNORECASE,
)
_MAGNITUDE = {"k": Decimal(1000), "thousand": Decimal(1000), "m": Decimal(10**6), "million": Decimal(10**6),
              "b": Decimal(10**9), "billion": Decimal(10**9)}

_UNITS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
          "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_SPELLED = re.compile(
    r"\b(?:(?P<tens>" + "|".join(_TENS) + r")(?:[- ](?P<unit>" + "|".join(list(_UNITS)[:9]) + r"))?|(?P<single>"
    + "|".join(_UNITS) + r")|(?P<hundred>hundred)|(?P<thousand>thousand))\b",
    re.IGNORECASE,
)
METRIC_NOUNS = frozenset((
    "users customers clients employees engineers teams companies partners organizations organisations countries hours "
    "days weeks months years minutes seconds requests documents workflows pipelines agents interviews applications "
    "reports sessions commits repositories repos modules tools servers nodes datasets deployments services downloads "
    "projects integrations tests staff people technicians contractors vendors scientists researchers volunteers "
    "students patients interns mentees hires sites offices stores markets regions products features models releases "
    "squads analysts managers developers events jobs queries tickets incidents audits courses workshops members"
).split())
YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")


def _fmt(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def numeric_claims(text: str) -> set[str]:
    """Canonical numeric claims in `text`: '41%', '12000' (for 12,000 / 12k / 12 thousand), spelled numbers with a counted noun."""
    folded = unicodedata.normalize("NFC", text).translate(_FOLDS)
    claims: set[str] = set()
    for m in NUMBER_RE.finditer(folded):
        try:
            value = Decimal(m.group("num").replace(",", ""))
        except InvalidOperation:
            continue
        mag = (m.group("word") or m.group("suf") or "").lower()
        if mag:
            value *= _MAGNITUDE[mag]
        claims.add(_fmt(value) + ("%" if m.group("pct") else ""))
    for m in _SPELLED.finditer(folded):
        after = re.findall(r"[A-Za-z]+", folded[m.end():m.end() + 60])[:4]
        if (m.group("single") or "").lower() == "one" and not any(w.lower() in METRIC_NOUNS for w in after):
            continue  # "one" is mostly a pronoun; every other spelled number is a quantity claim
        if m.group("tens"):
            value = _TENS[m.group("tens").lower()] + (_UNITS[m.group("unit").lower()] if m.group("unit") else 0)
        elif m.group("single"):
            value = _UNITS[m.group("single").lower()]
        else:
            value = 100 if m.group("hundred") else 1000
        claims.add(str(value))
    return claims


_QUANT_WORDS = re.compile(
    r"\b(?:double[sd]?|doubling|triple[sd]?|tripling|quadruple[sd]?|halved|halving|half|dozens?|hundreds|thousands|millions|billions|"
    r"(?:two|three|four|five|ten)fold|tenfold)\b", re.IGNORECASE)
_SYMBOL_QUANT = re.compile(r"[\u00bc-\u00be\u2150-\u215e\u00b2\u00b3\u00b9\u2070-\u2079\u2080-\u2089]")


def quantity_words(text: str) -> set[str]:
    """Number-like words that carry a size claim without a digit ('tripled', 'a dozen', 'hundreds', fractions, superscripts)."""
    folded = unicodedata.normalize("NFC", text)
    words = {re.sub(r"(?:d|s|ed)$", "", m.group(0).lower()) for m in _QUANT_WORDS.finditer(folded)}
    return words | set(_SYMBOL_QUANT.findall(folded))


def _noun_stem(noun: str) -> str:
    noun = noun.lower()
    return noun[:-1] if noun.endswith("s") and not noun.endswith("ss") else noun


def number_noun_pairs(text: str) -> set[tuple[str, str]]:
    """(number, counted noun) pairs: '12 years' binds 12 to years, so '12 store managers' cannot vouch for '12 years'."""
    folded = unicodedata.normalize("NFC", text).translate(_FOLDS)
    pairs: set[tuple[str, str]] = set()
    for m in NUMBER_RE.finditer(folded):
        if m.group("pct"):
            continue
        after = re.findall(r"[A-Za-z]+", folded[m.end():m.end() + 80])[:5]
        noun = next((w for w in after if w.lower() in METRIC_NOUNS), None)
        if noun is None:
            continue
        try:
            value = Decimal(m.group("num").replace(",", ""))
        except InvalidOperation:
            continue
        mag = (m.group("word") or m.group("suf") or "").lower()
        pairs.add((_fmt(value * _MAGNITUDE[mag] if mag else value), _noun_stem(noun)))
    return pairs


def is_year(claim: str) -> bool:
    return YEAR_RE.match(claim) is not None


# --------------------------------------------------------------------------- tokens, tools, entities

KNOWN_TECH = frozenset((
    "kubernetes k8s docker terraform ansible aws gcp azure react angular vue svelte kafka spark hadoop hive airflow dbt "
    "snowflake bigquery redshift databricks tensorflow pytorch keras sklearn pandas numpy scipy jupyter python java "
    "javascript typescript golang rust ruby php scala kotlin swift sql nosql postgres postgresql mysql sqlite mongodb "
    "redis elasticsearch kibana grafana prometheus jenkins github gitlab linux bash fastapi django flask spring graphql "
    "grpc rabbitmq celery nginx openai langchain llm rag gpt xgboost lightgbm tableau looker powerbi excel salesforce "
    "jira confluence figma sap oracle cassandra dynamodb lambda s3 ec2 mlflow kubeflow sagemaker vertex hugging "
    "huggingface opencv nlp etl elt ci/cd cicd devops mlops dataops microservices serverless microsoft google amazon meta apple stripe shopify netflix uber airbnb oracle sap ibm intel nvidia openai anthropic databricks cloudflare datadog splunk "
    "bash zsh powershell cuda spark flink beam kafka nifi trino presto dagster prefect argo helm istio envoy vault consul nomad"
).split())
COMMON_ACRONYMS = frozenset((
    "api ui ux kpi kpis ci cd qa okr okrs sla slas roi pr hr it ai ml us uk uae eu usd eur gbp aed b2b b2c saas faq cv "
    "ceo cto cfo vp mba bsc msc phd ba bs ms id pdf csv json xml html css http https url crm erp pm po sdlc tdd bdd "
    "ok vs etc eg ie am pm"
).split())
COMMON_CAPITALISED = frozenset((
    "i i'm i've i'd i'll monday tuesday wednesday thursday friday saturday sunday january february march april may june "
    "july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec english "
    "hello hi dear regards thanks thank best sincerely kind present"
).split())
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+#./_&'-]*[A-Za-z0-9+#]|[A-Za-z]|\d+[A-Za-z][A-Za-z0-9]*")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).translate(_FOLDS).casefold().split())


def _clean_token(tok: str) -> str:
    tok = re.sub(r"['’]s$", "", tok)
    return tok.rstrip(".,;:/&'-")


def vocabulary(text: str) -> set[str]:
    return {_clean_token(t).casefold() for t in _TOKEN.findall(text) if _clean_token(t)}


def _tool_shaped(tok: str) -> bool:
    low = tok.casefold()
    if low in KNOWN_TECH:
        return True
    if len(tok) < 2:
        return False
    if re.search(r"[A-Za-z]", tok) and re.search(r"\d", tok):
        return True
    if "+" in tok or "#" in tok:
        return True
    if re.search(r"[A-Za-z]\.[A-Za-z]", tok):
        return True
    if re.search(r"[a-z][A-Z]", tok) or re.match(r"^[A-Z]{2,}[a-z]", tok):
        return True
    return tok.isupper() and 2 <= len(tok) <= 8 and low not in COMMON_ACRONYMS and tok.isalpha()


_COMPOUND = re.compile(r"(.+)-(?:based|powered|driven|enabled|assisted|related)")


def known_word(word: str, vocab: set[str]) -> bool:
    """In the vocabulary, or a plain compound of a word that is ("LLM-powered" where the facts say LLM)."""
    compound = _COMPOUND.fullmatch(word)
    return word in vocab or (compound is not None and compound.group(1) in vocab)


def tool_claims(text: str) -> set[str]:
    """Tool-shaped tokens (PyTorch, k8s, C++, Node.js, AWS, known tech names), case-folded."""
    found = set()
    for tok in _TOKEN.findall(unicodedata.normalize("NFC", text)):
        tok = _clean_token(tok)
        if tok and _tool_shaped(tok):
            found.add(tok.casefold())
    return found


_IRREGULAR_PAST = frozenset("built led ran wrote won grew drove cut set spent took made got gave kept held brought began sold taught "
                            "became chose found saw told thought understood met sent paid left lost".split())
_SENTENCE_OPENERS = frozenset("the this that these those a an my our we i it its he she they their also then after before during "
                              "with without for from to in on at by as and but so while since using across over under into".split())


def _verb_like(word: str) -> bool:
    low = word.casefold()
    return low.endswith(("ed", "ing")) or low in _IRREGULAR_PAST or low in SCOPE_TIERS or low in _SENTENCE_OPENERS


def _past_verb(word: str) -> bool:
    low = word.casefold()
    return low.endswith("ed") or low in _IRREGULAR_PAST or low in {"is", "was", "has", "had", "uses", "builds", "owns", "runs", "powers"}


def entity_claims(text: str) -> set[str]:
    """Capitalised word runs that are not at the start of a sentence and not tool-shaped (employers, products, places)."""
    found: set[str] = set()
    for number, sentence in enumerate(s for s in _SENTENCE.split(unicodedata.normalize("NFC", text)) if s.strip()):
        # A/B is one word. 2TB and 412K-parameter start with a number: it is consumed whole, so that no
        # letter of it is left over as a name (tool_claims and numeric_claims read it).
        words = [w for w in re.findall(r"\b[A-Za-z]/[A-Za-z]\b|[0-9][A-Za-z0-9]*|[A-Za-z][A-Za-z0-9&'.-]*", sentence) if not w[0].isdigit()]
        run: list[str] = []
        for index, word in enumerate(words + [""]):
            clean = _clean_token(word)
            # The opening word of the first sentence is the bullet's verb. Later sentences may open with a name
            # ("... Microsoft adopted the design"): those count unless the word looks like a verb or a common opener.
            initial_ok = index == 0 and number > 0 and not _verb_like(clean) and _past_verb(words[1] if len(words) > 1 else "")
            cap = bool(clean) and clean[0].isupper() and (index > 0 or initial_ok) and clean.casefold() not in COMMON_CAPITALISED
            cap = cap and not (clean.isupper() and len(clean) > 1 and "/" not in clean) and not _tool_shaped(clean)
            if cap:
                run.append(clean)
            else:
                if run:
                    found.add(" ".join(run).casefold())
                run = []
    return found


# --------------------------------------------------------------------------- scope verbs

SCOPE_TIERS = {
    **dict.fromkeys(("contribute", "contributed", "contributes", "help", "helped", "helps", "support", "supported",
                     "supports", "assist", "assisted", "participate", "participated"), 1),
    **dict.fromkeys(("build", "built", "builds", "implement", "implemented", "implements", "design", "designed",
                     "designs", "develop", "developed", "develops", "create", "created", "wrote", "write", "engineer", "engineered",
                     "engineers"), 2),
    **dict.fromkeys(("lead", "led", "leads", "own", "owned", "owns", "architect", "architected", "architects", "drive",
                     "drove", "drives", "manage", "managed", "manages", "spearhead", "spearheaded", "head", "headed"), 3),
}
_STOP = frozenset("a an the and or of to in on for with by at from as is was were be been this that these those its it "
                  "their our my your into over under per via using use used".split())
_DETERMINER = re.compile(r"(?:as|a|an|the|with|for|in|on)\b", re.IGNORECASE)
_CLAUSE_SPLIT = re.compile(r"\s*[,;:]\s*|\s+(?:and|then|plus|while|before|after)\s+", re.IGNORECASE)


def _stem(word: str) -> str:
    word = word.casefold()
    for suffix in ("ing", "ed", "es", "s", "d"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def content_stems(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[A-Za-z][A-Za-z0-9+#]*", text) if w.casefold() not in _STOP and len(w) > 2}


def clauses(text: str) -> list[str]:
    out = []
    for sentence in _SENTENCE.split(text):
        out.extend(c.strip() for c in _CLAUSE_SPLIT.split(sentence) if c.strip())
    return out


_LEAD_INS = frozenset({"i", "we", "also", "then", "successfully"})
_AUXILIARIES = frozenset({"have", "has", "had", "i've", "we've"})


def opening_tier(clause: str) -> tuple[str, int] | None:
    """The verb a clause opens with and its tier; "I have built" counts, "I have design experience" does not."""
    words = re.findall(r"[A-Za-z']+", clause.translate(_FOLDS))
    perfect = False
    while words and words[0].casefold() in _LEAD_INS | _AUXILIARIES:
        perfect = perfect or words[0].casefold() in _AUXILIARIES
        words = words[1:]
    if not words:
        return None
    verb = words[0].casefold()
    if perfect and not (verb.endswith("ed") or verb in _IRREGULAR_PAST):
        return None
    tier = SCOPE_TIERS.get(verb)
    if tier is None or (verb in {"lead", "led", "leads", "leading"} and len(words) > 1 and words[1].casefold() == "to"):
        return None
    return verb, tier


def _source_clauses(text: str) -> list[str]:
    """The clauses of a source, plus the object of a verb that stands alone: "Designed, as sole engineer, a routing engine" also
    gives "Designed a routing engine". The verb reaches no further than the next verb of its sentence."""
    out = clauses(text)
    for sentence in _SENTENCE.split(text):
        verb = ""
        for clause in clauses(sentence):
            if opening_tier(clause) and len(clause.split()) == 1:
                verb = clause
            elif verb and _verb_like(re.sub(r"\W.*", "", clause)) and not _DETERMINER.match(clause):
                verb = ""
            elif verb:
                out.append(f"{verb} {clause}")
    return out


def scope_inflations(new_text: str, source_texts: list[str]) -> list[str]:
    """Clauses whose opening verb claims a higher tier than every overlapping source clause."""
    source_clauses = [c for t in source_texts for c in _source_clauses(t)]
    flagged = []
    for clause in clauses(new_text):
        opening = opening_tier(clause)
        if opening is None or opening[1] < 2:
            continue
        stems = content_stems(clause) - {_stem(opening[0])}
        overlapping = [c for c in source_clauses if stems & (content_stems(c) - {_stem(opening_tier(c)[0] if opening_tier(c) else "")})]
        tiers = [o[1] for c in overlapping if (o := opening_tier(c))]
        if overlapping and (max(tiers) if tiers else 0) < opening[1] and not _supported_by_tier(clause, source_clauses, opening[1]):
            flagged.append(clause[:80])
    return flagged


def _supported_by_tier(clause: str, source_clauses: list[str], tier: int) -> bool:
    stems = content_stems(clause)
    return any((o := opening_tier(c)) and o[1] >= tier and len(stems & content_stems(c)) >= 2 for c in source_clauses)


def verb_drift(new_text: str, source_texts: list[str]) -> list[str]:
    """Opening verbs of the new clauses that no source clause uses (a changed predicate, flagged for review)."""
    source_stems = {s for t in source_texts for s in content_stems(t)}
    drift = []
    for clause in clauses(new_text):
        words = re.findall(r"[A-Za-z]+", clause)
        if words and len(words[0]) > 3 and (words[0].endswith("ed") or opening_tier(clause)) and _stem(words[0]) not in source_stems:
            drift.append(words[0].casefold())
    return drift


# --------------------------------------------------------------------------- reach / adoption phrases

ADOPTION_CHECKS = (
    (re.compile(r"\bused\s+daily\b", re.I), re.compile(r"\bdaily\b", re.I)),
    (re.compile(r"\bacross\s+the\s+(?:[\w-]+\s+){0,2}org(?:ani[sz]ations?)?\b", re.I),
     re.compile(r"\bacross\s+the\b[^.;!?]{0,40}\b(?:org|organi[sz]ations?|company|business)\b|\b(?:company|org(?:ani[sz]ation)?)[-\s]?wide\b", re.I)),
    (re.compile(r"\b(?:company|org(?:ani[sz]ation)?)[-\s]?wide\b", re.I),
     re.compile(r"\b(?:company|org(?:ani[sz]ation)?)[-\s]?wide\b|\bacross\s+the\s+(?:whole\s+|entire\s+)?(?:company|org(?:ani[sz]ation)?)\b", re.I)),
    (re.compile(r"\badopted\s+by\b", re.I), re.compile(r"\badopt(?:ed|s|ing|ion)?\b", re.I)),
    (re.compile(r"\bstandard\s+across\b", re.I), re.compile(r"\bstandards?\b|\bstandardi[sz](?:e|es|ed|ing|ation)\b", re.I)),
)


def unsupported_reach(new_text: str, source_text: str) -> list[str]:
    return [m.group(0) for target, source in ADOPTION_CHECKS for m in [target.search(new_text)] if m and not source.search(source_text)]


# --------------------------------------------------------------------------- delegated authorship

_DELEGATE = re.compile(r"\b(?:vendors?|agenc(?:y|ies)|contractors?|consultanc(?:y|ies)|consultants?|external teams?|outsourc(?:ed|ing)|implementation partners?)\b", re.I)
_DELEGATION = re.compile(r"\b(?:commissioned|coordinated|directed|engaged|hired|managed|oversaw|partnered with|supervised)\b", re.I)
_AUTHOR = re.compile(r"\b(authored|built|coded|developed|engineered|implemented|programmed|wrote)\b\s+(?:the\s+|an?\s+|my\s+|our\s+)?([^.;!?]{1,160})", re.I)


def delegated_authorship(new_text: str, source_texts: list[str]) -> list[str]:
    """Direct-authorship claims whose only support in the sources is a delegated/vendor statement."""
    statements = [s.strip() for t in source_texts for s in _SENTENCE.split(t) if s.strip()]
    flagged = []
    for m in _AUTHOR.finditer(new_text):
        stems = content_stems(m.group(2))
        related = [s for s in statements if stems & content_stems(s)]
        if related and all(_DELEGATE.search(s) and _DELEGATION.search(s) for s in related):
            flagged.append(m.group(0)[:80])
    return flagged


REQUIREMENT_CITATION = re.compile(
    r"\b(?:role|posting|position|job|listing|advert)\b[^.,;:!?\n]{0,30}\b(?:calls?\s+for|requires?|asks?\s+for|wants?|mentions?|lists?)\b", re.I)


def requirement_cited_text(text: str) -> str:
    return " ".join(c for c in clauses(text) if REQUIREMENT_CITATION.search(c))


def requirement_cited_numbers(text: str) -> set[str]:
    """Numbers that sit in a clause citing the posting's own requirement ('the role asks for 5 years')."""
    cited: set[str] = set()
    for clause in clauses(text):
        if REQUIREMENT_CITATION.search(clause):
            cited |= numeric_claims(clause)
    return cited


_FIRST_PERSON = re.compile(r"\b(?:i|me|my|mine|myself|we|us|our|ours)\b", re.I)
_LIST_SEPARATOR = re.compile(r"\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+", re.I)
MAX_LISTED_WORDS = 4


def requirement_mentions(text: str) -> list[tuple[int, int]]:
    """Spans of a text that only repeat what the posting asks for: "The role asks for Rust" and the plain terms listed after it
    ("and Kubernetes"). A part with a first-person word or a verb of its own is a statement about the candidate and ends the list."""
    found: list[tuple[int, int]] = []
    breaks = [0, *(m.end() for m in _SENTENCE.finditer(text)), len(text)]
    for start, end in zip(breaks, breaks[1:], strict=False):
        cuts = [(start, start), *(m.span() for m in _LIST_SEPARATOR.finditer(text, start, end)), (end, end)]
        citing = False
        for (_, left), (right, _) in zip(cuts, cuts[1:], strict=False):
            part = text[left:right]
            words = re.findall(r"[A-Za-z][A-Za-z']*", part)
            if _FIRST_PERSON.search(part):
                citing = False
            elif REQUIREMENT_CITATION.search(part):
                citing = True
            else:
                citing = citing and 0 < len(words) <= MAX_LISTED_WORDS and not any(_verb_like(w) for w in words)
            if citing:
                found.append((left, right))
    return found
