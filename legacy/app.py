import base64
import csv
import io
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

from scoring_engine import (
    APPS_DIR,
    ARCHIVED_APPS_DIR,
    MAX_CV_SIZE_BYTES,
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
    unarchive_application_record,
    verify_admin_secret_code,
)

st.set_page_config(
    page_title="TalentFlow IA — Recrutement & Pré-sélection",
    page_icon="🎯",
    layout="wide",
)

APPS_DIR.mkdir(parents=True, exist_ok=True)
ARCHIVED_APPS_DIR.mkdir(parents=True, exist_ok=True)

ADMIN_TTL_SECONDS = int(os.getenv("ADMIN_SESSION_TTL_MINUTES", "60")) * 60
ADMIN_MAX_ATTEMPTS = int(os.getenv("ADMIN_MAX_ATTEMPTS", "5"))
ADMIN_LOCKOUT_SECONDS = int(os.getenv("ADMIN_LOCKOUT_SECONDS", "120"))


def _load_avatar_data_uri() -> str:
    """Charge la photo de profil depuis assets/ en Data URI Base64 (compatible local & Streamlit Cloud)."""
    for candidate in (
        Path("assets/profile.jpg"),
        Path("assets/profile.jpeg"),
        Path("assets/profile.png"),
        Path("assets/profile.webp"),
    ):
        if candidate.exists():
            ext = candidate.suffix.lower().lstrip(".")
            mime = "image/jpeg" if ext in {"jpg", "jpeg"} else f"image/{ext}"
            b64 = base64.b64encode(candidate.read_bytes()).decode("ascii")
            return f"data:{mime};base64,{b64}"
    return ""


def apply_pro_theme_and_fixed_topbar() -> None:
    """Applique une palette sombre sobre et une barre supérieure fixe avec texte défilant en continu."""
    st.markdown(
        """
        <style>
        [data-testid="stHeader"] {
            background: transparent !important;
            height: 0px !important;
        }
        .block-container {
            padding-top: 3.6rem !important;
        }

        /* Barre supérieure fixe en haut de l'écran */
        .tf-fixed-topbar {
            position: fixed;
            top: 0;
            left: 0;
            right: 0;
            height: 40px;
            z-index: 9999;
            display: flex;
            align-items: center;
            overflow: hidden;
            background: linear-gradient(90deg, #050a12 0%, #0a1628 50%, #050a12 100%);
            border-bottom: 1px solid rgba(56, 189, 248, 0.35);
            box-shadow: 0 4px 16px rgba(2, 6, 23, 0.55);
        }

        /* Piste défilante continue sans coupure */
        .tf-marquee-track {
            display: flex;
            width: max-content;
            animation: tf-scroll-x 28s linear infinite;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.75rem;
            font-weight: 600;
            letter-spacing: 0.12em;
            color: #bae6fd;
            text-transform: uppercase;
            white-space: nowrap;
        }
        .tf-fixed-topbar:hover .tf-marquee-track {
            animation-play-state: paused;
        }
        .tf-marquee-group {
            display: flex;
            align-items: center;
            flex-shrink: 0;
        }
        .tf-marquee-item {
            display: inline-flex;
            align-items: center;
            gap: 10px;
            padding: 0 28px;
        }
        .tf-topbar-bolt {
            color: #38bdf8;
        }
        .tf-topbar-sep {
            color: rgba(148, 163, 184, 0.45);
        }

        @keyframes tf-scroll-x {
            0%   { transform: translateX(0%); }
            100% { transform: translateX(-50%); }
        }

        /* Bloc avatar & statut dans la barre latérale */
        .tf-avatar-box {
            display: flex;
            flex-direction: column;
            align-items: center;
            margin: 6px 0 14px 0;
        }
        .tf-avatar-ring {
            width: 112px;
            height: 112px;
            border-radius: 50%;
            padding: 3px;
            border: 3px solid #10b981;
            box-shadow: 0 0 20px rgba(16, 185, 129, 0.32);
            background: #09111e;
            overflow: hidden;
            display: flex;
            align-items: center;
            justify-content: center;
        }
        .tf-avatar-ring img {
            width: 100%;
            height: 100%;
            object-fit: cover;
            object-position: center top;
            border-radius: 50%;
            display: block;
        }
        .tf-status-pill {
            margin-top: 10px;
            display: inline-flex;
            align-items: center;
            gap: 8px;
            padding: 5px 14px;
            border-radius: 999px;
            background: rgba(16, 185, 129, 0.12);
            border: 1px solid rgba(16, 185, 129, 0.45);
            color: #10b981;
            font-size: 0.72rem;
            font-weight: 700;
            letter-spacing: 0.08em;
            text-transform: uppercase;
        }
        .tf-status-dot {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: #10b981;
            box-shadow: 0 0 8px #10b981;
        }
        </style>

        <div class="tf-fixed-topbar">
            <div class="tf-marquee-track">
                <div class="tf-marquee-group">
                    <span class="tf-marquee-item">
                        <span class="tf-topbar-bolt">⚡</span>
                        <span>ENGINEERING Y. BAMOGO</span>
                        <span class="tf-topbar-sep">•</span>
                        <span>TALENTFLOW IA — SCORING PONDÉRÉ &amp; CLASSEMENT CANDIDATS</span>
                        <span class="tf-topbar-sep">•</span>
                        <span>ANCRAGE DES PREUVES &amp; SUPERVISION HUMAINE</span>
                    </span>
                </div>
                <div class="tf-marquee-group" aria-hidden="true">
                    <span class="tf-marquee-item">
                        <span class="tf-topbar-bolt">⚡</span>
                        <span>ENGINEERING Y. BAMOGO</span>
                        <span class="tf-topbar-sep">•</span>
                        <span>TALENTFLOW IA — SCORING PONDÉRÉ &amp; CLASSEMENT CANDIDATS</span>
                        <span class="tf-topbar-sep">•</span>
                        <span>ANCRAGE DES PREUVES &amp; SUPERVISION HUMAINE</span>
                    </span>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_sidebar_profile_header() -> None:
    """Affiche l'avatar circulaire encadré et le badge actif en haut de la sidebar."""
    avatar_uri = _load_avatar_data_uri()
    if avatar_uri:
        avatar_html = f'<div class="tf-avatar-ring"><img src="{avatar_uri}" alt="Profil" /></div>'
    else:
        avatar_html = (
            '<div class="tf-avatar-ring" style="color:#10b981;font-weight:700;font-size:1.4rem;">'
            "TF"
            "</div>"
        )

    st.markdown(
        f"""
        <div class="tf-avatar-box">
            {avatar_html}
            <div style="margin-top:12px;font-weight:800;font-size:1.05rem;letter-spacing:0.06em;">
                🏛️ TALENTFLOW IA
            </div>
            <div class="tf-status-pill">
                <span class="tf-status-dot"></span>
                SYSTÈME IA ACTIF
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def slugify_key(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
    return slug or f"elem_{uuid.uuid4().hex[:6]}"


def _init_admin_auth_state() -> None:
    st.session_state.setdefault("admin_authenticated_at", None)
    st.session_state.setdefault("admin_failed_attempts", 0)
    st.session_state.setdefault("admin_lockout_until", 0.0)


def _is_admin_authenticated() -> bool:
    _init_admin_auth_state()
    auth_at = st.session_state.get("admin_authenticated_at")
    if not auth_at:
        return False
    if (time.monotonic() - float(auth_at)) > ADMIN_TTL_SECONDS:
        st.session_state["admin_authenticated_at"] = None
        return False
    return True


def _logout_admin() -> None:
    st.session_state["admin_authenticated_at"] = None


def render_admin_gate() -> bool:
    """Affiche l'écran de saisie du code secret administrateur tant que la session n'est pas valide."""
    _init_admin_auth_state()
    if _is_admin_authenticated():
        return True

    st.header("Accès Administrateur")
    st.write("Saisissez le code secret administrateur pour accéder au pilotage, au classement et aux paramètres.")

    now = time.monotonic()
    lockout_until = float(st.session_state.get("admin_lockout_until") or 0.0)
    if now < lockout_until:
        remaining = int(lockout_until - now) + 1
        st.error(f"Trop de tentatives infructueuses. Réessayez dans {remaining} seconde(s).")
        return False

    with st.form("admin_secret_code_form", clear_on_submit=True):
        code_input = st.text_input(
            "Code secret administrateur",
            type="password",
            placeholder="Entrez le code secret",
        )
        submitted = st.form_submit_button("Déverrouiller l'espace administrateur", type="primary")

    if submitted:
        if verify_admin_secret_code(code_input):
            st.session_state["admin_authenticated_at"] = time.monotonic()
            st.session_state["admin_failed_attempts"] = 0
            st.session_state["admin_lockout_until"] = 0.0
            st.rerun()
        else:
            attempts = int(st.session_state.get("admin_failed_attempts") or 0) + 1
            st.session_state["admin_failed_attempts"] = attempts
            if attempts >= ADMIN_MAX_ATTEMPTS:
                st.session_state["admin_lockout_until"] = time.monotonic() + ADMIN_LOCKOUT_SECONDS
                st.session_state["admin_failed_attempts"] = 0
                st.error(
                    f"Limite de {ADMIN_MAX_ATTEMPTS} tentatives atteinte. "
                    f"Accès temporairement bloqué pendant {ADMIN_LOCKOUT_SECONDS} secondes."
                )
            else:
                left = ADMIN_MAX_ATTEMPTS - attempts
                st.error(f"Code secret invalide. Tentatives restantes avant blocage temporaire : {left}.")

    return False


def list_applications(include_archived: bool = False) -> list[dict]:
    records: list[dict] = []
    dirs = [APPS_DIR, ARCHIVED_APPS_DIR] if include_archived else [APPS_DIR]
    for folder in dirs:
        if not folder.exists():
            continue
        for meta_file in sorted(folder.glob("*.json"), reverse=True):
            try:
                data = json.loads(meta_file.read_text(encoding="utf-8"))
                if folder == ARCHIVED_APPS_DIR:
                    data["archived"] = True
                records.append(data)
            except Exception:
                continue
    records.sort(key=lambda r: str(r.get("submitted_at_utc") or ""), reverse=True)
    return records


def save_application(record: dict) -> Path:
    app_id = str(record["application_id"])
    target_dir = ARCHIVED_APPS_DIR if record.get("archived") else APPS_DIR
    out_path = target_dir / f"{app_id}.json"
    with resource_lock(f"app_{app_id}"):
        atomic_write_text(out_path, json.dumps(record, ensure_ascii=False, indent=2))
    return out_path


def process_application(record: dict) -> dict:
    app_id = str(record["application_id"])
    with resource_lock(f"app_{app_id}"):
        report, score, used_model = evaluate_cv_for_role(
            cv_text=record["cv_text"],
            profile_key=record["profile_key"],
            ocr_used=bool(record.get("ocr_used", False)),
        )
        log_path = save_audit_log(
            application_id=app_id,
            cv_text=record["cv_text"],
            profile_key=record["profile_key"],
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
        out_path = target_dir / f"{app_id}.json"
        atomic_write_text(out_path, json.dumps(record, ensure_ascii=False, indent=2))
    return record


def rank_role_applications(role_records: list[dict]) -> tuple[list[tuple[int, dict]], list[dict]]:
    scored = [r for r in role_records if r.get("weighted_score") is not None and not r.get("archived")]
    pending = [r for r in role_records if r.get("weighted_score") is None and not r.get("archived")]

    scored_sorted = sorted(
        scored,
        key=lambda r: (
            -float(r.get("weighted_score") or 0.0),
            str(r.get("submitted_at_utc") or ""),
            str(r.get("application_id") or ""),
        ),
    )
    ranked = [(idx, rec) for idx, rec in enumerate(scored_sorted, start=1)]
    return ranked, pending


def build_role_summary_rows(
    role_keys: list[str],
    records: list[dict],
    profiles: dict[str, dict[str, object]],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for rkey in role_keys:
        r_recs = [r for r in records if r.get("profile_key") == rkey and not r.get("archived")]
        if not r_recs:
            continue
        ranked_list, pending_list = rank_role_applications(r_recs)
        scores = [float(rec["weighted_score"]) for _, rec in ranked_list if rec.get("weighted_score") is not None]

        rec_counts = {"TOP_INTERVIEW": 0, "REVIEW_MANUALLY": 0, "NOT_MATCHING": 0}
        for _, rec in ranked_list:
            step = str((rec.get("report") or {}).get("recommended_next_step") or "")
            if step in rec_counts:
                rec_counts[step] += 1

        prof_meta = profiles.get(rkey, {})
        rows.append(
            {
                "Poste": str(prof_meta.get("title") or r_recs[0].get("role_title") or rkey),
                "Projet": str(prof_meta.get("project_name") or r_recs[0].get("project_name") or "—"),
                "Actives": len(r_recs),
                "Classées": len(ranked_list),
                "En attente": len(pending_list),
                "Score moyen": f"{round(sum(scores) / len(scores), 2)}/10" if scores else "—",
                "Meilleur score": f"{max(scores):.2f}/10" if scores else "—",
                "Répartition reco.": (
                    f"Entretien: {rec_counts['TOP_INTERVIEW']} • "
                    f"Revue: {rec_counts['REVIEW_MANUALLY']} • "
                    f"Non retenu: {rec_counts['NOT_MATCHING']}"
                ),
            }
        )
    return rows


def build_clean_json_export(records: list[dict]) -> list[dict[str, object]]:
    exported: list[dict[str, object]] = []
    for r in records:
        rep = r.get("report") or {}
        criteria_clean = [
            {
                "criterion_name": c.get("criterion_name", ""),
                "weight": c.get("weight", 0.0),
                "score_1_to_10": c.get("score_1_to_10"),
                "grounding_rate": c.get("grounding_rate", 1.0),
            }
            for c in rep.get("criteria_breakdown", [])
        ]
        exported.append(
            {
                "application_id": r.get("application_id", ""),
                "submitted_at_utc": r.get("submitted_at_utc", ""),
                "processed_at_utc": r.get("processed_at_utc", ""),
                "candidate_name": r.get("candidate_name", ""),
                "candidate_email": r.get("candidate_email", ""),
                "candidate_phone": r.get("candidate_phone", ""),
                "project_key": r.get("project_key", ""),
                "project_name": r.get("project_name", ""),
                "profile_key": r.get("profile_key", ""),
                "role_title": r.get("role_title", ""),
                "status": r.get("status", ""),
                "archived": bool(r.get("archived", False)),
                "weighted_score": r.get("weighted_score"),
                "raw_criteria_mean": rep.get("raw_criteria_mean"),
                "weighted_vs_raw_delta": rep.get("weighted_vs_raw_delta"),
                "confidence_level": rep.get("confidence_level", ""),
                "recommended_next_step": rep.get("recommended_next_step", ""),
                "human_review_required": rep.get("human_review_required", True),
                "criteria_scores": criteria_clean,
                "top_strengths": rep.get("top_strengths", []),
                "missing_skills_or_risks": rep.get("missing_skills_or_risks", []),
                "objective_summary": rep.get("objective_summary", ""),
            }
        )
    return exported


def build_csv_export(records: list[dict]) -> bytes:
    buf = io.StringIO()
    fieldnames = [
        "application_id",
        "submitted_at_utc",
        "processed_at_utc",
        "candidate_name",
        "candidate_email",
        "candidate_phone",
        "project_key",
        "project_name",
        "profile_key",
        "role_title",
        "status",
        "archived",
        "ocr_used",
        "weighted_score",
        "raw_criteria_mean",
        "weighted_vs_raw_delta",
        "criteria_scores_detail",
        "overall_grounding_rate",
        "confidence_level",
        "recommended_next_step",
        "human_review_required",
        "model_used",
        "threshold_alerts",
        "top_strengths",
        "missing_skills_or_risks",
        "objective_summary",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for r in records:
        rep = r.get("report") or {}
        crit_formatted = " ; ".join(
            f"{c.get('criterion_name')} ({int(round(float(c.get('weight', 0)) * 100))}%): {c.get('score_1_to_10')}/10"
            for c in rep.get("criteria_breakdown", [])
        )
        writer.writerow(
            {
                "application_id": r.get("application_id", ""),
                "submitted_at_utc": r.get("submitted_at_utc", ""),
                "processed_at_utc": r.get("processed_at_utc", ""),
                "candidate_name": r.get("candidate_name", ""),
                "candidate_email": r.get("candidate_email", ""),
                "candidate_phone": r.get("candidate_phone", ""),
                "project_key": r.get("project_key", ""),
                "project_name": r.get("project_name", ""),
                "profile_key": r.get("profile_key", ""),
                "role_title": r.get("role_title", ""),
                "status": r.get("status", ""),
                "archived": bool(r.get("archived", False)),
                "ocr_used": bool(r.get("ocr_used", False)),
                "weighted_score": r.get("weighted_score", ""),
                "raw_criteria_mean": rep.get("raw_criteria_mean", ""),
                "weighted_vs_raw_delta": rep.get("weighted_vs_raw_delta", ""),
                "criteria_scores_detail": crit_formatted,
                "overall_grounding_rate": rep.get("overall_grounding_rate", ""),
                "confidence_level": rep.get("confidence_level", ""),
                "recommended_next_step": rep.get("recommended_next_step", ""),
                "human_review_required": rep.get("human_review_required", True),
                "model_used": r.get("model_used", ""),
                "threshold_alerts": " | ".join(rep.get("threshold_alerts", [])),
                "top_strengths": " | ".join(rep.get("top_strengths", [])),
                "missing_skills_or_risks": " | ".join(rep.get("missing_skills_or_risks", [])),
                "objective_summary": rep.get("objective_summary", ""),
            }
        )
    return buf.getvalue().encode("utf-8-sig")


def ensure_dynamic_criteria_state() -> None:
    if "dynamic_criteria_rows" not in st.session_state:
        st.session_state["dynamic_criteria_rows"] = [
            {
                "id": uuid.uuid4().hex[:8],
                "name": "Analyse & Modélisation",
                "weight": 35.0,
                "desc": "Compétences analytiques, méthodes quantitatives et résolution de problèmes.",
            },
            {
                "id": uuid.uuid4().hex[:8],
                "name": "Données & Requêtage",
                "weight": 25.0,
                "desc": "SQL, préparation des données, structuration et fiabilité.",
            },
            {
                "id": uuid.uuid4().hex[:8],
                "name": "Outils & Technique",
                "weight": 20.0,
                "desc": "Maîtrise des outils logiciels, programmation et reproductibilité.",
            },
            {
                "id": uuid.uuid4().hex[:8],
                "name": "Restitution & Impact",
                "weight": 20.0,
                "desc": "Clarté des livrables, communication et impact décisionnel.",
            },
        ]


def render_side_by_side_comparator(role_key: str, ranked_list: list[tuple[int, dict]]) -> None:
    if len(ranked_list) < 2:
        return

    with st.expander("⚖️ Comparateur côte à côte (Top 2 / Top 3) pour préparer l'entretien", expanded=False):
        options_map: dict[str, tuple[int, dict]] = {}
        default_labels: list[str] = []
        for rank_num, rec in ranked_list:
            lbl = f"#{rank_num} — {rec.get('candidate_name', '')} ({rec.get('weighted_score')}/10)"
            options_map[lbl] = (rank_num, rec)
            if rank_num <= min(3, len(ranked_list)):
                default_labels.append(lbl)

        selected_labels = st.multiselect(
            "Sélectionnez 2 ou 3 candidats à comparer sur ce poste",
            options=list(options_map.keys()),
            default=default_labels[:3],
            max_selections=3,
            key=f"cmp_select_{role_key}",
        )

        if len(selected_labels) < 2:
            st.info("Sélectionnez au moins 2 candidats pour afficher la comparaison côte à côte.")
            return

        chosen = [options_map[lbl] for lbl in selected_labels]

        summary_cols = st.columns(len(chosen))
        for col_widget, (r_num, rec) in zip(summary_cols, chosen):
            rep = rec.get("report") or {}
            with col_widget:
                st.markdown(f"#### #{r_num} — {rec.get('candidate_name', '')}")
                st.metric(
                    "Score pondéré",
                    f"{rec.get('weighted_score')} / 10",
                    delta=f"{float(rep.get('weighted_vs_raw_delta') or 0.0):+.2f} vs brut",
                )
                st.write(f"**Moyenne brute :** {rep.get('raw_criteria_mean', '—')} / 10")
                st.write(f"**Confiance :** `{rep.get('confidence_level', 'MODÉRÉE')}`")
                st.write(f"**Ancrage preuves :** {int(round(float(rep.get('overall_grounding_rate') or 0) * 100))} %")
                st.write(f"**Recommandation :** `{rep.get('recommended_next_step', '—')}`")

        all_criteria_names: list[str] = []
        for _, rec in chosen:
            for c in (rec.get("report") or {}).get("criteria_breakdown", []):
                cname = str(c.get("criterion_name", ""))
                if cname and cname not in all_criteria_names:
                    all_criteria_names.append(cname)

        if all_criteria_names:
            matrix_rows: list[dict[str, object]] = []
            chart_records: list[dict[str, object]] = []
            for cname in all_criteria_names:
                row_dict: dict[str, object] = {"Critère": cname}
                for r_num, rec in chosen:
                    cand_label = f"#{r_num} {rec.get('candidate_name', '')}"
                    score_val = None
                    weight_pct = None
                    for c in (rec.get("report") or {}).get("criteria_breakdown", []):
                        if str(c.get("criterion_name", "")) == cname:
                            score_val = c.get("score_1_to_10")
                            weight_pct = int(round(float(c.get("weight", 0)) * 100))
                            break
                    row_dict[f"{cand_label} ({weight_pct or 0}%)"] = f"{score_val}/10" if score_val is not None else "—"
                    if score_val is not None:
                        chart_records.append(
                            {
                                "Critère": cname,
                                "Candidat": cand_label,
                                "Note (/10)": float(score_val),
                            }
                        )
                matrix_rows.append(row_dict)

            st.markdown("**Notes par critère (côte à côte)**")
            st.dataframe(matrix_rows, use_container_width=True, hide_index=True)

            if chart_records:
                df_chart = pd.DataFrame(chart_records)
                pivoted = df_chart.pivot(index="Critère", columns="Candidat", values="Note (/10)")
                st.markdown("**Profil comparatif des notes par critère (/10)**")
                st.bar_chart(pivoted, use_container_width=True)


def render_methodology_tab(
    profiles: dict[str, dict[str, object]],
    projects: dict[str, dict[str, str]],
) -> None:
    st.subheader("Méthodologie d'Évaluation, Calcul du Score & Classement (Ranking)")
    st.write(
        "Cette section documente la chaîne de traitement de bout en bout afin de garantir la **traçabilité**, "
        "la **reproductibilité** du calcul, la **validation stricte des fichiers**, la **concurrence sûre** et le **contrôle humain**."
    )

    st.markdown("### 1. Architecture méthodologique en 5 étapes")
    steps = [
        {
            "Étape": "1. Validation Stricte, Extraction & OCR",
            "Mécanisme": "Contrôle taille (≤ 5 Mo), extension (.pdf, .docx, .txt, .md) et signature réelle du fichier, puis extraction texte avec détection des scans et repli OCR optionnel.",
            "Garantie": "Bloque les fichiers corrompus, faux formats ou trop lourds avant traitement et signale tout scan/OCR.",
        },
        {
            "Étape": "2. Pré-traitement & Masquage PII",
            "Mécanisme": "Masquage des coordonnées directes (e-mails, téléphones) avant envoi au modèle et consigne stricte d'ignorer les attributs non liés aux compétences.",
            "Garantie": "Réduit l'exposition des données personnelles et limite l'ancrage sur des informations hors périmètre métier.",
        },
        {
            "Étape": "3. Évaluation Structurée & Ancrage des Preuves",
            "Mécanisme": "Appel LLM à faible température (temperature = 0.1) contraint par Pydantic, suivi d'une vérification d'ancrage lexical des preuves dans le CV.",
            "Garantie": "Distingue preuves ancrées et preuves à vérifier, calcule l'indice de confiance et lève des alertes de seuil.",
        },
        {
            "Étape": "4. Calcul Déterministe & Écart Pondéré vs Brut",
            "Mécanisme": "Calcul mathématique du score pondéré (somme des poids = 1.0), de la moyenne brute des critères et de l'écart (score pondéré − moyenne brute).",
            "Garantie": "Score final reproductible et transparence totale sur l'effet des pondérations du poste.",
        },
        {
            "Étape": "5. Ranking Déterministe, Concurrence, Rétention & Revue Humaine",
            "Mécanisme": "Tri par score pondéré décroissant puis horodatage de soumission croissant en cas d'égalité, verrouillage fichier + écriture atomique, archivage/purge et human_review_required = True.",
            "Garantie": "Départage équitable des ex-æquo, intégrité concurrentielle, minimisation des données et décision finale humaine.",
        },
    ]
    st.dataframe(steps, use_container_width=True, hide_index=True)

    st.markdown("### 2. Formules de calcul, écart pondéré vs brut & ex-æquo")
    st.markdown("#### A. Normalisation des pondérations d'un poste")
    st.latex(r"w_i = \frac{\max(0,\, p_i)}{\sum_{j=1}^{k} \max(0,\, p_j)}, \qquad \sum_{i=1}^{k} w_i = 1")

    st.markdown("#### B. Score global pondéré, moyenne brute & écart")
    st.latex(
        r"S_{\text{pondéré}} = \operatorname{round}_{2}\!\left(\sum_{i=1}^{k} w_i \cdot s_i\right), \qquad "
        r"\bar{s}_{\text{brut}} = \operatorname{round}_{2}\!\left(\frac{1}{k}\sum_{i=1}^{k} s_i\right), \qquad "
        r"\Delta = \operatorname{round}_{2}\!\left(S_{\text{pondéré}} - \bar{s}_{\text{brut}}\right)"
    )

    st.markdown("#### C. Règle de classement (Ranking) et gestion des ex-æquo")
    st.write(
        "Pour un poste donné, les candidatures actives notées sont classées de `#1` (meilleur score) au dernier classé "
        "selon la clé d'ordre déterministe suivante : **(1) `score pondéré` décroissant**, **(2) `horodatage de soumission` "
        "croissant** (en cas d'égalité stricte de score, la candidature soumise plus tôt est priorisée), puis **(3) `référence`**. "
        "Les dossiers `EN_ATTENTE` ou `ARCHIVEE` restent séparés."
    )

    st.markdown("### 3. Projets et pondérations actives par poste")
    role_summary_rows = []
    for key, prof in profiles.items():
        w_list = [f"{int(round(float(w) * 100))}%" for w in prof.get("weights", [])]
        pkey = str(prof.get("project_key", ""))
        pname = str(prof.get("project_name") or projects.get(pkey, {}).get("name") or "—")
        role_summary_rows.append(
            {
                "Projet": pname,
                "Clé poste": key,
                "Poste": prof.get("title", key),
                "Département": prof.get("department", "—"),
                "Nombre de critères": len(prof.get("weights", [])),
                "Répartition des poids": " / ".join(w_list),
            }
        )
    st.dataframe(role_summary_rows, use_container_width=True, hide_index=True)

    st.markdown("### 4. Validation fichiers, confiance, concurrence & rétention")
    st.markdown(
        f"""
- **Validation stricte des fichiers** : taille maximale de **{round(MAX_CV_SIZE_BYTES / (1024 * 1024), 2)} Mo**, extensions `.pdf`, `.docx`, `.txt`, `.md` et contrôle de signature/structure réelle (`%PDF-`, archive OOXML `.docx`, UTF-8 sans octets nuls).
- **Indice de confiance & alertes** : évalue la solidité factuelle selon la longueur du CV, l'absence de scan OCR et l'ancrage des preuves ; signale les cas limites (`< 150` mots, OCR, ancrage `< 65 %`, `|Δ| >= 1.0`, score `< 5.0/10`).
- **Concurrence & rétention** : verrouillage fichier (`resource_lock`) + écriture atomique, ainsi qu'archivage ou suppression définitive (CV brut + fiche + logs d'audit) avec trace dans `logs/retention_audit.jsonl`.
        """
    )

    st.markdown("### 5. Cadres de référence professionnels & normatifs")
    st.markdown(
        """
- **NIST AI Risk Management Framework (AI RMF 1.0)** : gouvernance, cartographie des risques, traçabilité et supervision humaine.
- **ISO/IEC 42001** : système de management de l'IA, documentation méthodologique et auditabilité.
- **RGPD (Minimisation, limitation de conservation, transparence & intervention humaine)** : archivage ou suppression effective et garantie d'une revue humaine.
- **Sélection structurée RH (Rubrics & entretiens structurés)** : critères prédéfinis, échelles ancrées et questions ciblées.
        """
    )


apply_pro_theme_and_fixed_topbar()
_init_admin_auth_state()
projects_all = get_all_projects()
job_profiles = get_all_job_profiles()

if "cv_uploader_nonce" not in st.session_state:
    st.session_state["cv_uploader_nonce"] = 0
if "confirm_purge_app_id" not in st.session_state:
    st.session_state["confirm_purge_app_id"] = None

with st.sidebar:
    render_sidebar_profile_header()
    st.caption("Plateforme de dépôt de CV & pré-sélection automatisée avec revue humaine.")
    st.divider()
    st.caption("NAVIGATION")
    espace = st.radio(
        "Espace actif",
        ["👤 Espace Candidat", "🛡️ Espace Administrateur"],
        index=0,
        label_visibility="collapsed",
    )
    if espace == "🛡️ Espace Administrateur" and _is_admin_authenticated():
        if st.button("🔒 Verrouiller la session admin", use_container_width=True):
            _logout_admin()
            st.rerun()

    st.divider()
    auto_process_on_upload = st.toggle(
        "Traitement auto dès le dépôt",
        value=True,
        help="Si activé, l'analyse IA se lance immédiatement après l'envoi du CV ; sinon le CV est mis en file d'attente pour l'administrateur.",
    )
    active_apps = list_applications(include_archived=False)
    archived_apps = [a for a in list_applications(include_archived=True) if a.get("archived")]
    pending_count = sum(1 for a in active_apps if a.get("status") != "ANALYSE_TERMINEE")
    st.metric("Projets actifs", len(projects_all))
    st.metric("Postes actifs", len(job_profiles))
    st.metric("Candidatures actives", len(active_apps))
    st.metric("Dossiers archivés", len(archived_apps))
    st.metric("En attente d'analyse", pending_count)


# ==============================================================================
# ESPACE CANDIDAT : PARCOURS ÉPURÉ (PROJET/POSTE -> CV -> CONFIRMATION)
# ==============================================================================
if espace == "👤 Espace Candidat":
    st.header("Portail Candidat — Dépôt de Candidature")
    st.caption(
        f"Formats acceptés : PDF, DOCX, TXT, MD • Taille max : {round(MAX_CV_SIZE_BYTES / (1024 * 1024), 2)} Mo • "
        "Retrait ou remplacement possible avant et juste après envoi."
    )

    last_sub = st.session_state.get("last_submitted_application")
    if last_sub:
        with st.container(border=True):
            st.success(
                f"✅ Candidature confirmée — Référence : **`{last_sub['application_id']}`** | "
                f"CV : **`{last_sub['cv_filename']}`** | Poste : *{last_sub['role_title']}*"
            )
            if last_sub.get("extraction_warning"):
                st.warning(f"Note d'extraction : {last_sub['extraction_warning']}")
            c_btn1, c_btn2 = st.columns([2, 2])
            with c_btn1:
                if st.button("🗑️ Supprimer ce CV / Annuler l'envoi", use_container_width=True):
                    delete_application_completely(
                        last_sub["application_id"],
                        reason="Retrait volontaire par le candidat après soumission",
                    )
                    st.session_state["last_submitted_application"] = None
                    st.session_state["cv_uploader_nonce"] += 1
                    st.rerun()
            with c_btn2:
                if st.button("🔄 Remplacer par un autre CV", type="secondary", use_container_width=True):
                    delete_application_completely(
                        last_sub["application_id"],
                        reason="Remplacement de CV par le candidat",
                    )
                    st.session_state["last_submitted_application"] = None
                    st.session_state["cv_uploader_nonce"] += 1
                    st.rerun()

    proj_options = list(projects_all.keys())
    col_p1, col_p2 = st.columns(2)
    with col_p1:
        cand_project_key = st.selectbox(
            "1. Projet *",
            options=proj_options,
            format_func=lambda k: str(projects_all[k]["name"]),
            key="cand_project_select",
        )
    with col_p2:
        roles_for_proj = [k for k, v in job_profiles.items() if str(v.get("project_key")) == cand_project_key]
        if not roles_for_proj:
            roles_for_proj = list(job_profiles.keys())
        selected_profile_key = st.selectbox(
            "2. Poste visé *",
            options=roles_for_proj,
            format_func=lambda k: str(job_profiles[k]["title"]),
            key="cand_profile_select",
        )

    profile_info = job_profiles[selected_profile_key]
    st.caption(f"**{profile_info['department']}** — {profile_info['description']}")

    col_id1, col_id2 = st.columns(2)
    with col_id1:
        candidate_name = st.text_input(
            "Nom complet *",
            placeholder="Ex. Aminata Traoré",
            key="cand_name_input",
        )
        candidate_email = st.text_input(
            "Adresse email *",
            placeholder="aminata.exemple@domaine.com",
            key="cand_email_input",
        )
    with col_id2:
        candidate_phone = st.text_input(
            "Téléphone (optionnel)",
            placeholder="+226 70 00 00 00",
            key="cand_phone_input",
        )
        st.write("")

    uploader_key = f"candidate_cv_uploader_{st.session_state['cv_uploader_nonce']}"
    up_col, rm_col = st.columns([4.5, 1.5])
    with up_col:
        uploaded_file = st.file_uploader(
            "3. Charger votre CV *",
            type=["pdf", "docx", "txt", "md"],
            help=f"Formats acceptés : PDF, DOCX, TXT, MD (max {round(MAX_CV_SIZE_BYTES / (1024 * 1024), 2)} Mo).",
            key=uploader_key,
        )
    with rm_col:
        st.write("")
        st.write("")
        if uploaded_file is not None:
            if st.button("🗑️ Retirer le CV", use_container_width=True, key="remove_loaded_cv_btn"):
                st.session_state["cv_uploader_nonce"] += 1
                st.rerun()

    if uploaded_file is not None:
        size_kb = round(len(uploaded_file.getvalue()) / 1024, 1)
        st.caption(
            f"Fichier chargé : **`{uploaded_file.name}`** ({size_kb} Ko) — cliquez sur **Retirer le CV** pour en charger un autre."
        )

    consent_ok = st.checkbox(
        "J'accepte l'analyse de mon CV dans le cadre de ce recrutement (masquage des coordonnées directes "
        "lors de l'évaluation et revue finale par un recruteur humain).",
        value=False,
        key="cand_consent_checkbox",
    )

    if st.button("Soumettre ma candidature", type="primary", use_container_width=True, key="submit_cand_btn"):
        if not candidate_name.strip() or not candidate_email.strip():
            st.error("Veuillez renseigner votre nom complet et votre adresse email.")
        elif uploaded_file is None:
            st.error("Veuillez charger un fichier CV avant de soumettre.")
        elif not consent_ok:
            st.error("Veuillez cocher la case de consentement pour soumettre votre candidature.")
        else:
            try:
                raw_bytes = uploaded_file.getvalue()
                ext_meta = extract_cv_text_with_meta(uploaded_file.name, raw_bytes)
                cv_text = str(ext_meta["text"])

                app_id = f"APP-{uuid.uuid4().hex[:8].upper()}"
                cv_storage_path = APPS_DIR / f"{app_id}_{uploaded_file.name}"
                with resource_lock(f"app_{app_id}"):
                    atomic_write_bytes(cv_storage_path, raw_bytes)

                p_info = job_profiles[selected_profile_key]
                record = {
                    "application_id": app_id,
                    "submitted_at_utc": datetime.now(timezone.utc).isoformat(),
                    "candidate_name": candidate_name.strip(),
                    "candidate_email": candidate_email.strip(),
                    "candidate_phone": candidate_phone.strip(),
                    "project_key": str(p_info.get("project_key") or cand_project_key),
                    "project_name": str(p_info.get("project_name") or projects_all[cand_project_key]["name"]),
                    "profile_key": selected_profile_key,
                    "role_title": str(p_info["title"]),
                    "cv_filename": uploaded_file.name,
                    "cv_file_path": str(cv_storage_path),
                    "cv_text": cv_text,
                    "detected_mime": ext_meta.get("detected_mime", ""),
                    "scanned_pdf_detected": bool(ext_meta.get("scanned_pdf_detected", False)),
                    "ocr_used": bool(ext_meta.get("ocr_used", False)),
                    "extraction_warning": ext_meta.get("extraction_warning"),
                    "status": "EN_ATTENTE",
                    "archived": False,
                    "weighted_score": None,
                    "report": None,
                }
                save_application(record)

                if auto_process_on_upload:
                    with st.spinner("Traitement automatique du CV en cours..."):
                        record = process_application(record)

                st.session_state["last_submitted_application"] = {
                    "application_id": app_id,
                    "cv_filename": uploaded_file.name,
                    "role_title": str(p_info["title"]),
                    "extraction_warning": ext_meta.get("extraction_warning"),
                }
                st.rerun()
            except Exception as exc:
                st.error(f"Erreur lors du traitement du CV : {exc}")


# ==============================================================================
# ESPACE ADMINISTRATEUR : CODE SECRET -> SYNTHÈSE, CLASSEMENT, RÉTENTION & MÉTHODO
# ==============================================================================
else:
    if render_admin_gate():
        st.header("Espace Administrateur — Pilotage, Classement & Méthodologie")

        tab_apps, tab_roles, tab_methodo = st.tabs(
            [
                "🏆 Classement par Poste & Candidatures",
                "➕ Projets, Postes & Critères Dynamiques",
                "📚 Méthodologie, Scoring & Ranking",
            ]
        )

        with tab_apps:
            all_apps = list_applications(include_archived=True)
            if not all_apps:
                st.info("Aucune candidature enregistrée pour le moment. Passe sur l'Espace Candidat pour déposer un CV.")
            else:
                col_f0, col_f1, col_f2, col_action = st.columns([2, 2, 1.6, 2])
                with col_f0:
                    project_filter = st.selectbox(
                        "Filtrer par projet",
                        options=["ALL"] + list(projects_all.keys()),
                        format_func=lambda k: "Tous les projets" if k == "ALL" else str(projects_all[k]["name"]),
                    )
                with col_f1:
                    eligible_profiles = [
                        k
                        for k, v in job_profiles.items()
                        if project_filter == "ALL" or str(v.get("project_key")) == project_filter
                    ]
                    role_filter = st.selectbox(
                        "Filtrer par poste",
                        options=["ALL"] + eligible_profiles,
                        format_func=lambda k: "Tous les postes" if k == "ALL" else str(job_profiles[k]["title"]),
                    )
                with col_f2:
                    status_filter = st.selectbox(
                        "Périmètre / Statut",
                        options=["ACTIVES_ALL", "EN_ATTENTE", "ANALYSE_TERMINEE", "ARCHIVEE", "TOUTES_AVEC_ARCHIVES"],
                        format_func=lambda s: {
                            "ACTIVES_ALL": "Actives (hors archives)",
                            "EN_ATTENTE": "En attente d'analyse",
                            "ANALYSE_TERMINEE": "Analyse terminée",
                            "ARCHIVEE": "Archivées uniquement",
                            "TOUTES_AVEC_ARCHIVES": "Toutes (actives + archivées)",
                        }[s],
                    )
                with col_action:
                    st.write("")
                    run_batch = st.button("⚡ Traiter tous les CV en attente", type="primary", use_container_width=True)

                search_query = st.text_input(
                    "🔍 Rechercher un candidat (nom ou référence APP-...)",
                    placeholder="Ex. Aminata ou APP-1A2B3C4D",
                    key="admin_search_query",
                ).strip().lower()

                if run_batch:
                    pending = [
                        a
                        for a in list_applications(include_archived=False)
                        if a.get("status") != "ANALYSE_TERMINEE"
                    ]
                    if not pending:
                        st.toast("Tous les CV actifs sont déjà analysés.")
                    else:
                        progress = st.progress(0, text="Démarrage du traitement automatique...")
                        for idx, item in enumerate(pending, start=1):
                            try:
                                process_application(item)
                            except Exception as exc:
                                st.warning(f"Échec sur {item['application_id']} : {exc}")
                            progress.progress(idx / len(pending), text=f"Traitement {idx}/{len(pending)} terminé...")
                        st.success("Traitement automatique terminé !")
                        st.rerun()

                def _matches_status(rec: dict, s_filter: str) -> bool:
                    is_arch = bool(rec.get("archived"))
                    st_val = str(rec.get("status") or "")
                    if s_filter == "ACTIVES_ALL":
                        return not is_arch
                    if s_filter == "ARCHIVEE":
                        return is_arch
                    if s_filter == "TOUTES_AVEC_ARCHIVES":
                        return True
                    return (not is_arch) and (st_val == s_filter)

                def _matches_search(rec: dict, q: str) -> bool:
                    if not q:
                        return True
                    haystack = f"{rec.get('candidate_name', '')} {rec.get('application_id', '')}".lower()
                    return q in haystack

                filtered = [
                    a
                    for a in list_applications(include_archived=True)
                    if (
                        project_filter == "ALL"
                        or str(
                            a.get("project_key")
                            or job_profiles.get(a.get("profile_key", ""), {}).get("project_key", "")
                        )
                        == project_filter
                    )
                    and (role_filter == "ALL" or a.get("profile_key") == role_filter)
                    and _matches_status(a, status_filter)
                    and _matches_search(a, search_query)
                ]

                role_keys_to_show = eligible_profiles if role_filter == "ALL" else [role_filter]
                extra_keys = [
                    r.get("profile_key")
                    for r in filtered
                    if r.get("profile_key") and r.get("profile_key") not in role_keys_to_show
                ]
                for ek in dict.fromkeys(extra_keys):
                    role_keys_to_show.append(ek)

                summary_rows = build_role_summary_rows(role_keys_to_show, filtered, job_profiles)
                if summary_rows:
                    st.markdown("### 📊 Vue synthétique par poste")
                    st.dataframe(summary_rows, use_container_width=True, hide_index=True)

                exp_col1, exp_col2, _ = st.columns([1.5, 1.5, 4])
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                with exp_col1:
                    st.download_button(
                        label="⬇️ Export CSV",
                        data=build_csv_export(filtered),
                        file_name=f"candidatures_classees_{stamp}.csv",
                        mime="text/csv",
                        use_container_width=True,
                    )
                with exp_col2:
                    st.download_button(
                        label="⬇️ Export JSON",
                        data=json.dumps(build_clean_json_export(filtered), ensure_ascii=False, indent=2).encode("utf-8"),
                        file_name=f"candidatures_classees_{stamp}.json",
                        mime="application/json",
                        use_container_width=True,
                    )

                purge_target = st.session_state.get("confirm_purge_app_id")
                if purge_target:
                    with st.container(border=True):
                        st.warning(
                            f"⚠️ **Confirmation de suppression définitive (`{purge_target}`)** : "
                            "cette action supprime le CV brut, la fiche candidature et les logs d'audit associés."
                        )
                        p_yes, p_no, _ = st.columns([1.8, 1.5, 3])
                        with p_yes:
                            if st.button("✅ Confirmer la suppression", type="primary", use_container_width=True):
                                res = delete_application_completely(
                                    str(purge_target),
                                    reason="Purge complète confirmée par l'administrateur",
                                )
                                st.session_state["confirm_purge_app_id"] = None
                                st.success(
                                    f"Dossier `{purge_target}` supprimé ({res['deleted_artifacts_count']} fichier(s) retiré(s))."
                                )
                                st.rerun()
                        with p_no:
                            if st.button("Annuler", use_container_width=True):
                                st.session_state["confirm_purge_app_id"] = None
                                st.rerun()

                any_shown = False
                for rkey in role_keys_to_show:
                    r_records = [r for r in filtered if r.get("profile_key") == rkey]
                    if not r_records:
                        continue
                    any_shown = True
                    prof_meta = job_profiles.get(rkey, {})
                    role_title = str(prof_meta.get("title") or r_records[0].get("role_title") or rkey)
                    proj_label = str(
                        prof_meta.get("project_name")
                        or r_records[0].get("project_name")
                        or "Projet non précisé"
                    )

                    ranked_list, pending_list = rank_role_applications(r_records)
                    archived_role_list = [r for r in r_records if r.get("archived")]

                    st.divider()
                    st.subheader(
                        f"📌 {role_title} ({proj_label}) — {len(ranked_list)} classé(s) / "
                        f"{len(ranked_list) + len(pending_list)} actif(s)"
                        + (f" • {len(archived_role_list)} archivé(s)" if archived_role_list else "")
                    )
                    st.caption(
                        "Règle d'égalité (ex-æquo) : score pondéré décroissant, puis horodatage de soumission croissant "
                        "(candidature la plus ancienne prioritaire à score égal), puis référence."
                    )

                    if ranked_list:
                        render_side_by_side_comparator(str(rkey), ranked_list)

                        leaderboard_rows = []
                        for rank_num, rec in ranked_list:
                            rep = rec.get("report") or {}
                            leaderboard_rows.append(
                                {
                                    "Rang": f"#{rank_num}",
                                    "Candidat": rec.get("candidate_name", ""),
                                    "Score pondéré": rec.get("weighted_score"),
                                    "Moy. brute": rep.get("raw_criteria_mean", "—"),
                                    "Écart (P-B)": f"{float(rep.get('weighted_vs_raw_delta') or 0.0):+.2f}",
                                    "Confiance": rep.get("confidence_level", "MODÉRÉE"),
                                    "Ancrage": f"{int(round(float(rep.get('overall_grounding_rate') or 0.0) * 100))}%",
                                    "Recommandation": rep.get("recommended_next_step", "—"),
                                    "Référence": rec.get("application_id", ""),
                                }
                            )
                        st.dataframe(leaderboard_rows, use_container_width=True, hide_index=True)

                        for rank_num, app_item in ranked_list:
                            rep = app_item.get("report") or {}
                            rec_step = rep.get("recommended_next_step", "—")
                            conf_lbl = rep.get("confidence_level", "MODÉRÉE")
                            medal = "🥇 " if rank_num == 1 else ("🥈 " if rank_num == 2 else ("🥉 " if rank_num == 3 else ""))
                            header_label = (
                                f"{medal}**#{rank_num}** — **{app_item['weighted_score']} / 10** | "
                                f"{app_item['candidate_name']} ({app_item['application_id']}) | "
                                f"Confiance : `{conf_lbl}` | `{rec_step}`"
                            )
                            with st.expander(header_label, expanded=(rank_num == 1)):
                                c_left, c_right = st.columns([1, 2])
                                with c_left:
                                    st.write(f"**Rang sur le poste :** #{rank_num} / {len(ranked_list)}")
                                    st.write(f"**Projet :** {proj_label}")
                                    st.write(f"**Email :** {app_item['candidate_email']}")
                                    if app_item.get("candidate_phone"):
                                        st.write(f"**Téléphone :** {app_item['candidate_phone']}")
                                    st.write(f"**Fichier CV :** `{app_item['cv_filename']}`")
                                    if app_item.get("processed_at_utc"):
                                        st.write(f"**Analysé le (UTC) :** `{str(app_item['processed_at_utc'])[:19]}`")
                                    if app_item.get("ocr_used"):
                                        st.caption("🔍 Repli OCR utilisé lors de l'extraction du CV.")
                                    st.write(
                                        f"**Score pondéré :** {app_item['weighted_score']}/10 • "
                                        f"**Moy. brute :** {rep.get('raw_criteria_mean', '—')}/10 • "
                                        f"**Écart :** {float(rep.get('weighted_vs_raw_delta') or 0.0):+.2f}"
                                    )
                                    st.write(f"**Confiance :** `{conf_lbl}` — *{rep.get('confidence_rationale', '')}*")

                                    if st.button(
                                        f"Relancer l'analyse ({app_item['application_id']})",
                                        key=f"run_{app_item['application_id']}",
                                    ):
                                        with st.spinner("Analyse en cours..."):
                                            process_application(app_item)
                                        st.rerun()

                                    act_c1, act_c2 = st.columns(2)
                                    with act_c1:
                                        if st.button(
                                            "📦 Archiver",
                                            key=f"arch_{app_item['application_id']}",
                                            use_container_width=True,
                                        ):
                                            archive_application_record(app_item["application_id"])
                                            st.rerun()
                                    with act_c2:
                                        if st.button(
                                            "🗑️ Supprimer",
                                            key=f"purg_{app_item['application_id']}",
                                            use_container_width=True,
                                        ):
                                            st.session_state["confirm_purge_app_id"] = app_item["application_id"]
                                            st.rerun()

                                with c_right:
                                    for alert_msg in rep.get("threshold_alerts", []):
                                        st.warning(f"⚠️ {alert_msg}")

                                    st.markdown("**Synthèse objective**")
                                    st.write(rep.get("objective_summary", ""))
                                    st.markdown(f"**Revue humaine obligatoire :** `{rep.get('human_review_required', True)}`")

                                    st.markdown("**Détail par critère & vérification des preuves**")
                                    for crit in rep.get("criteria_breakdown", []):
                                        w_pct = int(round(float(crit.get("weight", 0)) * 100))
                                        g_rate = int(round(float(crit.get("grounding_rate", 1.0)) * 100))
                                        st.write(
                                            f"- **{crit['criterion_name']}** ({w_pct}%) : **{crit['score_1_to_10']}/10** "
                                            f"*(ancrage preuves : {g_rate}%)*"
                                        )
                                        if crit.get("grounded_evidence"):
                                            st.caption("  Preuves vérifiées dans le CV : " + " ; ".join(crit["grounded_evidence"]))
                                        if crit.get("ungrounded_evidence"):
                                            st.caption(
                                                "  Preuves à vérifier directement sur le CV : "
                                                + " ; ".join(crit["ungrounded_evidence"])
                                            )

                                    if rep.get("top_strengths"):
                                        st.markdown("**Points forts :** " + " • ".join(rep["top_strengths"]))
                                    if rep.get("missing_skills_or_risks"):
                                        st.markdown(
                                            "**Points de vigilance / manques :** " + " • ".join(rep["missing_skills_or_risks"])
                                        )

                                    if rep.get("tailored_interview_questions"):
                                        st.markdown("**Questions d'entretien suggérées**")
                                        for q in rep["tailored_interview_questions"]:
                                            st.write(f"  1. {q}")

                    if pending_list:
                        st.caption(f"En attente d'analyse sur ce poste ({len(pending_list)}) :")
                        for p_item in pending_list:
                            pc1, pc2, pc3 = st.columns([4, 1, 1])
                            with pc1:
                                st.write(
                                    f"- **{p_item['application_id']}** — {p_item['candidate_name']} (`{p_item['cv_filename']}`)"
                                )
                            with pc2:
                                if st.button("📦 Archiver", key=f"arch_p_{p_item['application_id']}"):
                                    archive_application_record(p_item["application_id"])
                                    st.rerun()
                            with pc3:
                                if st.button("🗑️ Supprimer", key=f"purg_p_{p_item['application_id']}"):
                                    st.session_state["confirm_purge_app_id"] = p_item["application_id"]
                                    st.rerun()

                    if archived_role_list:
                        st.markdown("**Dossiers archivés sur ce poste :**")
                        for arch_item in archived_role_list:
                            ac1, ac2, ac3 = st.columns([4, 1.2, 1.2])
                            with ac1:
                                sc_lbl = (
                                    f"{arch_item['weighted_score']}/10"
                                    if arch_item.get("weighted_score") is not None
                                    else "Non scoré"
                                )
                                st.write(
                                    f"- `{arch_item['application_id']}` — **{arch_item['candidate_name']}** "
                                    f"(Score : {sc_lbl} • Archivé le {str(arch_item.get('archived_at_utc', ''))[:10]})"
                                )
                            with ac2:
                                if st.button("♻️ Restaurer", key=f"unarch_{arch_item['application_id']}"):
                                    unarchive_application_record(arch_item["application_id"])
                                    st.rerun()
                            with ac3:
                                if st.button("🗑️ Purger", key=f"purg_a_{arch_item['application_id']}"):
                                    st.session_state["confirm_purge_app_id"] = arch_item["application_id"]
                                    st.rerun()

                if not any_shown:
                    st.info("Aucune candidature ne correspond aux filtres sélectionnés.")

        with tab_roles:
            ensure_dynamic_criteria_state()

            st.subheader("1. Créer un nouveau projet")
            with st.form("create_project_form", clear_on_submit=True):
                p_c1, p_c2, p_c3 = st.columns([2.2, 1.3, 2.5])
                with p_c1:
                    proj_name = st.text_input("Nom du projet *", placeholder="Ex. Transformation Digitale Santé")
                with p_c2:
                    proj_code = st.text_input("Code projet", placeholder="Ex. PRJ-SANTE-2026")
                with p_c3:
                    proj_desc = st.text_input("Description courte", placeholder="Ex. Campagne de recrutement data & SI.")
                proj_submit = st.form_submit_button("➕ Enregistrer le projet", type="secondary")

            if proj_submit:
                if not proj_name.strip():
                    st.error("Veuillez saisir un nom de projet.")
                else:
                    pkey = slugify_key(proj_name)
                    save_project(pkey, proj_name, proj_code, proj_desc)
                    st.success(f"Projet **{proj_name.strip()}** ajouté !")
                    st.rerun()

            st.divider()

            st.subheader("2. Créer un nouveau poste et définir ses critères dynamiques")
            st.caption("Ajoutez ou supprimez autant de critères que nécessaire. Les poids sont normalisés automatiquement à 100 %.")

            proj_keys = list(projects_all.keys())
            r_col1, r_col2, r_col3 = st.columns(3)
            with r_col1:
                new_title = st.text_input("Intitulé du poste *", placeholder="Ex. Ingénieur BI & Data", key="role_title_input")
            with r_col2:
                selected_project_key = st.selectbox(
                    "Projet rattaché *",
                    options=proj_keys,
                    format_func=lambda k: str(projects_all[k]["name"]),
                    key="role_project_select",
                )
            with r_col3:
                new_dept = st.text_input("Département", placeholder="Ex. Direction Data & SI", key="role_dept_input")

            new_desc = st.text_area(
                "Description courte du poste",
                placeholder="Ex. Conception de tableaux de bord décisionnels, SQL et fiabilisation des données.",
                key="role_desc_input",
            )

            st.markdown("#### Critères d'évaluation (dynamiques — minimum 2 critères)")

            btn_add_col, btn_reset_col, _ = st.columns([1.8, 1.8, 4])
            with btn_add_col:
                if st.button("➕ Ajouter un critère", use_container_width=True):
                    st.session_state["dynamic_criteria_rows"].append(
                        {
                            "id": uuid.uuid4().hex[:8],
                            "name": f"Critère {len(st.session_state['dynamic_criteria_rows']) + 1}",
                            "weight": 15.0,
                            "desc": "Compétences et preuves attendues sur ce critère.",
                        }
                    )
                    st.rerun()
            with btn_reset_col:
                if st.button("↺ Réinitialiser la grille", use_container_width=True):
                    del st.session_state["dynamic_criteria_rows"]
                    ensure_dynamic_criteria_state()
                    st.rerun()

            criteria_inputs: list[tuple[str, float, str]] = []
            row_to_remove: str | None = None

            for idx, row in enumerate(st.session_state["dynamic_criteria_rows"], start=1):
                rid = row["id"]
                c1, c2, c3, c_del = st.columns([2.3, 1.2, 3.2, 0.6])
                with c1:
                    cname = st.text_input(
                        f"Critère {idx}",
                        value=row.get("name", ""),
                        key=f"dyn_name_{rid}",
                    )
                with c2:
                    cweight = st.number_input(
                        f"Poids (%) {idx}",
                        min_value=0.0,
                        max_value=100.0,
                        value=float(row.get("weight", 10.0)),
                        step=5.0,
                        key=f"dyn_weight_{rid}",
                    )
                with c3:
                    cdesc = st.text_input(
                        f"Attentes critère {idx}",
                        value=row.get("desc", ""),
                        key=f"dyn_desc_{rid}",
                    )
                with c_del:
                    st.write("")
                    st.write("")
                    if len(st.session_state["dynamic_criteria_rows"]) > 2 and st.button(
                        "🗑️", key=f"dyn_del_{rid}", help="Supprimer ce critère"
                    ):
                        row_to_remove = rid

                row["name"] = cname
                row["weight"] = cweight
                row["desc"] = cdesc

                if cname.strip() and cweight > 0:
                    criteria_inputs.append((cname.strip(), float(cweight), cdesc.strip()))

            if row_to_remove is not None:
                st.session_state["dynamic_criteria_rows"] = [
                    r for r in st.session_state["dynamic_criteria_rows"] if r["id"] != row_to_remove
                ]
                st.rerun()

            if st.button("💾 Enregistrer le poste", type="primary", use_container_width=True):
                if not new_title.strip():
                    st.error("Veuillez saisir un intitulé de poste.")
                elif len(criteria_inputs) < 2:
                    st.error("Veuillez renseigner au moins 2 critères actifs avec un poids supérieur à 0 %.")
                else:
                    try:
                        pkey = slugify_key(new_title)
                        save_custom_job_profile(
                            profile_key=pkey,
                            title=new_title,
                            department=new_dept,
                            description=new_desc,
                            criteria_with_weights=criteria_inputs,
                            project_key=selected_project_key,
                            project_name=str(projects_all[selected_project_key]["name"]),
                        )
                        st.success(
                            f"Poste **{new_title.strip()}** enregistré dans le projet "
                            f"**{projects_all[selected_project_key]['name']}** !"
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Erreur lors de l'enregistrement du poste : {exc}")

            st.divider()
            st.subheader("3. Projets et postes actuellement configurés")
            for pkey, pinfo in get_all_projects().items():
                st.markdown(f"**📁 {pinfo['name']}** (`{pinfo.get('code', pkey)}`) — *{pinfo.get('description', '')}*")
                linked = [
                    (k, v) for k, v in get_all_job_profiles().items() if str(v.get("project_key")) == pkey
                ]
                if not linked:
                    st.caption("  Aucun poste rattaché pour l'instant.")
                else:
                    for k, prof in linked:
                        w_list = [f"{int(round(float(w) * 100))}%" for w in prof.get("weights", [])]
                        st.write(
                            f"  - **{prof['title']}** (`{k}`) — Département : *{prof['department']}* — "
                            f"{len(w_list)} critères : `{' / '.join(w_list)}`"
                        )

        with tab_methodo:
            render_methodology_tab(job_profiles, projects_all)