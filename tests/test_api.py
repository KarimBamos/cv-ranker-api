import os
from fastapi.testclient import TestClient

os.environ.setdefault("ADMIN_SECRET_CODE", "ADMIN2026")

from app.main import app

client = TestClient(app)


def test_health_check():
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "service": "talentflow-screening-api"}


def test_public_catalog_endpoints():
    projects_res = client.get("/projects")
    assert projects_res.status_code == 200
    assert isinstance(projects_res.json(), dict)

    roles_res = client.get("/job-profiles")
    assert roles_res.status_code == 200
    assert len(roles_res.json()) >= 1


def test_admin_endpoints_require_valid_secret_code():
    roles = client.get("/job-profiles").json()
    first_role = next(iter(roles.keys()))

    no_header = client.get(f"/admin/ranking/{first_role}")
    assert no_header.status_code == 401

    wrong_header = client.get(
        f"/admin/ranking/{first_role}",
        headers={"X-Admin-Code": "MAUVAIS_CODE"},
    )
    assert wrong_header.status_code == 401

    valid_header = client.get(
        f"/admin/ranking/{first_role}",
        headers={"X-Admin-Code": os.environ["ADMIN_SECRET_CODE"]},
    )
    assert valid_header.status_code == 200
    assert isinstance(valid_header.json(), list)


def test_reject_invalid_cv_extension():
    roles = client.get("/job-profiles").json()
    first_role = next(iter(roles.keys()))

    res = client.post(
        "/applications",
        data={
            "candidate_name": "Test Candidat",
            "candidate_email": "test@exemple.com",
            "profile_key": first_role,
            "auto_process": "false",
        },
        files={"cv_file": ("virus.exe", b"MZ\x90\x00", "application/octet-stream")},
    )
    assert res.status_code == 422