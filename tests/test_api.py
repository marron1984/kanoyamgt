"""API とダッシュボードのスモークテスト。"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from kanoyamgt.clock import today as business_today
from kanoyamgt.services import ingest, recommend


@pytest.fixture()
def client(db):
    from kanoyamgt.api.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def seeded(db):
    today = business_today()
    with db.session_scope() as session:
        ingest.collect_rates(session, as_of=today, horizon_days=10, collector_names=["sample"])
        recommend.generate(session, as_of=today, horizon_days=10)
    return today


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_dashboard_renders(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "ダイレクトプライシング" in response.text
    assert "奈良春日 鹿のや" in response.text


def test_property_endpoint_lists_every_room(client):
    body = client.get("/api/property").json()
    assert len(body["rooms"]) == 5
    assert body["rooms"][0]["floor_rate"] < body["rooms"][0]["base_rate"]


def test_calendar_returns_a_row_per_night(client, seeded):
    body = client.get("/api/calendar?days=7").json()
    assert len(body["days"]) == 7
    day = body["days"][0]
    assert day["weekday"] in "月火水木金土日"
    assert len(day["recommendations"]) == 5
    assert day["market"]["samples"] > 0


def test_calendar_rejects_a_backwards_range(client):
    today = business_today()
    response = client.get(f"/api/calendar?from={today}&to={today - timedelta(days=3)}")
    assert response.status_code == 400


def test_recommendation_detail_exposes_the_factor_breakdown(client, seeded):
    rows = client.get("/api/recommendations?days=5").json()
    detail = client.get(f"/api/recommendations/{rows[0]['id']}").json()
    assert {f["key"] for f in detail["factors"]} >= {"dow", "season", "market", "pace"}
    assert detail["explanation"]


def test_missing_recommendation_returns_404(client, seeded):
    assert client.get("/api/recommendations/999999").status_code == 404


def test_approve_flow_changes_the_status(client, seeded):
    rows = [r for r in client.get("/api/recommendations?days=10").json() if r["status"] == "pending"]
    assert rows, "承認できる提案が無い"
    target = rows[0]

    response = client.post(
        f"/api/recommendations/{target['id']}/decision",
        json={"action": "approve", "actor": "テスト"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "approved"


def test_override_requires_a_price(client, seeded):
    rows = client.get("/api/recommendations?days=5").json()
    response = client.post(
        f"/api/recommendations/{rows[0]['id']}/decision", json={"action": "override"}
    )
    assert response.status_code == 400


def test_unknown_action_is_rejected(client, seeded):
    rows = client.get("/api/recommendations?days=5").json()
    response = client.post(
        f"/api/recommendations/{rows[0]['id']}/decision", json={"action": "delete-everything"}
    )
    assert response.status_code == 400


def test_bulk_approve(client, seeded):
    today = business_today()
    response = client.post(
        "/api/approve-bulk",
        json={
            "date_from": today.isoformat(),
            "date_to": (today + timedelta(days=10)).isoformat(),
            "max_change": 0.5,
        },
    )
    assert response.status_code == 200
    assert response.json()["approved"] >= 0


def test_csv_export_has_a_bom_and_japanese_headers(client, seeded):
    response = client.get("/api/export.csv?days=5")
    assert response.status_code == 200
    body = response.content
    assert body.startswith(b"\xef\xbb\xbf")  # Excel で開いても文字化けしないこと
    assert "宿泊日" in body.decode("utf-8-sig")


def test_jobs_can_be_triggered_from_the_dashboard(client):
    collected = client.post("/api/jobs/collect", json={"days": 3}).json()
    assert collected["saved"] > 0
    computed = client.post("/api/jobs/recommend", json={"days": 3}).json()
    assert computed["days"] == 4


def test_summary_counts_pending_proposals(client, seeded):
    body = client.get("/api/summary?days=10").json()
    assert body["property_name"] == "奈良春日 鹿のや"
    assert body["total"] >= body["pending"]
    assert body["connector"] == "dryrun"


def test_published_csv_can_be_downloaded_again(client, seeded):
    today = business_today()
    client.post(
        "/api/approve-bulk",
        json={
            "date_from": today.isoformat(),
            "date_to": (today + timedelta(days=10)).isoformat(),
            "max_change": 1.0,
        },
    )
    published = client.post("/api/jobs/publish", json={"days": 10, "connector": "csv"}).json()
    assert published["published"] > 0

    listing = client.get("/api/exports").json()
    assert listing and listing[0]["id"] == published["export_id"]

    download = client.get(f"/api/exports/{published['export_id']}")
    assert download.status_code == 200
    assert download.content.startswith(b"\xef\xbb\xbf")
    assert "stay_date" in download.content.decode("utf-8-sig")


def test_missing_export_returns_404(client, seeded):
    assert client.get("/api/exports/999999").status_code == 404
