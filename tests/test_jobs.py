from datetime import timedelta

import httpx
import respx

from app.connectors.adzuna import URL, AdzunaConnector
from app.models import Job
from app.schemas.job import JobQuery
from app.schemas.preference import PreferenceUpdate
from app.services import job_service, preference_service
from tests.conftest import make_job


async def titles(session, **query):
    return [job.title for job in await job_service.search(session, JobQuery(**query))]


async def test_search_filters(session):
    yesterday = job_service.today() - timedelta(days=1)
    await job_service.upsert_jobs(
        session,
        "test",
        [
            make_job("1", title="Data Analyst", salary_max=500_000, min_experience_years=1),
            make_job("2", title="Clerk", sector="government", location="All India"),
            make_job("3", title="Expired Analyst", deadline=yesterday),
            make_job("4", title="Remote Analyst", location="Delhi", remote=True),
        ],
    )
    assert "Expired Analyst" not in await titles(session)
    assert await titles(session, sector="government") == ["Clerk"]
    assert set(await titles(session, query="analyst jobs in")) == {"Data Analyst", "Remote Analyst"}
    assert await titles(session, remote=True) == ["Remote Analyst"]
    assert "Data Analyst" not in await titles(session, location="Delhi")
    assert "Clerk" in await titles(session, location="Delhi")
    assert "Data Analyst" not in await titles(session, min_salary=600_000)
    assert "Data Analyst" not in await titles(session, experience_years=0)
    assert await titles(session, query="100%_nothing") == []


async def test_preferences_affect_ranking(session, user):
    jobs = [make_job("1", skills=["SQL"]), make_job("2", title="Data Analyst II", skills=["Rust"])]
    await job_service.upsert_jobs(session, "test", jobs)
    preference = await preference_service.update_preferences(
        session, user.id, PreferenceUpdate(skills=["rust"])
    )
    ranked = await job_service.search(session, JobQuery(query="analyst"), preference)
    assert ranked[0].title == "Data Analyst II"


async def test_upsert_keeps_one_row(session, job):
    await job_service.upsert_jobs(session, "test", [make_job(title="Renamed")])
    session.expire_all()
    assert await titles(session) == ["Renamed"]


async def test_eligibility_never_guesses(session, user, job):
    job.min_experience_years, job.education = 3, "B.Tech"
    result = job_service.check_eligibility(job, user.preference)
    assert result.verdict == "check_requirements"
    user.preference.experience_years = 1
    assert job_service.check_eligibility(job, user.preference).verdict == "likely_not_eligible"


async def test_saved_and_tracked_jobs_are_private(client, session, user, headers, job):
    await client.put(f"/api/jobs/{job.id}/saved", headers=headers)
    await client.put(f"/api/jobs/{job.id}/saved", headers=headers)
    assert len((await client.get("/api/jobs/saved", headers=headers)).json()) == 1
    await client.post(f"/api/jobs/{job.id}/application", headers=headers)
    application = (await client.get("/api/applications", headers=headers)).json()[0]
    assert application["status"] == "draft"

    other = await job_service_user(session)
    url = f"/api/applications/{application['id']}"
    assert (await client.patch(url, json={"status": "offer"}, headers=other)).status_code == 404
    assert (await client.patch(url, json={"status": "applied"}, headers=headers)).status_code == 200


async def job_service_user(session):
    from app.services import auth_service

    other = await auth_service.create_user(
        session, name="B", email="b@example.com", channel="web", email_verified=True
    )
    await session.commit()
    return {"Authorization": f"Bearer {auth_service.create_access_token(other.id)}"}


ADZUNA = {
    "results": [
        {
            "id": "9",
            "title": "Python Dev",
            "company": {"display_name": "Acme"},
            "location": {"display_name": "Pune"},
            "redirect_url": "https://adzuna.in/9",
            "salary_min": 100.5,
            "salary_is_predicted": "1",
        },
        {"id": "10", "title": "Bad link", "redirect_url": "javascript:alert(1)"},
    ]
}


@respx.mock
async def test_adzuna_results_are_stored_and_cached(session, monkeypatch):
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=ADZUNA))
    monkeypatch.setattr(job_service, "get_connectors", lambda: [AdzunaConnector("id", "key")])
    query = JobQuery(query="python")
    for _ in range(2):
        assert await job_service.refresh_from_connectors(query) == []
    assert route.call_count == 1
    (job,) = await job_service.search(session, query)
    assert isinstance(job, Job) and job.salary_min is None and "Adzuna" in job.attribution
    await job_service.refresh_from_connectors(JobQuery(sector="government"))
    assert route.call_count == 1


@respx.mock
async def test_source_failure_degrades_without_leaking_the_key(session, monkeypatch, caplog, job):
    respx.get(URL).mock(return_value=httpx.Response(500))
    monkeypatch.setattr(job_service, "get_connectors", lambda: [AdzunaConnector("id", "s3cret")])
    query = JobQuery(query="analyst")
    assert await job_service.refresh_from_connectors(query) == ["adzuna"]
    assert len(await job_service.search(session, query)) == 1
    assert "s3cret" not in caplog.text
