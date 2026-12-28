"""Contract tests for contracts/models.py and contracts/ports.py (plan section A3, A4, A5-A7, A9)."""
import inspect
import json
import typing
import uuid

import pydantic
import pytest

import store
from contracts import api_models, env, jsonschemas, llm_outputs, models, ports
from contracts.fixtures import FIXTURE_MODELS, fixture_path, load_fixture, load_fixture_json


def _contract_models():
    found = []
    for module in (models, ports, api_models, llm_outputs):
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if issubclass(obj, pydantic.BaseModel) and obj.__module__ == module.__name__:
                found.append(obj)
    return found


def test_contract_modules_define_models():
    names = {m.__name__ for m in _contract_models()}
    for expected in (
        "NormalizedPosting", "IngestResult", "TriageOutput", "Evaluation", "ScoreRecord", "TailoredCV",
        "SlotText", "AiSettings", "Caps", "Settings", "Profile", "FactCard", "Run", "RunStep", "Task",
        "ScanRequest", "ScannerJob", "FetchPostingResponse", "LivenessResponse", "IngestPosting",
        "IngestEvent", "IngestResponse", "RenderRequest", "RenderResult", "LLMRequest", "LLMResult",
    ):
        assert expected in names, f"missing contract model {expected}"


@pytest.mark.parametrize("model", _contract_models(), ids=lambda m: m.__name__)
def test_models_forbid_extra(model):
    assert model.model_config.get("extra") == "forbid", f"{model.__name__} must forbid extra fields"
    assert model.model_config.get("frozen") is True, f"{model.__name__} must be frozen"


@pytest.mark.parametrize("name", sorted(FIXTURE_MODELS))
def test_fixture_round_trips(name):
    model = FIXTURE_MODELS[name]
    instance = load_fixture(name)
    assert isinstance(instance, model)
    dumped = instance.model_dump(mode="json", by_alias=True)
    if model is models.SecretPut:  # write-only: a dump never round-trips the value
        assert dumped["value"] == "**********"
        return
    again = model.model_validate(dumped)
    assert again == instance
    assert model.model_validate_json(instance.model_dump_json(by_alias=True)) == instance


@pytest.mark.parametrize("name", sorted(FIXTURE_MODELS))
def test_fixture_rejects_unknown_field(name):
    raw = load_fixture_json(name)
    raw["unexpected_field"] = 1
    with pytest.raises(pydantic.ValidationError):
        FIXTURE_MODELS[name].model_validate(raw)


def test_every_fixture_file_is_registered():
    on_disk = {p.name for p in fixture_path("").iterdir() if p.suffix in {".json", ".ndjson"}}
    assert on_disk == set(FIXTURE_MODELS) | {"scanner_stream.ndjson"}


def test_scanner_stream_fixture_parses_line_by_line():
    lines = fixture_path("scanner_stream.ndjson").read_text(encoding="utf-8").splitlines()
    parsed = [models.parse_scanner_line(line) for line in lines]
    kinds = [type(p).__name__ for p in parsed]
    assert kinds[-1] == "SummaryLine"
    assert {"ScannerJobLine", "SourceResultLine", "ScannerNetLine"} <= set(kinds)
    for line in lines:
        assert len(line.encode("utf-8")) <= models.MAX_NDJSON_LINE_BYTES


def test_scanner_line_over_cap_is_rejected():
    line = json.dumps({"type": "summary", "sources_ok": 0, "sources_failed": [], "elapsed_s": 0, "pad": "x" * 1_100_000})
    with pytest.raises(ValueError, match="line too long"):
        models.parse_scanner_line(line)


def test_scanner_job_caps_raw_html_and_text():
    job = load_fixture("normalized_posting.json")
    assert job.description_html_raw is None or len(job.description_html_raw) <= 120_000
    raw = json.loads(fixture_path("scanner_stream.ndjson").read_text(encoding="utf-8").splitlines()[0])["job"]
    raw["descriptionHtmlRaw"] = "a" * 120_001
    with pytest.raises(pydantic.ValidationError):
        models.ScannerJob.model_validate(raw)
    raw["descriptionHtmlRaw"] = None
    raw["descriptionText"] = "a" * 12_001
    with pytest.raises(pydantic.ValidationError):
        models.ScannerJob.model_validate(raw)


@pytest.mark.parametrize("url", ["http://example.com/job", "javascript:alert(1)", "ftp://example.com/x", "https://", "https://user@example.com/x"])
def test_posting_urls_must_be_https(url):
    raw = load_fixture_json("normalized_posting.json")
    raw["url"] = url
    with pytest.raises(pydantic.ValidationError):
        models.NormalizedPosting.model_validate(raw)


@pytest.mark.parametrize("text", ["<p>hello</p>", "Apply <a href='x'>here</a>", "<!-- c -->", "<script>x</script>"])
def test_ingest_rejects_html_in_description(text):
    raw = load_fixture_json("ingest_posting.json")
    raw["description_text"] = text
    with pytest.raises(pydantic.ValidationError):
        models.IngestPosting.model_validate(raw)


def test_ingest_accepts_angle_brackets_that_are_not_tags():
    raw = load_fixture_json("ingest_posting.json")
    raw["description_text"] = "Teams of <5 people; latency < 200 ms; 3 > 2."
    assert models.IngestPosting.model_validate(raw).description_text.startswith("Teams")


def test_ingest_posting_uses_schema_key_on_the_wire():
    instance = load_fixture("ingest_posting.json")
    assert instance.model_dump(mode="json", by_alias=True)["schema"] == 1
    assert "schema" in models.IngestPosting.model_json_schema()["properties"]


@pytest.mark.parametrize("name", ["../etc", "a/b", ".", "..", "UPPER.tex", "", "x" * 65, "sp ace.tex"])
def test_spool_file_names_are_restricted(name):
    raw = load_fixture_json("render_request.json")
    raw["inputs"] = [name]
    raw["main"] = name
    with pytest.raises(pydantic.ValidationError):
        models.RenderRequest.model_validate(raw)


def test_render_request_main_must_be_an_input():
    raw = load_fixture_json("render_request.json")
    raw["main"] = "other.tex"
    with pytest.raises(pydantic.ValidationError, match="main"):
        models.RenderRequest.model_validate(raw)


def test_render_result_ok_and_error_code_are_exclusive():
    raw = load_fixture_json("render_result.json")
    raw["error_code"] = "timeout"
    with pytest.raises(pydantic.ValidationError):
        models.RenderResult.model_validate(raw)
    raw["ok"] = False
    raw["outputs"] = []
    assert models.RenderResult.model_validate(raw).error_code == "timeout"
    raw["error_code"] = None
    with pytest.raises(pydantic.ValidationError):
        models.RenderResult.model_validate(raw)


def test_render_log_tail_is_capped():
    raw = load_fixture_json("render_result.json")
    raw["log_tail"] = "x" * 4001
    with pytest.raises(pydantic.ValidationError):
        models.RenderResult.model_validate(raw)


def test_status_constants_match_legacy_store_verbatim():
    assert models.APPLY_THRESHOLD == store.APPLY_THRESHOLD
    assert models.FUZZY_TITLE_MIN == store.FUZZY_TITLE_MIN
    assert models.MAX_CONTACTS == store.MAX_CONTACTS
    assert models.USER_OWNED == set(store.USER_OWNED_STATUSES)
    assert models.RESCORABLE == set(store.RESCORABLE_STATUSES)
    assert set(models.JOB_STATUSES) == set(store.VALID_STATUSES)


def test_ai_settings_defaults():
    settings = models.AiSettings()
    assert settings.provider == "anthropic"
    assert settings.models == {
        models.Tier.TRIAGE: "claude-haiku-5-5",
        models.Tier.SCORE: "claude-sonnet-5-5",
        models.Tier.TAILOR: "claude-sonnet-5-5",
    }
    assert settings.quality_opus is False
    assert settings.status == "untested"
    assert settings.caps == models.Caps(
        usd_per_run=1.0, usd_per_day=3.0, usd_per_month=25.0, tokens_per_run=150_000, tokens_per_day=400_000
    )
    assert models.SpendCaps is models.Caps


def test_task_kinds_are_complete():
    assert {k.value for k in models.TaskKind} == {
        "run_now", "test_ai_key", "test_apollo", "gmail_exchange", "gmail_revoke", "parse_cv",
        "propose_template", "dry_run", "fetch_url", "export", "delete_everything", "detect_source",
    }


def test_triage_output_bounds():
    raw = load_fixture_json("triage_output.json")
    raw["cv_match"] = 6
    with pytest.raises(pydantic.ValidationError):
        models.TriageOutput.model_validate(raw)
    raw["cv_match"] = None
    raw["soft_flags"] = ["stale_posting"] * 7
    with pytest.raises(pydantic.ValidationError):
        models.TriageOutput.model_validate(raw)


def test_evaluation_caps_requirements_and_strengths():
    raw = load_fixture_json("evaluation.json")
    raw["requirements"] = raw["requirements"] * 13
    with pytest.raises(pydantic.ValidationError):
        models.Evaluation.model_validate(raw)
    raw = load_fixture_json("evaluation.json")
    strength = raw["strengths"][0]
    raw["strengths"] = [strength] * 4
    with pytest.raises(pydantic.ValidationError):
        models.Evaluation.model_validate(raw)
    raw["strengths"], raw["gaps"] = [], []  # none is an honest answer
    assert models.Evaluation.model_validate(raw).gaps == []


def test_evaluation_dimensions_are_exactly_the_five_rubric_dimensions():
    raw = load_fixture_json("evaluation.json")
    assert sorted(d["id"] for d in raw["dimensions"]) == sorted(typing.get_args(models.DimensionId))
    assert models.Evaluation.model_validate(raw)
    short = {**raw, "dimensions": raw["dimensions"][:4]}
    with pytest.raises(pydantic.ValidationError):
        models.Evaluation.model_validate(short)
    extra = {**raw, "dimensions": [*raw["dimensions"], raw["dimensions"][0]]}
    with pytest.raises(pydantic.ValidationError):
        models.Evaluation.model_validate(extra)


def test_evaluation_rejects_a_duplicated_dimension_id_even_with_five_entries():
    raw = load_fixture_json("evaluation.json")
    dimensions = [dict(d) for d in raw["dimensions"]]
    dimensions[4]["id"] = dimensions[0]["id"]  # five entries, one id twice, one id missing
    with pytest.raises(pydantic.ValidationError, match="unique"):
        models.Evaluation.model_validate({**raw, "dimensions": dimensions})


def test_tailored_cv_has_no_identity_fields():
    fields = set(models.TailoredCV.model_fields) | set(models.EntryEdit.model_fields)
    for forbidden in ("header", "name", "email", "phone", "dates", "employer", "title", "education"):
        assert forbidden not in fields


def test_slot_text_needs_a_fact():
    with pytest.raises(pydantic.ValidationError):
        models.SlotText(slot_id="s1", text="Did a thing", fact_ids=[])


def test_secret_names_registry():
    user_names = {
        "ai:anthropic", "ai:gemini", "ai:openai_compatible", "apollo", "gmail:client_id", "gmail:client_secret", "gmail:refresh_token",
        "claude_bridge_token",
    }
    assert set(models.USER_SECRET_NAMES) == user_names
    assert set(models.SECRET_NAMES) == user_names | {"gmail:oauth_pending", "gmail:followup_refresh_token"}
    assert set(typing.get_args(models.SecretName)) == user_names  # what the API accepts and lists
    stored = {name for literal in typing.get_args(models.StoredSecretName) for name in typing.get_args(literal)}
    assert stored == set(models.SECRET_NAMES)
    assert len(set(models.SECRET_NAMES)) == len(models.SECRET_NAMES)


def test_oauth_pending_is_an_internal_secret_the_api_never_names():
    assert "gmail:oauth_pending" in models.INTERNAL_SECRET_NAMES
    assert "gmail:oauth_pending" not in models.USER_SECRET_NAMES
    assert env.secrets_aad("gmail:oauth_pending", 1) == b"secrets|gmail:oauth_pending|v1"


def test_secret_put_never_echoes_value():
    body = models.SecretPut(value="not-a-real-secret-value")
    assert "not-a-real-secret-value" not in repr(body)
    assert "not-a-real-secret-value" not in str(body.model_dump())


def test_llm_request_caps_untrusted_text():
    raw = load_fixture_json("llm_request.json")
    raw["untrusted_text"] = "x" * 12_001
    with pytest.raises(pydantic.ValidationError):
        ports.LLMRequest.model_validate(raw)


@pytest.mark.parametrize(
    "dotted",
    ["os.system", "contracts.models.Settings", "contracts.models.SecretPut", "contracts.models.Job",
     "contracts.ports.LLMRequest", "contracts.api_models.ContactCreate", "contracts.models.TriageOutputX"],
)
def test_llm_request_output_model_must_be_an_llm_output_model(dotted):
    raw = load_fixture_json("llm_request.json")
    raw["output_model"] = dotted
    with pytest.raises(pydantic.ValidationError):
        ports.LLMRequest.model_validate(raw)
    with pytest.raises(ValueError):
        ports.resolve_output_model(dotted)


def test_every_wp4_prompt_has_an_llm_output_model():
    assert set(ports.PROMPT_OUTPUT_MODELS) == {
        "triage", "evaluate", "tailor", "parse_cv", "propose_template", "answers", "outreach", "follow_up", "cover",
    }
    assert set(ports.PROMPT_OUTPUT_MODELS.values()) == set(ports.LLM_OUTPUT_MODELS)
    assert ports.resolve_output_model("contracts.models.TriageOutput") is models.TriageOutput
    assert ports.resolve_output_model("contracts.llm_outputs.OutreachDraft") is llm_outputs.OutreachDraft


def test_known_prompt_cannot_request_another_output_model():
    raw = load_fixture_json("llm_request.json")
    raw["output_model"] = "contracts.models.Evaluation"
    with pytest.raises(pydantic.ValidationError, match="must request"):
        ports.LLMRequest.model_validate(raw)


def test_llm_request_caps_each_prefix_block():
    raw = load_fixture_json("llm_request.json")
    raw["prefix_blocks"] = ["x" * (ports.PREFIX_BLOCK_MAX_CHARS + 1)]
    with pytest.raises(pydantic.ValidationError):
        ports.LLMRequest.model_validate(raw)


def test_outreach_draft_enforces_the_120_word_cap():
    raw = load_fixture_json("outreach_draft.json")
    raw["body"] = " ".join(["word"] * llm_outputs.OUTREACH_MAX_WORDS)
    assert llm_outputs.OutreachDraft.model_validate(raw)
    raw["body"] = " ".join(["word"] * (llm_outputs.OUTREACH_MAX_WORDS + 1))
    with pytest.raises(pydantic.ValidationError, match="120 words"):
        llm_outputs.OutreachDraft.model_validate(raw)


def test_cover_draft_caps_words_and_paragraphs():
    raw = load_fixture_json("cover_draft.json")
    raw["paragraphs"] = [" ".join(["word"] * 200)] * 2
    with pytest.raises(pydantic.ValidationError, match="words"):
        llm_outputs.CoverDraft.model_validate(raw)
    raw["paragraphs"] = ["short."] * 6
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.CoverDraft.model_validate(raw)


def test_parsed_cv_facts_need_a_source_quote_and_bounded_data():
    raw = load_fixture_json("parsed_cv.json")
    raw["facts"][0]["source_quote"] = ""
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.ParsedCv.model_validate(raw)
    raw = load_fixture_json("parsed_cv.json")
    raw["facts"][0]["data"] = [{"key": f"k{i}", "value": i} for i in range(21)]
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.ParsedCv.model_validate(raw)
    raw = load_fixture_json("parsed_cv.json")
    raw["facts"][0]["data"] = [{"key": "nested", "value": {"x": 1}}]
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.ParsedCv.model_validate(raw)


def test_parsed_fact_data_is_a_list_of_key_value_pairs_not_an_object():
    raw = load_fixture_json("parsed_cv.json")
    assert isinstance(raw["facts"][0]["data"], list)
    raw["facts"][0]["data"] = {"name": "PyTorch"}  # the old shape: an object has no declared properties
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.ParsedCv.model_validate(raw)


@pytest.mark.parametrize("key", ["Name", "1st", "has space", "", "x" * 41, "a-b"])
def test_parsed_fact_rejects_malformed_keys(key):
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.FactDatum.model_validate({"key": key, "value": 1})


def test_parsed_fact_rejects_duplicate_keys():
    raw = load_fixture_json("parsed_cv.json")
    raw["facts"][0]["data"] = [{"key": "name", "value": "A"}, {"key": "name", "value": "B"}]
    with pytest.raises(pydantic.ValidationError, match="duplicate"):
        llm_outputs.ParsedCv.model_validate(raw)


def test_fact_data_converts_between_pairs_and_dict_both_ways():
    fact = llm_outputs.ParsedCv.model_validate(load_fixture_json("parsed_cv.json")).facts[1]
    as_dict = llm_outputs.fact_data_to_dict(fact.data)
    assert as_dict == {"employer": "Example Analytics Co", "title": "Data Scientist", "start": "2021-03", "end": None}
    pairs = llm_outputs.fact_data_from_dict(as_dict)
    assert llm_outputs.fact_data_to_dict(pairs) == as_dict
    assert [p.key for p in pairs] == list(as_dict)
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.fact_data_from_dict({"Bad Key": 1})


def test_proposed_template_rubric_weights_is_a_list_of_dimension_weights():
    raw = load_fixture_json("proposed_template.json")
    assert isinstance(raw["rubric_weights"], list)
    template = llm_outputs.ProposedTemplate.model_validate(raw)
    weights = llm_outputs.rubric_weights_to_dict(template.rubric_weights)
    assert weights == {
        "skills_match": 0.35, "experience_level": 0.25, "culture_behavioral": 0.1, "career_direction": 0.15,
        "compensation": 0.15,
    }
    assert llm_outputs.rubric_weights_to_dict(None) is None
    assert llm_outputs.rubric_weights_from_dict(None) is None
    assert llm_outputs.rubric_weights_to_dict(llm_outputs.rubric_weights_from_dict(weights)) == weights
    raw["rubric_weights"] = {"skills_match": 1.0}
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.ProposedTemplate.model_validate(raw)
    raw["rubric_weights"] = None
    assert llm_outputs.ProposedTemplate.model_validate(raw).rubric_weights is None


@pytest.mark.parametrize("pairs", [
    [{"key": "skills_match", "value": 0.5}, {"key": "skills_match", "value": 0.5}],  # duplicate
    [{"key": "unknown_dimension", "value": 0.5}],
    [{"key": "skills_match", "value": -0.1}],
    [{"key": "skills_match", "value": float("inf")}],
])
def test_proposed_template_rejects_bad_rubric_weights(pairs):
    raw = load_fixture_json("proposed_template.json")
    raw["rubric_weights"] = pairs
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.ProposedTemplate.model_validate(raw)


def test_proposed_template_and_answers_are_capped():
    raw = load_fixture_json("proposed_template.json")
    raw["include_keywords"] = ["kw"] * 101
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.ProposedTemplate.model_validate(raw)
    raw = load_fixture_json("answers_draft.json")
    raw["answers"] = raw["answers"] * 21
    with pytest.raises(pydantic.ValidationError):
        llm_outputs.AnswersDraft.model_validate(raw)


def test_llm_error_carries_a_known_code():
    error = ports.LLMError("rate_limited", "slow down")
    assert error.code == "rate_limited"
    with pytest.raises(ValueError):
        ports.LLMError("teapot")


def test_ports_are_protocols():
    for name in (
        "LLMProvider", "LLMRouter", "SecretStore", "ScannerClient", "IngestService", "Scorer", "CvBuilder",
        "Drafts", "RenderClient", "ApolloClient", "AlertsSource", "Clock", "JobsRepo", "ContactsRepo",
        "SettingsRepo", "ProfileRepo", "DocumentsRepo", "PromptRenderPort",
    ):
        proto = getattr(ports, name)
        assert getattr(proto, "_is_protocol", False), f"{name} is not a Protocol"


def test_ingest_ids_are_uuids():
    raw = load_fixture_json("ingest_posting.json")
    assert uuid.UUID(raw["id"])
    raw["id"] = "not-a-uuid"
    with pytest.raises(pydantic.ValidationError):
        models.IngestPosting.model_validate(raw)


def test_inbox_payload_is_the_normalized_posting():
    assert models.InboxPayload is models.NormalizedPosting


def test_from_ingest_maps_every_field_of_the_ingest_body():
    ingest = load_fixture("ingest_posting.json")
    assert models.NormalizedPosting.from_ingest(ingest) == load_fixture("inbox_payload.json")


@pytest.mark.parametrize(
    "method, origin",
    [("extension_click", "extension"), ("helper_search", "helper"), ("guest_cli", "guest_cli"), ("email", "import"),
     ("paste", "paste")],
)
def test_from_ingest_maps_capture_method_to_origin(method, origin):
    raw = load_fixture_json("ingest_posting.json")
    raw["capture"]["method"] = method
    assert models.NormalizedPosting.from_ingest(models.IngestPosting.model_validate(raw)).origin == origin


def test_from_ingest_keeps_salary_text_unparsed_and_drops_missing_job_id():
    raw = load_fixture_json("ingest_posting.json")
    raw.update(source="linkedin", salary_text="AED 20k-25k / month", source_job_id=None, posted_at=None)
    posting = models.NormalizedPosting.from_ingest(models.IngestPosting.model_validate(raw))
    assert posting.salary == models.Salary(text="AED 20k-25k / month")
    assert posting.listing_identity is None and posting.posted_at is None
    assert posting.source_label == "LinkedIn"


def test_every_ingest_method_and_source_has_a_mapping():
    capture_methods = models.IngestCapture.model_fields["method"].annotation.__args__
    sources = models.IngestPosting.model_fields["source"].annotation.__args__
    assert set(models.INGEST_METHOD_ORIGIN) == set(capture_methods)
    assert set(models.INGEST_SOURCE_LABELS) == set(sources)


def test_inbox_payload_round_trips_through_the_inbox_table(sqlite_db):
    posting = load_fixture("normalized_posting.json")
    sqlite_db.execute(
        "INSERT INTO inbox(client_id, origin, payload, received_at) VALUES ('c1', ?, ?, '2026-12-09T00:00:00Z')",
        (posting.origin, models.inbox_payload_json(posting)),
    )
    (stored,) = sqlite_db.execute("SELECT payload FROM inbox WHERE client_id = 'c1'").fetchone()
    assert json.loads(stored) == posting.model_dump(mode="json")
    assert models.parse_inbox_payload(stored) == posting


def test_scanner_net_line_carries_host_only():
    line = models.parse_scanner_line('{"type": "net", "host": "jobs.example.com", "status": "200", "bytes": 10}')
    assert isinstance(line, models.ScannerNetLine) and line.purpose == "job_source"
    for host in ("jobs.example.com/path", "https://jobs.example.com", "JOBS.example.com", "a..b"):
        with pytest.raises(pydantic.ValidationError):
            models.parse_scanner_line(json.dumps({"type": "net", "host": host, "status": "200", "bytes": 1}))
    with pytest.raises(pydantic.ValidationError):
        models.parse_scanner_line('{"type": "net", "host": "x.example.com", "purpose": "ai", "status": "200", "bytes": 1}')


def test_fetch_and_liveness_responses_report_contacted_hosts():
    assert load_fixture("fetch_posting_response.json").fetch_meta.hosts
    assert load_fixture("liveness_response.json").hosts


def test_scanner_stream_has_yc_hn_and_workatastartup_samples_with_remote_scope():
    lines = fixture_path("scanner_stream.ndjson").read_text(encoding="utf-8").splitlines()
    jobs = [p.job for p in map(models.parse_scanner_line, lines) if isinstance(p, models.ScannerJobLine)]
    providers = {j.listingIdentity.ats_provider for j in jobs if j.listingIdentity}
    assert {"hn-whoishiring", "yc-jobs", "workatastartup"} <= providers
    scopes = {tuple(j.remoteScope) for j in jobs if j.remoteScope}
    assert {("worldwide",), ("US", "CA"), ("EMEA",)} <= scopes


@pytest.mark.parametrize("scope", [["worldwide", "US"], ["us"], ["Mars"], ["US", "US"], [], ["EU"] * 11])
def test_remote_scope_is_a_closed_capped_vocabulary(scope):
    raw = load_fixture_json("normalized_posting.json")
    raw["remote_scope"] = scope
    with pytest.raises(pydantic.ValidationError):
        models.NormalizedPosting.model_validate(raw)


def test_remote_scope_accepts_regions_and_countries():
    raw = load_fixture_json("normalized_posting.json")
    for scope in (["worldwide"], ["EMEA"], ["US", "CA"], ["MENA", "AE"], None):
        raw["remote_scope"] = scope
        assert models.NormalizedPosting.model_validate(raw).remote_scope == scope


def test_source_config_location_policy_is_typed():
    assert models.SourceConfig().location_policy == "standard"
    assert models.SourceConfig(location_policy="remote_ok_if_region_allows").location_policy
    with pytest.raises(pydantic.ValidationError):
        models.SourceConfig(location_policy="anywhere")


@pytest.mark.parametrize("name", ["-shell-escape", "-output-directory=x", ".hidden", "_x.tex", "request.json", "result.json"])
def test_spool_names_cannot_be_options_hidden_or_reserved(name):
    raw = load_fixture_json("render_request.json")
    raw["inputs"] = [name]
    raw["main"] = name
    raw["op"] = "extract"
    with pytest.raises(pydantic.ValidationError):
        models.RenderRequest.model_validate(raw)


def test_shell_escape_request_from_the_review_is_rejected():
    raw = load_fixture_json("render_request.json")
    with pytest.raises(pydantic.ValidationError):
        models.RenderRequest.model_validate({**raw, "main": "-shell-escape", "inputs": ["-shell-escape"]})


def test_reserved_names_rejected_among_other_inputs_and_outputs():
    raw = load_fixture_json("render_request.json")
    with pytest.raises(pydantic.ValidationError, match="reserved"):
        models.RenderRequest.model_validate({**raw, "inputs": [raw["main"], "request.json"]})
    result = load_fixture_json("render_result.json")
    with pytest.raises(pydantic.ValidationError, match="reserved"):
        models.RenderResult.model_validate({**result, "outputs": ["result.json"]})


def test_compile_main_must_be_tex_but_extract_may_be_any_input():
    raw = load_fixture_json("render_request.json")
    with pytest.raises(pydantic.ValidationError, match=r"\.tex"):
        models.RenderRequest.model_validate({**raw, "op": "compile", "main": "cv.pdf", "inputs": ["cv.pdf"]})
    assert models.RenderRequest.model_validate({**raw, "op": "extract", "main": "cv.pdf", "inputs": ["cv.pdf"]})


def test_ok_render_result_needs_an_output():
    raw = load_fixture_json("render_result.json")
    with pytest.raises(pydantic.ValidationError, match="output"):
        models.RenderResult.model_validate({**raw, "outputs": []})


def test_render_spool_json_schema_states_the_name_rules_for_the_stdlib_watcher():
    request = jsonschemas.build("render-spool.schema.json")["$defs"]["RenderRequest"]
    assert request["then"]["properties"]["main"]["pattern"] == r"\.tex$"
    names = json.dumps(request["properties"]["inputs"])
    assert "request.json" in names and "result.json" in names and "^[a-z0-9][a-z0-9_.-]{0,63}$" in names


def _maximal_job(char):
    url = "https://jobs.example.com/" + "a" * (2048 - len("https://jobs.example.com/"))
    return {
        "title": char * 300, "url": url, "applyUrl": url, "company": char * 200, "location": char * 200,
        "locations": [char * 200] * 20, "country": "AE", "workplaceType": "remote",
        "remoteScope": ["EMEA", "MENA", "GCC", "EU", "APAC", "LATAM", "AMERICAS", "AE", "SA", "QA"],
        "postedAt": "2026-12-07T08:00:00Z", "closesAt": "2026-12-31T08:00:00Z", "requisitionId": char * 100,
        "language": char * 8,
        "listingIdentity": {"ats_provider": char * 40, "board_slug": char * 200, "posting_id": char * 200},
        "salary": {"min": 1e15, "max": 1e15, "currency": "AED", "period": "month", "text": char * 200},
        "descriptionText": char * 12_000, "descriptionHtmlRaw": char * 120_000,
        "trust": {"score": 0.5, "flags": [char * 40] * 20},
    }


@pytest.mark.parametrize("char", ["\u00e9", "\u0639", "\U0001f600", "\x01", '"', "\\"], ids=["latin", "arabic", "emoji", "ctrl", "quote", "backslash"])
def test_maximal_schema_valid_job_line_fits_the_line_cap(char):
    line = {"type": "job", "source_id": 2**31, "job": _maximal_job(char)}
    models.ScannerJobLine.model_validate(line)
    encoded = json.dumps(line, ensure_ascii=False).encode("utf-8")
    assert len(encoded) <= models.MAX_NDJSON_LINE_BYTES, len(encoded)
    assert isinstance(models.parse_scanner_line(encoded), models.ScannerJobLine)


def test_review_example_arabic_and_accented_posting_parses():
    raw = json.loads(fixture_path("scanner_stream.ndjson").read_text(encoding="utf-8").splitlines()[0])
    raw["job"]["descriptionHtmlRaw"] = "\u00e9" * 120_000
    raw["job"]["descriptionText"] = "\u0639" * 12_000
    assert isinstance(models.parse_scanner_line(json.dumps(raw, ensure_ascii=False)), models.ScannerJobLine)


def test_trust_flags_and_failed_sources_are_bounded():
    with pytest.raises(pydantic.ValidationError):
        models.Trust(score=0.5, flags=["x" * 41])
    with pytest.raises(pydantic.ValidationError):
        models.SummaryLine(type="summary", sources_ok=0, elapsed_s=0,
                           sources_failed=[{"source_id": 1, "status": "network"}] * 1001)


def test_maximal_ingest_body_fits_the_ingest_body_cap():
    raw = load_fixture_json("ingest_posting.json")
    char = "\U0001f600"
    raw.update(title=char * 300, company=char * 200, location=char * 200, salary_text=char * 200,
               description_text=char * 60_000, source_job_id=char * 200)
    raw["capture"]["page_title"] = char * 300
    models.IngestPosting.model_validate(raw)
    assert len(json.dumps(raw, ensure_ascii=False).encode("utf-8")) <= models.MAX_INGEST_BODY_BYTES


def test_job_score_mirrors_the_job_scores_table_without_internal_columns():
    from contracts import tables
    fields = set(models.JobScore.model_fields)
    columns = {c.name for c in tables.job_scores.columns}
    assert fields <= columns, fields - columns
    assert columns - fields == {"input_hash", "run_step_id", "evaluation"}  # server-side only


def test_job_score_accepts_a_triage_row_with_only_its_own_columns_and_rejects_bad_values():
    minimal = {"id": 1, "job_id": "J-0001", "scorer": "triage", "triage_5": 3.5, "created_at": "2026-12-09T09:00:00Z"}
    row = models.JobScore.model_validate(minimal)
    assert row.fit_100 is None and row.gates is None
    for bad in ({"scorer": "magic"}, {"fit_100": 101}, {"score_5": 5.5}, {"job_id": "7"}, {"unknown": 1}):
        with pytest.raises(pydantic.ValidationError):
            models.JobScore.model_validate({**minimal, **bad})


def test_scores_endpoint_returns_job_score_rows():
    from contracts import api_stub
    schema = api_stub.build_openapi()["paths"]["/api/jobs/{id}/scores"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema["items"]["$ref"].endswith("/JobScore")


def test_prompt_render_port_documents_that_the_untrusted_delimiter_must_be_escaped():
    doc = ports.PromptRenderPort.__doc__ or ""
    assert "MUST escape" in doc and "untrusted" in doc and "per-request id" in doc
    assert callable(ports.PromptRenderPort.build_request)


def test_claude_cli_is_a_known_ai_provider_with_its_own_token_secret():
    """WP12 (Claude CLI bridge): provider id `claude_cli`; its bridge token is a write-only user-facing secret."""
    assert "claude_cli" in typing.get_args(models.AiSettingsUpdate.model_fields["provider"].annotation)
    assert models.AiSettings.model_validate({"provider": "claude_cli"}).provider == "claude_cli"
    assert "claude_bridge_token" in typing.get_args(models.SecretName)
    assert env.secrets_aad("claude_bridge_token", 1) == b"secrets|claude_bridge_token|v1"
    with pytest.raises(pydantic.ValidationError):
        models.AiSettings.model_validate({"provider": "claude_code"})


_URL = pydantic.TypeAdapter(models.HttpsUrl)


@pytest.mark.parametrize("url", [
    "https://example.com/jobs/1", "https://jobs.example.com:8443/a?b=c#d", "https://example.com", "https://a.b.c.example.org/x",
    "https://" + "a" * 63 + ".example.com/j", "https://example.com:65535/j", "https://example.com:1/j", "https://xn--bcher-kva.example/j",
])
def test_https_url_accepts_ordinary_urls(url):
    assert _URL.validate_python(url) == url


@pytest.mark.parametrize("url", [
    "https://x..example/j",                      # empty label: no key can be derived from it
    "https://example.com:99999/j", "https://example.com:65536/j", "https://example.com:0/j",
    "https://" + "a" * 64 + ".example.com/j",    # label longer than 63
    "https://" + ".".join(["a" * 63] * 4) + "/j",  # host longer than 253
    "https://-bad.example/j", "https://bad-.example/j", "https://.example/j", "https://example.com./j",
    "http://example.com/j", "https://exa mple.com/j", "https://user@example.com/j",
])
def test_https_url_rejects_urls_no_url_key_can_be_derived_from(url):
    with pytest.raises(pydantic.ValidationError):
        _URL.validate_python(url)
