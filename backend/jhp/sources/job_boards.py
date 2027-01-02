"""Job board directory and opt-in presets for public, machine-readable listings."""
from __future__ import annotations

from contracts.api_models import JobBoard, SourceCustom


def rss(name: str, site: str, feed: str, *, remote: bool = True, **options) -> SourceCustom:
    return SourceCustom(name=name, kind="rss", provider="rss",
                        location_policy="remote_ok_if_region_allows" if remote else "standard",
                        entry={"name": name, "careers_url": site, "rss": {
                            "url": feed, "include_description": True, "remote_region": remote, **options,
                        }})


def api(name: str, site: str, feed: str, *, remote: bool = True, min_poll_minutes: int | None = None,
        **options) -> SourceCustom:
    entry = {"name": name, "careers_url": site, "json_api": {"url": feed, "link": "{url}", "remote_region": True,
                                                          **({"workplace": "remote"} if remote else {}), **options}}
    if min_poll_minutes:
        entry["min_poll_minutes"] = min_poll_minutes
    return SourceCustom(name=name, kind="json_api", provider="json-api",
                        location_policy="remote_ok_if_region_allows", entry=entry)


WWR = rss("We Work Remotely", "https://weworkremotely.com/", "https://weworkremotely.com/remote-jobs.rss",
          company_from_title="prefix", location_tag="region")
REMOTE_OK = api("Remote OK", "https://remoteok.com/", "https://remoteok.com/api", title="{position}",
                company="{company}", location="{location}", date="{date}", description_field="description")
HIMALAYAS = api("Himalayas", "https://himalayas.app/jobs", "https://himalayas.app/jobs/api?limit=20", list="jobs",
                title="{title}", company="{companyName}", location_list="locationRestrictions", link="{guid}",
                apply_link="{applicationLink}", closes_field="expiryDate",
                date="{pubDate}", description_field="description", total="totalCount",
                min_poll_minutes=120, pages={"in": "query", "path": "cursor", "next": "nextCursor", "max": 10})
REMOTIVE = rss("Remotive", "https://remotive.com/remote-jobs", "https://remotive.com/remote-jobs/feed",
               company_tag="company")
YC = SourceCustom(name="Y Combinator remote jobs", kind="careers_page", provider="yc-jobs",
                  entry={"name": "Y Combinator remote jobs"}, location_policy="remote_ok_if_region_allows")
NOMADS = api("Working Nomads", "https://www.workingnomads.com/jobs", "https://www.workingnomads.com/api/exposed_jobs/",
             title="{title}", company="{company_name}", location="{location}", date="{pub_date}",
             description_field="description")
JOBICY = api("Jobicy", "https://jobicy.com/", "https://jobicy.com/api/jobs?count=50", list="jobs", title="{jobTitle}",
             company="{companyName}", date="{pubDate}", location="{jobGeo}", description_field="jobDescription",
             closes_field="expiryDate",
             min_poll_minutes=60)
REAL_WORK = rss("Real Work From Anywhere", "https://www.realworkfromanywhere.com/",
                "https://www.realworkfromanywhere.com/rss.xml", company_from_title="suffix", default_location="Worldwide")
FOUR_DAY = api("4 Day Week", "https://4dayweek.io/", "https://4dayweek.io/api/v2/jobs?limit=100", list="data",
               remote=False, title="{title}", company="{company.name}", workplace="{work_arrangement}",
               location_list="locations", location_item="{city}, {country}", date="{posted_at}",
               description_field="description", closes_field="expires_at", total="total", min_poll_minutes=30,
               pages={"in": "query", "path": "page", "start": 1, "has_more": "has_more", "max": 10})
HASJOB = rss("Hasjob", "https://hasjob.co/", "https://hasjob.co/feed", remote=False, company_from_summary=True)

def effective_entry(provider: str | None, entry: dict) -> dict:
    """Upgrade only exact shipped recipes. A switch toggle also sets user_modified."""
    if provider == "json-api":
        for board, old_pages in (
            (HIMALAYAS, {"in": "query", "path": "offset", "step": 20, "size": 20, "max": 4}),
            (FOUR_DAY, {"in": "query", "path": "page", "start": 1, "max": 3}),
        ):
            original = dict(board.entry)
            original.pop("min_poll_minutes")
            original["json_api"] = {**original["json_api"], "pages": old_pages}
            if entry == original:
                return board.model_copy(deep=True).entry
    return entry


# Retire only known broken recipes. Keep the stored settings intact for edits and later verified replacements.
_MANUAL = {
    "axiom-recruit": ("html-list", {"name": "Axiom Recruit", "careers_url": "https://www.axiomrecruit.com/job-search/",
                                    "html_list": {}}, "https://www.axiomrecruit.com/"),
    "lockheed-martin": ("eightfold", {"name": "Lockheed Martin", "careers_url": "https://www.lockheedmartinjobs.com/"},
                        "https://www.lockheedmartinjobs.com/"),
    "capgemini": ("json-api", {
        "name": "Capgemini", "careers_url": "https://www.capgemini.com/careers/join-capgemini/job-search/?country_code=en-ae",
        "json_api": {"url": "https://www.capgemini.com/wp-json/macs/v1/jobs?country_code=en-ae&size=50&page=1",
                     "list": "data", "title": "{title}", "link": "{apply_job_url}", "location": "{location}",
                     "date": "{indexed_at}", "total": "total",
                     "pages": {"in": "query", "path": "page", "start": 1, "step": 1, "size": 50}}},
        "https://jobs.capgemini.com/"),
    "totalenergies": ("avature", {"name": "TotalEnergies", "careers_url": "https://careers.totalenergies.com/en"},
                      "https://totalenergies.com/careers"),
    "virgin-mobile-uae-beyond-one": ("greenhouse", {"name": "Virgin Mobile UAE (Beyond ONE)", "slug": "beyondone"},
                                     "https://beyond.one/about-us/"),
    "emirates-group": ("avature", {"name": "Emirates Group", "careers_url":
                                   "https://www.emiratesgroupcareers.com/search-and-apply/?location=United%20Arab%20Emirates"},
                       "https://www.emiratesgroupcareers.com/search-and-apply/"),
}


def manual_url(seed_id: str | None, provider: str | None, entry: dict) -> str | None:
    recipe = _MANUAL.get(seed_id or "")
    return recipe[2] if recipe and (provider, entry) == recipe[:2] else None


JOB_BOARDS = (
    JobBoard(name="LinkedIn Jobs", url="https://www.linkedin.com/jobs/", group="Worldwide"),
    JobBoard(name="Indeed", url="https://www.indeed.com/", group="Worldwide"),
    JobBoard(name="Glassdoor", url="https://www.glassdoor.com/Job/", group="Worldwide"),
    JobBoard(name="We Work Remotely", url="https://weworkremotely.com/", group="Worldwide", scan=WWR),
    JobBoard(name="Remote OK", url="https://remoteok.com/", group="Worldwide", scan=REMOTE_OK),
    JobBoard(name="Himalayas", url="https://himalayas.app/jobs", group="Worldwide", scan=HIMALAYAS),
    JobBoard(name="Remotive", url="https://remotive.com/remote-jobs", group="Worldwide", scan=REMOTIVE),
    JobBoard(name="Wellfound", url="https://wellfound.com/jobs", group="Worldwide"),
    JobBoard(name="Y Combinator Work at a Startup", url="https://www.ycombinator.com/jobs", group="Worldwide", scan=YC,
             note="Scans Y Combinator's public jobs pages."),
    JobBoard(name="Arc.dev", url="https://arc.dev/remote-jobs", group="Worldwide"),
    JobBoard(name="Working Nomads", url="https://www.workingnomads.com/jobs", group="Worldwide", scan=NOMADS),
    JobBoard(name="Jobicy", url="https://jobicy.com/", group="Worldwide", scan=JOBICY),
    JobBoard(name="Real Work From Anywhere", url="https://www.realworkfromanywhere.com/", group="Worldwide", scan=REAL_WORK),
    JobBoard(name="Remote Rocketship", url="https://www.remoterocketship.com/", group="Worldwide",
             note="Its jobs API requires a paid account and key."),
    JobBoard(name="Jobgether", url="https://jobgether.com/", group="Worldwide"),
    JobBoard(name="Jobbatical", url="https://www.jobbatical.com/", group="Worldwide", note="Relocation services."),
    JobBoard(name="Remote.com Jobs", url="https://remote.com/jobs", group="Worldwide", note="This job board has closed."),
    JobBoard(name="Dynamite Jobs", url="https://dynamitejobs.com/", group="Worldwide"),
    JobBoard(name="Jobspresso", url="https://jobspresso.co/remote-work/", group="Worldwide"),
    JobBoard(name="JustRemote", url="https://justremote.co/remote-jobs", group="Worldwide"),
    JobBoard(name="DailyRemote", url="https://dailyremote.com/", group="Worldwide"),
    JobBoard(name="NoDesk", url="https://nodesk.co/remote-jobs/", group="Worldwide"),
    JobBoard(name="4 Day Week", url="https://4dayweek.io/", group="Worldwide", scan=FOUR_DAY),
    JobBoard(name="Toptal", url="https://www.toptal.com/talent/apply", group="Worldwide"),
    JobBoard(name="Turing", url="https://www.turing.com/jobs", group="Worldwide"),
    JobBoard(name="Bayt.com", url="https://www.bayt.com/en/international/jobs/", group="Gulf"),
    JobBoard(name="GulfTalent", url="https://www.gulftalent.com/jobs", group="Gulf"),
    JobBoard(name="NaukriGulf", url="https://www.naukrigulf.com/", group="Gulf"),
    JobBoard(name="Foundit Gulf", url="https://www.founditgulf.com/", group="Gulf"),
    JobBoard(name="Dubizzle Jobs", url="https://dubai.dubizzle.com/jobs/", group="Gulf"),
    JobBoard(name="Laimoon", url="https://jobs.laimoon.com/", group="Gulf"),
    JobBoard(name="Qureos", url="https://app.qureos.com/jobs", group="Gulf"),
    JobBoard(name="Michael Page UAE", url="https://www.michaelpage.ae/jobs", group="Gulf", seed_id="michael-page-uae",
             note="Uses the existing UAE recruiter source."),
    JobBoard(name="Hays UAE", url="https://www.hays.ae/job-search", group="Gulf", note="Its search pages are excluded by the scannerâ€™s robots policy."),
    JobBoard(name="Robert Walters Middle East", url="https://www.robertwalters.ae/jobs/middle-east.html", group="Gulf",
             note="The site blocks automated scans."),
    JobBoard(name="Indeed UAE", url="https://ae.indeed.com/", group="Gulf"),
    JobBoard(name="Tanqeeb", url="https://www.tanqeeb.com/", group="Gulf"),
    JobBoard(name="Naukri.com", url="https://www.naukri.com/", group="India"),
    JobBoard(name="Instahyre", url="https://www.instahyre.com/", group="India"),
    JobBoard(name="Cutshort", url="https://cutshort.io/jobs", group="India"),
    JobBoard(name="Hirist.tech", url="https://www.hirist.tech/", group="India"),
    JobBoard(name="Foundit India", url="https://www.foundit.in/", group="India"),
    JobBoard(name="Shine.com", url="https://www.shine.com/job-search", group="India"),
    JobBoard(name="TimesJobs", url="https://www.timesjobs.com/", group="India"),
    JobBoard(name="IIMJobs", url="https://www.iimjobs.com/", group="India"),
    JobBoard(name="Hasjob", url="https://hasjob.co/", group="India", scan=HASJOB),
    JobBoard(name="Internshala", url="https://internshala.com/", group="India"),
    JobBoard(name="Talent.com", url="https://in.talent.com/", group="India"),
    JobBoard(name="National Career Service (NCS)", url="https://www.ncs.gov.in/", group="India"),
    JobBoard(name="Apna", url="https://apna.co/jobs", group="India"),
)
