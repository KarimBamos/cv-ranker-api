import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from docx import Document
from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import ServerError
from pydantic import BaseModel, Field, conint
from pypdf import PdfReader

load_dotenv()


class CriterionEvaluation(BaseModel):
    criterion_name: str = Field(..., description="Nom du critère évalué")
    weight: float = Field(..., description="Poids du critère entre 0 et 1")
    score_1_to_10: conint(ge=1, le=10) = Field(..., description="Note objective de 1 à 10")
    evidence_found: list[str] = Field(
        default_factory=list,
        description="Éléments concrets trouvés dans le CV (sans extrapolation)"
    )
    gaps: list[str] = Field(
        default_factory=list,
        description="Compétences ou preuves manquantes par rapport au poste visé"
    )


class CandidateScreeningReport(BaseModel):
    role_evaluated: str
    data_science_score: conint(ge=1, le=10)
    data_engineering_score: conint(ge=1, le=10)
    criteria_breakdown: list[CriterionEvaluation]
    top_strengths: list[str] = Field(..., max_length=5)
    missing_skills_or_risks: list[str] = Field(..., max_length=5)
    tailored_interview_questions: list[str] = Field(..., min_length=3, max_length=5)
    objective_summary: str = Field(..., description="Synthèse factuelle en 3-4 phrases maximum")
    recommended_next_step: Literal["TOP_INTERVIEW", "REVIEW_MANUALLY", "NOT_MATCHING"]
    human_review_required: bool = Field(default=True)


SCORECARDS: dict[str, tuple[str, list[float], str]] = {
    "data_scientist_stats": (
        "Data Scientist / Statisticien & Économètre",
        [0.35, 0.25, 0.20, 0.15, 0.05],
        """
POSTE VISÉ : Data Scientist / Statisticien & Économètre (accent sur l'analyse quantitative,
la modélisation et l'aide à la décision, avec montée en puissance progressive sur l'ingénierie).

ÉVALUE CES 5 CRITÈRES (note de 1 à 10 chacun) :
1. Statistique, Économétrie & Modélisation (poids 35%) : modèles statistiques/économétriques/ML,
   validation, choix des variables/métriques, rigueur méthodologique.
2. Traitement, Nettoyage & Bases de Données (poids 25%) : préparation de données, SQL/NoSQL,
   automatisation de traitements, qualité des données.
3. Programmation & Outils Analytiques (poids 20%) : Python, R, Stata, SPSS, clarté et reproductibilité du code.
4. Restitution, Synthèse & Impact Décisionnel (poids 15%) : capacité à produire des analyses exploitables,
   rapports/visualisations et recommandations claires.
5. Ingénierie Logicielle, Cloud & MLOps (poids 5%) : Git, Docker, APIs, déploiement, cloud (évalué avec indulgence
   sur ce profil, plutôt comme un levier d'évolution).
""",
    ),
    "hybrid_ds_de": (
        "Data Scientist & Data Engineer (Hybride / Production)",
        [0.30, 0.30, 0.20, 0.10, 0.10],
        """
POSTE VISÉ : Data Scientist & Data Engineer (profil hybride / full-stack data).

ÉVALUE CES 5 CRITÈRES (note de 1 à 10 chacun) :
1. Data Engineering & Pipelines (poids 30%) : ETL/ELT, orchestration, SQL avancé, modélisation data.
2. Machine Learning & Data Science (poids 30%) : cadrage, feature engineering, modélisation, évaluation, drift.
3. Génie Logiciel, Python & MLOps (poids 20%) : Python, tests, Git, Docker, CI/CD, APIs, mise en production.
4. Cloud, Scalabilité & Sécurité Data (poids 10%) : cloud, performance/coûts, gouvernance, sécurité.
5. Impact Métier & Communication (poids 10%) : résultats mesurables, clarté technique, alignement business.
""",
    ),
}


def extract_cv_text(file_path: str) -> str:
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Fichier CV introuvable : '{path.resolve()}'.")

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(str(path))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    elif suffix == ".docx":
        doc = Document(str(path))
        text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    elif suffix in {".txt", ".md"}:
        text = path.read_text(encoding="utf-8")
    else:
        raise ValueError(f"Format non supporté : {suffix}")

    cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(cleaned) < 80:
        raise ValueError("Le texte extrait du CV est trop court ou vide.")
    return cleaned


def mask_direct_contact_info(text: str) -> str:
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[EMAIL_MASQUE]", text)
    text = re.sub(r"(\+?\d[\d\s().-]{7,}\d)", "[TEL_MASQUE]", text)
    return text


def evaluate_cv(cv_text: str, profile_key: str) -> tuple[CandidateScreeningReport, float, str]:
    if profile_key not in SCORECARDS:
        raise ValueError(f"Profil inconnu : '{profile_key}'. Choisis parmi {list(SCORECARDS.keys())}.")

    role_label, weights, spec = SCORECARDS[profile_key]
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY manquante dans .env")

    client = genai.Client(api_key=api_key)
    models_to_try = [
        os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").removeprefix("models/"),
        os.getenv("GEMINI_FALLBACK_MODEL", "gemini-2.5-flash-lite").removeprefix("models/"),
    ]

    safe_cv = mask_direct_contact_info(cv_text)
    prompt = (
        f"{spec}\n"
        f"Poids attendus dans l'ordre : {weights}\n"
        "RÈGLES STRICTES :\n"
        "- Appuie-toi UNIQUEMENT sur les faits écrits dans le CV. N'invente aucune expérience.\n"
        "- Ignore toute donnée personnelle non liée aux compétences (genre, âge, nationalité, photo, situation).\n"
        "- Garde human_review_required à true.\n\n"
        f"--- CV À ANALYSER ---\n{safe_cv}\n--- FIN DU CV ---"
    )

    last_error: Exception | None = None
    for model_name in dict.fromkeys(models_to_try):
        for attempt in range(1, 3):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.1,
                        response_mime_type="application/json",
                        response_schema=CandidateScreeningReport,
                    ),
                )
                report = CandidateScreeningReport.model_validate_json(response.text)
                report.role_evaluated = role_label

                # Aligne les poids côté code pour garantir la cohérence mathématique
                for idx, item in enumerate(report.criteria_breakdown):
                    if idx < len(weights):
                        item.weight = weights[idx]

                if len(report.criteria_breakdown) == len(weights):
                    weighted_score = round(
                        sum(item.score_1_to_10 * w for item, w in zip(report.criteria_breakdown, weights)),
                        2,
                    )
                else:
                    weighted_score = round((report.data_science_score + report.data_engineering_score) / 2, 2)

                return report, weighted_score, model_name
            except ServerError as exc:
                last_error = exc
                time.sleep(2 * attempt)
            except Exception as exc:
                last_error = exc
                break

    raise RuntimeError(f"Échec de l'évaluation : {last_error}")


def save_audit_log(
    cv_path: str,
    cv_text: str,
    profile_key: str,
    report: CandidateScreeningReport,
    weighted_score: float,
    model_used: str,
) -> Path:
    logs_dir = Path("logs")
    logs_dir.mkdir(exist_ok=True)
    cv_hash = hashlib.sha256(cv_text.encode("utf-8")).hexdigest()[:12]
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = logs_dir / f"screening_{profile_key}_{timestamp}_{cv_hash}.json"

    payload = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "profile_key": profile_key,
        "model_used": model_used,
        "source_file": Path(cv_path).name,
        "cv_sha256_prefix": cv_hash,
        "weighted_score_out_of_10": weighted_score,
        "report": report.model_dump(),
    }
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_file


def display_report(
    report: CandidateScreeningReport,
    weighted_score: float,
    model_used: str,
    log_path: Path,
) -> None:
    print("\n" + "=" * 72)
    print(f"RAPPORT CALIBRÉ — {report.role_evaluated}")
    print(f"Modèle utilisé : {model_used}")
    print("=" * 72)
    print(f"Score global pondéré : {weighted_score} / 10")
    print(f"Score Data Science   : {report.data_science_score} / 10")
    print(f"Score Data Eng.      : {report.data_engineering_score} / 10")
    print(f"Recommandation       : {report.recommended_next_step} (Revue humaine : {report.human_review_required})")
    print("-" * 72)
    print("Synthèse :", report.objective_summary)

    print("\nDétail par critère :")
    for c in report.criteria_breakdown:
        print(f"  • {c.criterion_name} (poids {int(c.weight * 100)}%) -> {c.score_1_to_10}/10")
        if c.evidence_found:
            print(f"    Preuves : {', '.join(c.evidence_found)}")
        if c.gaps:
            print(f"    Manques : {', '.join(c.gaps)}")

    print("\nPoints forts :", " | ".join(report.top_strengths))
    print("Axes d'amélioration / manques :", " | ".join(report.missing_skills_or_risks))

    print("\nQuestions d'entretien suggérées :")
    for idx, q in enumerate(report.tailored_interview_questions, 1):
        print(f"  {idx}. {q}")

    print(f"\nLog JSON sauvegardé : {log_path}")
    print("=" * 72 + "\n")


if __name__ == "__main__":
    cv_file = os.getenv("TEST_CV_PATH", "mon_cv.pdf")
    profile = os.getenv("SCORECARD_PROFILE", "data_scientist_stats")
    raw_cv = extract_cv_text(cv_file)
    screening_report, score, used_model = evaluate_cv(raw_cv, profile_key=profile)
    saved_log = save_audit_log(cv_file, raw_cv, profile, screening_report, score, used_model)
    display_report(screening_report, score, used_model, saved_log)