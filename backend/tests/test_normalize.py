from normalize import city_key, company_key, role_key, title_similarity, url_key


def test_company_key_drops_legal_suffixes():
    assert company_key("Careem Networks FZ-LLC") == company_key("careem networks")
    assert company_key("Acme, Inc.") == "acme"
    assert company_key("Société Générale") == "societe generale"


def test_company_key_keeps_technologies_when_not_trailing():
    assert company_key("Technologies Group") == "technologies group"
    assert company_key("XY Technologies") == "xy"


def test_role_key_expands_abbreviations_and_strips_noise():
    assert role_key("Sr. AI Engineer (m/f/d)") == role_key("Senior AI Engineer")
    assert role_key("ML Engineer - Remote") == role_key("Machine Learning Engineer")
    assert role_key("AI Engineer | Dubai") == role_key("AI Engineer")


def test_url_key_linkedin_ids():
    a = url_key("https://www.linkedin.com/jobs/view/ai-engineer-at-x-4001?trk=abc")
    b = url_key("https://linkedin.com/jobs/view/4001/")
    c = url_key("https://www.linkedin.com/jobs/search/?currentJobId=4001&keywords=ai")
    assert a == b == c == "linkedin:4001"


def test_url_key_indeed_ids():
    assert url_key("https://ae.indeed.com/viewjob?jk=ab12&from=x") == "indeed:ab12"
    assert url_key("https://ae.indeed.com/jobs?q=ai&vjk=ab12") == "indeed:ab12"


def test_url_key_ats_ids():
    assert url_key("https://boards.greenhouse.io/acme/jobs/123?gh_src=x") == "greenhouse:acme:123"
    assert url_key("https://job-boards.greenhouse.io/acme/jobs/123") == "greenhouse:acme:123"
    assert url_key("https://jobs.lever.co/acme/abc-def?lever-source=li") == "lever:acme:abc-def"
    assert url_key("https://jobs.ashbyhq.com/acme/5f2e-11/application") == "ashby:acme:5f2e-11"


def test_url_key_known_hosts_match_on_label_boundaries():
    assert url_key("https://de.linkedin.com/jobs/view/4001") == "linkedin:4001"
    assert url_key("https://LinkedIn.com./jobs/view/4001") == "linkedin:4001"
    assert url_key("https://www.indeed.co.uk/viewjob?jk=ab12") == "indeed:ab12"
    assert url_key("https://indeed.com/viewjob?jk=ab12") == "indeed:ab12"
    assert url_key("https://au.indeed.com.au/viewjob?jk=ab12") == "indeed:ab12"
    assert url_key("https://de.indeed.de/jobs?q=ai&vjk=ab12") == "indeed:ab12"
    assert url_key("https://greenhouse.io/acme/jobs/123") == "greenhouse:acme:123"


def test_url_key_lookalike_hosts_are_not_trusted():
    assert url_key("https://evil-linkedin.com/jobs/view/4001") == "evil-linkedin.com/jobs/view/4001"
    assert url_key("https://evil-linkedin.com.example.org/jobs/view/4001") == \
        "evil-linkedin.com.example.org/jobs/view/4001"
    assert url_key("https://linkedin.com.example.org/jobs/view/4001") == "linkedin.com.example.org/jobs/view/4001"
    assert url_key("https://example.org/?u=linkedin.com/jobs/view/1") == "example.org?u=linkedin.com%2Fjobs%2Fview%2F1"
    assert url_key("https://notgreenhouse.io/acme/jobs/123") == "notgreenhouse.io/acme/jobs/123"
    assert url_key("https://greenhouse.io.example.org/acme/jobs/123") == "greenhouse.io.example.org/acme/jobs/123"
    assert url_key("https://indeed.example.org/viewjob?jk=ab12") == "indeed.example.org/viewjob?jk=ab12"
    assert url_key("https://notindeed.com/viewjob?jk=ab12") == "notindeed.com/viewjob?jk=ab12"
    assert url_key("https://jobs.lever.co.example.org/acme/abc") == "jobs.lever.co.example.org/acme/abc"


def test_url_key_generic_strips_tracking():
    a = url_key("https://Careers.Example.com/job/42/?utm_source=li&ref=x#apply")
    assert a == "careers.example.com/job/42"
    assert url_key("") == ""


def test_title_similarity():
    assert title_similarity("Senior AI Engineer", "AI Engineer, Senior") >= 0.9
    assert title_similarity("AI Engineer", "Sales Manager") < 0.5


def test_city_key():
    assert city_key("Dubai, United Arab Emirates") == "dubai"
    assert city_key("Abu Dhabi - UAE") == "abu dhabi"
    assert city_key("Remote (EMEA)") == "remote"
    assert city_key("Berlin, Germany") == "berlin"
    assert city_key("") == ""
