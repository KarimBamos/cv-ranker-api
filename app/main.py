import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, status

from app.auth import require_admin_code
from app.schemas import (
    ApplicationSubmitResponse,
    JobProfileCreateRequest,
    ProjectCreateRequest,
    RankedCandidateItem,
)
from app.scoring_engine import (
    APPS_DIR,
    ARCHIVED_APPS_DIR,
    archive_application_record,
    atomic_write_bytes,
    atomic_write_text,
    delete_application_completely,
    evaluate_cv_for_role,
    extract_cv_text_with_meta,
    get_all_job_profiles,
    get_all_projects,
    resource_lock,
    save_audit_log,
    save_custom_job_profile,
    save_project,
)

app = FastAPI(
    title="TalentFlow IA — Screening & Ranking API",
    version="1.0.0",
    description="API FastAPI de dépôt de CV, évaluation structurée par critères pondérés et classement déterministe.",
)

APPS_DIR.mkdir(parents=True, exist_ok=True)
ARCHIVED_APPS_DIR.mkdir(parents=True, exist_ok=True)


def _slugify_key(title: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "_" for ch in title).strip("_")
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned or f"item_{uuid.uuid4().hex[:6]}"


def _load_application_record(application_id: str) -> tuple[dict[str, Any], Path] | None:
    for folder in (APPS_DIR, ARCHIVED_APPS_DIR):
        p = folder / f"{application_id}.json"
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if folder == ARCHIVED_APPS_DIR:
                data["archived"] = True
            return data, p
    return None


def _run_evaluation_and_persist(record: dict[str, Any]) -> dict[str, Any]:
    app_id = str(record["application_id"])
    with resource_lock(f"app_{app_id}"):
        report, score, used_model = evaluate_cv_for_role(
            cv_text=str(record["cv_text"]),
            profile_key=str(record["profile_key"]),
            ocr_used=bool(record.get("ocr_used", False)),
        )
        log_path = save_audit_log(
            application_id=app_id,
            cv_text=str(record["cv_text"]),
            profile_key=str(record["profile_key"]),
            report=report,
            weighted_score=score,
            model_used=used_model,
        )
        record["status"] = "ANALYSE_TERMINEE"
        record["processed_at_utc"] = datetime.now(timezone.utc).isoformat()
        record["model_used"] = used_model
        record["weighted_score"] = score
        record["report"] = report.model_dump()
        record["audit_log_path"] = str(log_path)

        target_dir = ARCHIVED_APPS_DIR if record.get("archived") else APPS_DIR
        atomic_write_text(target_dir / f"{app_id}.json", json.dumps(record, ensure_ascii=False, indent=2))
    return record


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "talentflow-screening-api"}


@app.get("/projects")
def list_projects() -> dict[str, dict[str, str]]:
    return get_all_projects()


@app.get("/job-profiles")
def list_job_profiles() -> dict[str, dict[str, object]]:
    return get_all_job_profiles()


@app.post("/applications", response_model=ApplicationSubmitResponse, status_code=status.HTTP_201_CREATED)
async def submit_application(
    candidate_name: str = Form(...),
    candidate_email: str = Form(...),
    profile_key: str = Form(...),
    candidate_phone: str = Form(default=""),
    auto_process: bool = Form(default=True),
    cv_file: UploadFile = File(...),
) -> ApplicationSubmitResponse:
    profiles = get_all_job_profiles()
    if profile_key not in profiles:
        raise HTTPException(status_code=404, detail=f"Poste inconnu : {profile_key}")

    projects = get_all_projects()
    raw_bytes = await cv_file.read()
    filename = cv_file.filename or "cv.pdf"

    try:
        ext_meta = extract_cv_text_with_meta(filename, raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    app_id = f"APP-{uuid.uuid4().hex[:8].upper()}"
    cv_storage_path = APPS_DIR / f"{app_id}_{Path(filename).name}"
    with resource_lock(f"app_{app_id}"):
        atomic_write_bytes(cv_storage_path, raw_bytes)

    p_info = profiles[profile_key]
    proj_key = str(p_info.get("project_key") or "recrutement_data_ia")
    proj_name = str(p_info.get("project_name") or projects.get(proj_key, {}).get("name") or "Programme Data & IA")

    record: dict[str, Any] = {
        "application_id": app_id,
        "submitted_at_utc": datetime.now(timezone.utc).isoformat(),
        "candidate_name": candidate_name.strip(),
        "candidate_email": candidate_email.strip(),
        "candidate_phone": candidate_phone.strip(),
        "project_key": proj_key,
        "project_name": proj_name,
        "profile_key": profile_key,
        "role_title": str(p_info["title"]),
        "cv_filename": Path(filename).name,
        "cv_file_path": str(cv_storage_path),
        "cv_text": str(ext_meta["text"]),
        "detected_mime": ext_meta.get("detected_mime", ""),
        "scanned_pdf_detected": bool(ext_meta.get("scanned_pdf_detected", False)),
        "ocr_used": bool(ext_meta.get("ocr_used", False)),
        "extraction_warning": ext_meta.get("extraction_warning"),
        "status": "EN_ATTENTE",
        "archived": False,
        "weighted_score": None,
        "report": None,
    }

    with resource_lock(f"app_{app_id}"):
        atomic_write_text(APPS_DIR / f"{app_id}.json", json.dumps(record, ensure_ascii=False, indent=2))

    if auto_process:
        try:
            record = _run_evaluation_and_persist(record)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Erreur d'évaluation IA : {exc}") from exc

    return ApplicationSubmitResponse(
        application_id=app_id,
        status=str(record["status"]),
        role_title=str(record["role_title"]),
        weighted_score=record.get("weighted_score"),
        extraction_warning=record.get("extraction_warning"),
        report=record.get("report"),
    )


@app.get("/admin/ranking/{profile_key}", response_model=list[RankedCandidateItem], dependencies=[Depends(require_admin_code)])
def get_role_ranking(profile_key: str) -> list[RankedCandidateItem]:
    profiles = get_all_job_profiles()
    if profile_key not in profiles:
        raise HTTPException(status_code=404, detail=f"Poste inconnu : {profile_key}")

    scored: list[dict[str, Any]] = []
    if APPS_DIR.exists():
        for meta_file in APPS_DIR.glob("*.json"):
            try:
                rec = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            if rec.get("profile_key") == profile_key and not rec.get("archived") and rec.get("weighted_score") is not None:
                scored.append(rec)

    scored_sorted = sorted(
        scored,
        key=lambda r: (
            -float(r.get("weighted_score") or 0.0),
            str(r.get("submitted_at_utc") or ""),
            str(r.get("application_id") or ""),
        ),
    )

    items: list[RankedCandidateItem] = []
    for idx, rec in enumerate(scored_sorted, start=1):
        rep = rec.get("report") or {}
        items.append(
            RankedCandidateItem(
                rank=idx,
                application_id=str(rec.get("application_id", "")),
                candidate_name=str(rec.get("candidate_name", "")),
                weighted_score=float(rec.get("weighted_score") or 0.0),
                raw_criteria_mean=rep.get("raw_criteria_mean"),
                weighted_vs_raw_delta=rep.get("weighted_vs_raw_delta"),
                confidence_level=str(rep.get("confidence_level") or "MODÉRÉE"),
                recommended_next_step=str(rep.get("recommended_next_step") or "REVIEW_MANUALLY"),
                submitted_at_utc=str(rec.get("submitted_at_utc") or ""),
            )
        )
    return items


@app.post("/admin/applications/{application_id}/process", dependencies=[Depends(require_admin_code)])
def process_single_application(application_id: str) -> dict[str, Any]:
    found = _load_application_record(application_id)
    if not found:
        raise HTTPException(status_code=404, detail="Candidature introuvable.")
    record, _ = found
    try:
        updated = _run_evaluation_and_persist(record)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "application_id": updated["application_id"],
        "status": updated["status"],
        "weighted_score": updated["weighted_score"],
        "report": updated["report"],
    }


@app.post("/admin/applications/{application_id}/archive", dependencies=[Depends(require_admin_code)])
def archive_application(application_id: str, reason: str = "Archivage RH") -> dict[str, Any]:
    archived = archive_application_record(application_id, reason=reason)
    if not archived:
        raise HTTPException(status_code=404, detail="Candidature active introuvable.")
    return {"application_id": application_id, "status": archived["status"], "archived": True}


@app.delete("/admin/applications/{application_id}", dependencies=[Depends(require_admin_code)])
def delete_application(application_id: str, reason: str = "Suppression administrative") -> dict[str, Any]:
    result = delete_application_completely(application_id, reason=reason)
    if result["deleted_artifacts_count"] == 0:
        raise HTTPException(status_code=404, detail="Aucun dossier trouvé pour cet identifiant.")
    return {"application_id": application_id, "deleted": True, **result}


@app.post("/admin/projects", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin_code)])
def create_project(payload: ProjectCreateRequest) -> dict[str, Any]:
    pkey = _slugify_key(payload.name)
    record = save_project(pkey, payload.name, payload.code, payload.description)
    return {"project_key": pkey, **record}


@app.post("/admin/job-profiles", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin_code)])
def create_job_profile(payload: JobProfileCreateRequest) -> dict[str, Any]:
    projects = get_all_projects()
    if payload.project_key not in projects:
        raise HTTPException(status_code=404, detail=f"Projet inconnu : {payload.project_key}")

    pkey = _slugify_key(payload.title)
    criteria_tuples = [(c.name, c.weight, c.description) for c in payload.criteria]
    try:
        record = save_custom_job_profile(
            profile_key=pkey,
            title=payload.title,
            department=payload.department,
            description=payload.description,
            criteria_with_weights=criteria_tuples,
            project_key=payload.project_key,
            project_name=str(projects[payload.project_key]["name"]),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"profile_key": pkey, **record}