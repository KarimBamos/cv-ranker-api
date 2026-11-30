import contextlib
import hashlib
import hmac
import io
import json
import os
import re
import time
import unicodedata
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Literal

from docx import Document
from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import ServerError
from pydantic import BaseModel, Field, conint
from pypdf import PdfReader

load_dotenv()

LOGS_DIR = Path("logs")
APPS_DIR = Path("data/applications")
ARCHIVED_APPS_DIR = Path("data/archived_applications")
CUSTOM_PROFILES_FILE = Path("data/job_profiles.json")
PROJECTS_FILE = Path("data/projects.json")
LOCKS_DIR = Path("data/.locks")
RETENTION_LOG_FILE = LOGS_DIR / "retention_audit.jsonl"

MAX_CV_SIZE_BYTES = int(float(os.getenv("MAX_CV_SIZE_MB", "5.0")) * 1024 * 1024)
ALLOWED_CV_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}


class CriterionEvaluation(BaseModel):
    criterion_name: str = Field(..., description="Nom du critère évalué")
    weight: float = Field(..., description="Poids du critère entre 0 et 1")
    score_1_to_10: conint(ge=1, le=10) = Field(..., description="Note objective de 1 à 10")
    evidence_found: list[str] = Field(default_factory=list)
    grounded_evidence: list[str] = Field(default_factory=list)
    ungrounded_evidence: list[str] = Field(default_factory=list)
    grounding_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    gaps: list[str] = Field(default_factory=list)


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
    raw_criteria_mean: float = Field(default=0.0)
    weighted_score: float = Field(default=0.0)
    weighted_vs_raw_delta: float = Field(default=0.0)
    overall_grounding_rate: float = Field(default=1.0)
    confidence_level: Literal["ÉLEVÉE", "MODÉRÉE", "FAIBLE"] = Field(default="MODÉRÉE")
    confidence_rationale: str = Field(default="")
    threshold_alerts: list[str] = Field(default_factory=list)


DEFAULT_PROJECTS: dict[str, dict[str, str]] = {
    "recrutement_data_ia": {
        "name": "Programme Data & IA",
        "code": "PRJ-DATA-IA",
        "description": "Recrutement des profils data science, analyse statistique, BI et ingénierie des données.",
    },
}

DEFAULT_JOB_PROFILES: dict[str, dict[str, object]] = {
    "data_scientist_stats": {
        "title": "Data Scientist / Statisticien & Économètre",
        "project_key": "recrutement_data_ia",
        "project_name": "Programme Data & IA",
        "department": "Data & Analytics",
        "description": "Modélisation statistique/économétrique, analyse de données, restitution décisionnelle.",
        "weights": [0.35, 0.25, 0.20, 0.15, 0.05],
        "spec": """
POSTE VISÉ : Data Scientist / Statisticien & Économètre.

ÉVALUE CES 5 CRITÈRES (note de 1 à 10 chacun) :
1. Statistique, Économétrie & Modélisation (poids 35%) : modèles statistiques/économétriques/ML,
   validation, métriques, rigueur méthodologique.
2. Traitement, Nettoyage & Bases de Données (poids 25%) : nettoyage, SQL/NoSQL, automatisation, qualité des données.
3. Programmation & Outils Analytiques (poids 20%) : Python, R, Stata, SPSS, reproductibilité du code.
4. Restitution, Synthèse & Impact Décisionnel (poids 15%) : analyses exploitables, tableaux/rapports, aide à la décision.
5. Ingénierie Logicielle, Cloud & MLOps (poids 5%) : Git, Docker, APIs, déploiement, cloud.
""",
    },
    "hybrid_ds_de": {
        "title": "Data Scientist & Data Engineer (Hybride)",
        "project_key": "recrutement_data_ia",
        "project_name": "Programme Data & IA",
        "department": "Plateforme Data & IA",
        "description": "Pipelines ETL/ELT, modélisation ML, industrialisation, APIs et fiabilité en production.",
        "weights": [0.30, 0.30, 0.20, 0.10, 0.10],
        "spec": """
POSTE VISÉ : Data Scientist & Data Engineer (profil hybride / production).

ÉVALUE CES 5 CRITÈRES (note de 1 à 10 chacun) :
1. Data Engineering & Pipelines (poids 30%) : ETL/ELT, orchestration, SQL avancé, modélisation data.
2. Machine Learning & Data Science (poids 30%) : cadrage, feature engineering, modélisation, évaluation, drift.
3. Génie Logiciel, Python & MLOps (poids 20%) : Python, tests, Git, Docker, CI/CD, APIs, mise en production.
4. Cloud, Scalabilité & Sécurité Data (poids 10%) : cloud, performance/coûts, gouvernance, sécurité.
5. Impact Métier & Communication (poids 10%) : résultats mesurables, clarté technique, alignement business.
""",
    },
    "data_analyst_bi": {
        "title": "Data Analyst / Chargé d'Études Data",
        "project_key": "recrutement_data_ia",
        "project_name": "Programme Data & IA",
        "department": "Décisionnel & Pilotage",
        "description": "Exploitation de données, requêtes SQL, KPIs, tableaux de bord et synthèse opérationnelle.",
        "weights": [0.30, 0.25, 0.25, 0.10, 0.10],
        "spec": """
POSTE VISÉ : Data Analyst / Chargé d'Études Data.

ÉVALUE CES 5 CRITÈRES (note de 1 à 10 chacun) :
1. Analyse Exploratoire & KPIs Métier (poids 30%) : indicateurs, tendances, segmentation, interprétation.
2. Requêtes SQL & Préparation des Données (poids 25%) : jointures, agrégations, nettoyage, fiabilité des sources.
3. Restitution, Dataviz & Reporting (poids 25%) : clarté des synthèses, visualisations, recommandations actionnables.
4. Outils Bureautiques & Scripting (poids 10%) : Excel avancé, Python/R ou outils BI.
5. Rigueur, Qualité & Conformité Data (poids 10%) : documentation, contrôle qualité, confidentialité.
""",
    },
}


# ==============================================================================
# CONCURRENCE, VERROUILLAGE & ÉCRITURE ATOMIQUE
# ==============================================================================
@contextlib.contextmanager
def resource_lock(lock_name: str, timeout_seconds: float = 15.0) -> Iterator[None]:
    """Verrouillage inter-processus / inter-session sûr sur disque (Windows & POSIX)."""
    LOCKS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", lock_name)
    lock_path = LOCKS_DIR / f"{safe_name}.lock"

    start = time.monotonic()
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o666)
    acquired = False

    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if (time.monotonic() - start) >= timeout_seconds:
                    raise TimeoutError(
                        f"Ressource occupée ('{lock_name}') : délai d'attente de {timeout_seconds}s dépassé."
                    )
                time.sleep(0.08)
        yield
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def atomic_write_bytes(target_path: Path, data: bytes) -> None:
    """Écrit dans un fichier temporaire puis remplace atomiquement la cible."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.parent / f".{target_path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp"
    tmp_path.write_bytes(data)
    os.replace(str(tmp_path), str(target_path))


def atomic_write_text(target_path: Path, content: str, encoding: str = "utf-8") -> None:
    atomic_write_bytes(target_path, content.encode(encoding))


# ==============================================================================
# NORMALISATION DES POIDS, CALCUL DÉTERMINISTE & CLASSEMENT
# ==============================================================================
def normalize_weights(raw_weights: list[float]) -> list[float]:
    """Normalise une liste de poids bruts en proportions sommant exactement à 1.0."""
    if not raw_weights:
        raise ValueError("La liste des pondérations ne peut pas être vide.")
    clipped = [max(0.0, float(w)) for w in raw_weights]
    total = sum(clipped)
    if total <= 0.0:
        raise ValueError("La somme des pondérations doit être strictement positive.")

    norm = [round(w / total, 4) for w in clipped]
    norm[-1] = round(1.0 - sum(norm[:-1]), 4)
    return norm


def compute_weighted_score_deterministic(scores_1_to_10: list[float], weights: list[float]) -> float:
    """Calcule le score pondéré sur 10 de manière déterministe."""
    if len(scores_1_to_10) != len(weights) or not weights:
        raise ValueError("Les notes et les pondérations doivent avoir la même longueur non nulle.")
    norm_w = normalize_weights(weights)
    for s in scores_1_to_10:
        if not (1.0 <= float(s) <= 10.0):
            raise ValueError(f"Note hors plage [1, 10] : {s}")
    return round(sum(float(s) * w for s, w in zip(scores_1_to_10, norm_w)), 2)


# ==============================================================================
# PROJETS & POSTES DYNAMIQUES
# ==============================================================================
def get_all_projects() -> dict[str, dict[str, str]]:
    projects: dict[str, dict[str, str]] = {k: dict(v) for k, v in DEFAULT_PROJECTS.items()}
    if PROJECTS_FILE.exists():
        try:
            with resource_lock("projects_catalog"):
                stored = json.loads(PROJECTS_FILE.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                for key, val in stored.items():
                    if isinstance(val, dict) and "name" in val:
                        projects[key] = {
                            "name": str(val.get("name", key)),
                            "code": str(val.get("code", key.upper())),
                            "description": str(val.get("description", "")),
                        }
        except Exception:
            pass
    return projects


def save_project(project_key: str, name: str, code: str, description: str) -> dict[str, str]:
    record = {
        "name": name.strip(),
        "code": code.strip() or project_key.upper(),
        "description": description.strip() or "Projet de recrutement créé par l'administrateur.",
    }
    with resource_lock("projects_catalog"):
        existing: dict[str, dict[str, str]] = {}
        if PROJECTS_FILE.exists():
            try:
                loaded = json.loads(PROJECTS_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}
        existing[project_key] = record
        atomic_write_text(PROJECTS_FILE, json.dumps(existing, ensure_ascii=False, indent=2))
    return record


def get_all_job_profiles() -> dict[str, dict[str, object]]:
    projects = get_all_projects()
    default_proj_key = next(iter(projects.keys()), "recrutement_data_ia")
    default_proj_name = projects.get(default_proj_key, {}).get("name", "Programme Data & IA")

    profiles: dict[str, dict[str, object]] = {}
    for k, v in DEFAULT_JOB_PROFILES.items():
        item = dict(v)
        pkey = str(item.get("project_key") or default_proj_key)
        item["project_key"] = pkey
        item["project_name"] = str(projects.get(pkey, {}).get("name") or item.get("project_name") or default_proj_name)
        profiles[k] = item

    if CUSTOM_PROFILES_FILE.exists():
        try:
            with resource_lock("job_profiles_catalog"):
                custom_data = json.loads(CUSTOM_PROFILES_FILE.read_text(encoding="utf-8"))
            if isinstance(custom_data, dict):
                for key, val in custom_data.items():
                    if isinstance(val, dict) and "title" in val and "weights" in val and "spec" in val:
                        merged = dict(val)
                        pkey = str(merged.get("project_key") or default_proj_key)
                        merged["project_key"] = pkey
                        merged["project_name"] = str(
                            projects.get(pkey, {}).get("name") or merged.get("project_name") or default_proj_name
                        )
                        profiles[key] = merged
        except Exception:
            pass
    return profiles


def save_custom_job_profile(
    profile_key: str,
    title: str,
    department: str,
    description: str,
    criteria_with_weights: list[tuple[str, float, str]],
    project_key: str | None = None,
    project_name: str | None = None,
) -> dict[str, object]:
    """Enregistre un nouveau poste avec un nombre dynamique de critères et poids normalisés à 1.0."""
    norm_weights = normalize_weights([w for _, w, _ in criteria_with_weights])

    spec_lines = [
        f"POSTE VISÉ : {title.strip()}.",
        f"ÉVALUE CES {len(criteria_with_weights)} CRITÈRES (note de 1 à 10 chacun) :",
    ]
    for idx, ((crit_name, _, crit_desc), w) in enumerate(zip(criteria_with_weights, norm_weights), start=1):
        pct = int(round(w * 100))
        spec_lines.append(f"{idx}. {crit_name.strip()} (poids {pct}%) : {crit_desc.strip()}")

    projects = get_all_projects()
    resolved_proj_key = project_key or next(iter(projects.keys()), "recrutement_data_ia")
    resolved_proj_name = project_name or projects.get(resolved_proj_key, {}).get("name", "Programme Data & IA")

    profile_record: dict[str, object] = {
        "title": title.strip(),
        "project_key": resolved_proj_key,
        "project_name": str(resolved_proj_name),
        "department": department.strip() or "Général",
        "description": description.strip() or "Poste créé depuis l'espace administrateur.",
        "weights": norm_weights,
        "spec": "\n".join(spec_lines) + "\n",
    }

    with resource_lock("job_profiles_catalog"):
        existing: dict[str, object] = {}
        if CUSTOM_PROFILES_FILE.exists():
            try:
                existing = json.loads(CUSTOM_PROFILES_FILE.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        existing[profile_key] = profile_record
        atomic_write_text(CUSTOM_PROFILES_FILE, json.dumps(existing, ensure_ascii=False, indent=2))
    return profile_record


# ==============================================================================
# VALIDATION STRICTE, EXTRACTION DE CV, DÉTECTION SCAN & REPLI OCR
# ==============================================================================
def validate_uploaded_cv_file(
    filename: str,
    file_bytes: bytes,
    max_bytes: int = MAX_CV_SIZE_BYTES,
) -> tuple[str, str]:
    """
    Valide strictement la taille, l'extension et le type réel du fichier CV.
    Retourne (extension_normalisee, type_reel_detecte).
    """
    if not filename or not filename.strip():
        raise ValueError("Nom de fichier manquant.")
    if not file_bytes:
        raise ValueError("Le fichier téléversé est vide (0 octet).")
    if len(file_bytes) > max_bytes:
        max_mb = round(max_bytes / (1024 * 1024), 2)
        actual_mb = round(len(file_bytes) / (1024 * 1024), 2)
        raise ValueError(f"Fichier trop volumineux ({actual_mb} Mo). Taille maximale autorisée : {max_mb} Mo.")

    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_CV_EXTENSIONS:
        raise ValueError(f"Extension non autorisée ({suffix or 'aucune'}). Formats acceptés : PDF, DOCX, TXT, MD.")

    if suffix == ".pdf":
        if not file_bytes.startswith(b"%PDF-"):
            raise ValueError("Le fichier n'est pas un véritable document PDF (en-tête PDF invalide).")
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            if reader.is_encrypted:
                raise ValueError("Le fichier PDF est chiffré/protégé par mot de passe et ne peut pas être lu.")
            if len(reader.pages) == 0:
                raise ValueError("Le fichier PDF ne contient aucune page.")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Fichier PDF corrompu ou illisible : {exc}") from exc
        return ".pdf", "application/pdf"

    if suffix == ".docx":
        if not file_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
            raise ValueError("Le fichier n'est pas une archive DOCX valide.")
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                bad_entry = zf.testzip()
                if bad_entry is not None:
                    raise ValueError(f"Archive DOCX corrompue (entrée défectueuse : {bad_entry}).")
                names = set(zf.namelist())
                if "word/document.xml" not in names and "[Content_Types].xml" not in names:
                    raise ValueError("L'archive ZIP ne correspond pas à un document Word (.docx) valide.")
            doc = Document(io.BytesIO(file_bytes))
            _ = len(doc.paragraphs)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Fichier DOCX corrompu ou illisible : {exc}") from exc
        return ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    if b"\x00" in file_bytes:
        raise ValueError("Le fichier texte contient des octets nuls binaires et semble corrompu ou non textuel.")
    try:
        file_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Le fichier texte n'est pas encodé en UTF-8 valide.") from exc
    return suffix, "text/markdown" if suffix == ".md" else "text/plain"


def _try_ocr_pdf_bytes(file_bytes: bytes) -> tuple[str, str | None]:
    """Tente un repli OCR si pypdfium2 + pytesseract sont installés."""
    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]
        import pytesseract  # type: ignore[import-not-found]
    except ImportError:
        return (
            "",
            "PDF détecté comme scanné/image sans couche texte exploitable, et les dépendances OCR "
            "optionnelles (`pypdfium2`, `pytesseract`) ne sont pas installées.",
        )

    try:
        pdf_doc = pdfium.PdfDocument(file_bytes)
        ocr_pages: list[str] = []
        max_pages = min(len(pdf_doc), 15)
        for page_idx in range(max_pages):
            page = pdf_doc[page_idx]
            bitmap = page.render(scale=2.0)
            pil_image = bitmap.to_pil()
            page_text = pytesseract.image_to_string(pil_image, lang="fra+eng") or ""
            if page_text.strip():
                ocr_pages.append(page_text.strip())
        combined = "\n\n".join(ocr_pages).strip()
        if len(combined) >= 80:
            return combined, "Texte extrait via repli OCR (PDF scanné) : vérifiez la fidélité des caractères."
        return "", "Repli OCR exécuté mais le texte reconnu reste insuffisant ou illisible."
    except Exception as exc:
        return "", f"Repli OCR indisponible ou en échec ({exc}). Fournissez un PDF texte ou un fichier .docx/.txt."


def extract_cv_text_with_meta(
    filename: str,
    file_bytes: bytes,
    max_bytes: int = MAX_CV_SIZE_BYTES,
) -> dict[str, object]:
    """Valide puis extrait le texte d'un CV et retourne des métadonnées d'extraction/OCR."""
    suffix, detected_mime = validate_uploaded_cv_file(filename, file_bytes, max_bytes=max_bytes)
    ocr_used = False
    scanned_detected = False
    warning_msg: str | None = None

    if suffix == ".pdf":
        reader = PdfReader(io.BytesIO(file_bytes))
        native_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        cleaned_native = re.sub(r"\n{3,}", "\n\n", native_text).strip()

        if len(cleaned_native) >= 80:
            cleaned = cleaned_native
        else:
            scanned_detected = True
            ocr_text, ocr_warn = _try_ocr_pdf_bytes(file_bytes)
            if len(ocr_text) >= 80:
                ocr_used = True
                cleaned = re.sub(r"\n{3,}", "\n\n", ocr_text).strip()
                warning_msg = ocr_warn
            else:
                raise ValueError(
                    ocr_warn
                    or "Le PDF semble être un scan/image sans texte extractible. "
                    "Installez `pypdfium2` + `pytesseract` (+ Tesseract) ou chargez un CV au format .docx, .txt ou .md."
                )
    elif suffix == ".docx":
        doc = Document(io.BytesIO(file_bytes))
        text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
        if len(cleaned) < 80:
            raise ValueError("Le texte extrait du document DOCX est trop court ou vide.")
    else:
        text = file_bytes.decode("utf-8", errors="replace")
        cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
        if len(cleaned) < 80:
            raise ValueError("Le contenu du fichier texte est trop court ou vide.")

    return {
        "text": cleaned,
        "detected_mime": detected_mime,
        "file_size_bytes": len(file_bytes),
        "char_count": len(cleaned),
        "word_count": len(cleaned.split()),
        "scanned_pdf_detected": scanned_detected,
        "ocr_used": ocr_used,
        "extraction_warning": warning_msg,
    }


def extract_cv_text_from_bytes(filename: str, file_bytes: bytes) -> str:
    meta = extract_cv_text_with_meta(filename, file_bytes)
    return str(meta["text"])


# ==============================================================================
# MASQUAGE PII, VÉRIFICATION ANTI-HALLUCINATION & SCORING
# ==============================================================================
def mask_direct_contact_info(text: str) -> str:
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[EMAIL_MASQUE]", text)
    text = re.sub(r"(\+?\d[\d\s().-]{7,}\d)", "[TEL_MASQUE]", text)
    return text


def _normalize_for_match(s: str) -> str:
    norm = unicodedata.normalize("NFKD", s.lower())
    norm = "".join(ch for ch in norm if not unicodedata.combining(ch))
    norm = re.sub(r"[^a-z0-9+#.\s-]", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


def verify_evidence_against_cv(evidence_items: list[str], cv_text: str) -> tuple[list[str], list[str], float]:
    """Vérifie chaque preuve face au texte du CV et retourne (ancrées, non_ancrées, ratio)."""
    if not evidence_items:
        return [], [], 0.0

    norm_cv = _normalize_for_match(cv_text)
    cv_tokens = set(re.findall(r"[a-z0-9+#.-]{3,}", norm_cv))

    grounded: list[str] = []
    ungrounded: list[str] = []

    for item in evidence_items:
        norm_ev = _normalize_for_match(item)
        if not norm_ev:
            continue
        ev_tokens = [
            t
            for t in re.findall(r"[a-z0-9+#.-]{3,}", norm_ev)
            if t not in {"avec", "pour", "dans", "sur", "les", "des", "une", "par", "et"}
        ]
        if not ev_tokens:
            grounded.append(item)
            continue

        matched_tokens = sum(1 for t in ev_tokens if t in cv_tokens)
        overlap = matched_tokens / len(ev_tokens)
        if norm_ev in norm_cv or overlap >= 0.55:
            grounded.append(item)
        else:
            ungrounded.append(item)

    total = len(grounded) + len(ungrounded)
    rate = round(len(grounded) / total, 2) if total > 0 else 0.0
    return grounded, ungrounded, rate


def _compute_confidence_and_alerts(
    report: CandidateScreeningReport,
    weights: list[float],
    cv_text: str,
    ocr_used: bool = False,
) -> tuple[Literal["ÉLEVÉE", "MODÉRÉE", "FAIBLE"], str, list[str], float, float, float]:
    """Calcule moyenne brute, score pondéré, delta, taux d'ancrage, confiance et alertes."""
    scores = [int(c.score_1_to_10) for c in report.criteria_breakdown]
    raw_mean = round(sum(scores) / len(scores), 2) if scores else 0.0

    if len(report.criteria_breakdown) == len(weights) and len(weights) > 0:
        weighted_score = compute_weighted_score_deterministic(
            [float(item.score_1_to_10) for item in report.criteria_breakdown],
            weights,
        )
    else:
        weighted_score = round((report.data_science_score + report.data_engineering_score) / 2, 2)

    delta = round(weighted_score - raw_mean, 2)

    rates = [float(c.grounding_rate) for c in report.criteria_breakdown]
    overall_grounding = round(sum(rates) / len(rates), 2) if rates else 0.0

    word_count = len(cv_text.split())
    alerts: list[str] = []

    if word_count < 150:
        alerts.append(f"CV court ({word_count} mots) : peu d'éléments factuels disponibles pour l'évaluation.")
    if ocr_used:
        alerts.append("CV issu d'un scan OCR : vérifier les éventuelles erreurs de reconnaissance optique.")
    if overall_grounding < 0.65:
        alerts.append(
            f"Ancrage textuel partiel ({int(round(overall_grounding * 100))}%) : certaines preuves méritent vérification directe sur le CV."
        )
    if abs(delta) >= 1.0:
        direction = "au-dessus" if delta > 0 else "en dessous"
        alerts.append(
            f"Écart notable ({delta:+.2f} pts) : le score pondéré ({weighted_score}/10) se situe {direction} de la moyenne brute ({raw_mean}/10)."
        )
    if weighted_score < 5.0:
        alerts.append(f"Score global faible ({weighted_score}/10) : adéquation partielle ou limitée au poste visé.")

    if overall_grounding >= 0.80 and word_count >= 180 and not ocr_used:
        conf: Literal["ÉLEVÉE", "MODÉRÉE", "FAIBLE"] = "ÉLEVÉE"
        rationale = f"CV détaillé ({word_count} mots) et preuves fortement ancrées dans le texte ({int(overall_grounding * 100)}%)."
    elif overall_grounding >= 0.55 and word_count >= 100:
        conf = "MODÉRÉE"
        rationale = f"Couverture factuelle intermédiaire ({word_count} mots, ancrage {int(overall_grounding * 100)}%)."
    else:
        conf = "FAIBLE"
        rationale = f"Informations limitées ou ancrage faible ({word_count} mots, ancrage {int(overall_grounding * 100)}%) : revue humaine attentive requise."

    return conf, rationale, alerts, raw_mean, weighted_score, delta


def evaluate_cv_for_role(
    cv_text: str,
    profile_key: str,
    ocr_used: bool = False,
) -> tuple[CandidateScreeningReport, float, str]:
    profiles = get_all_job_profiles()
    if profile_key not in profiles:
        raise ValueError(f"Poste inconnu : {profile_key}")

    profile = profiles[profile_key]
    role_title = str(profile["title"])
    weights: list[float] = normalize_weights(list(profile["weights"]))  # type: ignore[arg-type]
    spec = str(profile["spec"])

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY manquante dans le fichier .env")

    client = genai.Client(api_key=api_key)
    models_to_try = [
        os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").removeprefix("models/"),
        os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite").removeprefix("models/"),
    ]

    safe_cv = mask_direct_contact_info(cv_text)
    prompt = (
        f"{spec}\n"
        f"Poids attendus dans l'ordre : {weights}\n"
        "RÈGLES STRICTES :\n"
        "- Appuie-toi UNIQUEMENT sur les faits écrits dans le CV. N'invente aucune expérience.\n"
        "- Chaque élément de evidence_found doit reprendre ou citer fidèlement un fait présent dans le CV.\n"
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
                report.role_evaluated = role_title
                report.human_review_required = True

                for idx, item in enumerate(report.criteria_breakdown):
                    if idx < len(weights):
                        item.weight = weights[idx]
                    grounded, ungrounded, rate = verify_evidence_against_cv(item.evidence_found, safe_cv)
                    item.grounded_evidence = grounded
                    item.ungrounded_evidence = ungrounded
                    item.grounding_rate = rate

                conf, rationale, alerts, raw_mean, weighted_score, delta = _compute_confidence_and_alerts(
                    report=report,
                    weights=weights,
                    cv_text=safe_cv,
                    ocr_used=ocr_used,
                )
                report.raw_criteria_mean = raw_mean
                report.weighted_score = weighted_score
                report.weighted_vs_raw_delta = delta
                report.overall_grounding_rate = (
                    round(sum(c.grounding_rate for c in report.criteria_breakdown) / len(report.criteria_breakdown), 2)
                    if report.criteria_breakdown
                    else 0.0
                )
                report.confidence_level = conf
                report.confidence_rationale = rationale
                report.threshold_alerts = alerts

                return report, weighted_score, model_name
            except ServerError as exc:
                last_error = exc
                time.sleep(2 * attempt)
            except Exception as exc:
                last_error = exc
                break

    raise RuntimeError(f"Échec de l'évaluation : {last_error}")


def save_audit_log(
    application_id: str,
    cv_text: str,
    profile_key: str,
    report: CandidateScreeningReport,
    weighted_score: float,
    model_used: str,
) -> Path:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    cv_hash = hashlib.sha256(cv_text.encode("utf-8")).hexdigest()[:12]
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = LOGS_DIR / f"screening_{application_id}_{profile_key}_{timestamp}_{cv_hash}.json"

    payload = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "application_id": application_id,
        "profile_key": profile_key,
        "model_used": model_used,
        "cv_sha256_prefix": cv_hash,
        "raw_criteria_mean": report.raw_criteria_mean,
        "weighted_score_out_of_10": weighted_score,
        "weighted_vs_raw_delta": report.weighted_vs_raw_delta,
        "overall_grounding_rate": report.overall_grounding_rate,
        "confidence_level": report.confidence_level,
        "threshold_alerts": report.threshold_alerts,
        "report": report.model_dump(),
    }
    with resource_lock(f"audit_log_{application_id}"):
        atomic_write_text(out_file, json.dumps(payload, ensure_ascii=False, indent=2))
    return out_file


# ==============================================================================
# RÉTENTION, ARCHIVAGE & SUPPRESSION COMPLÈTE DES DOSSIERS CANDIDATS
# ==============================================================================
def _append_retention_event(event: dict[str, object]) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    with resource_lock("retention_audit_jsonl"):
        line = json.dumps(event, ensure_ascii=False) + "\n"
        existing = RETENTION_LOG_FILE.read_text(encoding="utf-8") if RETENTION_LOG_FILE.exists() else ""
        atomic_write_text(RETENTION_LOG_FILE, existing + line)


def archive_application_record(application_id: str, reason: str = "Archivage RH") -> dict | None:
    with resource_lock(f"app_{application_id}"):
        src_json = APPS_DIR / f"{application_id}.json"
        if not src_json.exists():
            return None
        record = json.loads(src_json.read_text(encoding="utf-8"))
        ARCHIVED_APPS_DIR.mkdir(parents=True, exist_ok=True)

        old_cv = Path(str(record.get("cv_file_path", "")))
        if old_cv.exists() and old_cv.parent == APPS_DIR:
            archived_cv = ARCHIVED_APPS_DIR / old_cv.name
            data = old_cv.read_bytes()
            atomic_write_bytes(archived_cv, data)
            old_cv.unlink(missing_ok=True)
            record["cv_file_path"] = str(archived_cv)

        record["archived"] = True
        record["archived_at_utc"] = datetime.now(timezone.utc).isoformat()
        record["archive_reason"] = reason.strip() or "Archivage RH"
        record["previous_status"] = record.get("status", "EN_ATTENTE")
        record["status"] = "ARCHIVEE"

        dst_json = ARCHIVED_APPS_DIR / f"{application_id}.json"
        atomic_write_text(dst_json, json.dumps(record, ensure_ascii=False, indent=2))
        src_json.unlink(missing_ok=True)

    _append_retention_event(
        {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "action": "ARCHIVE",
            "application_id": application_id,
            "reason": record["archive_reason"],
        }
    )
    return record


def unarchive_application_record(application_id: str) -> dict | None:
    with resource_lock(f"app_{application_id}"):
        src_json = ARCHIVED_APPS_DIR / f"{application_id}.json"
        if not src_json.exists():
            return None
        record = json.loads(src_json.read_text(encoding="utf-8"))
        APPS_DIR.mkdir(parents=True, exist_ok=True)

        old_cv = Path(str(record.get("cv_file_path", "")))
        if old_cv.exists() and old_cv.parent == ARCHIVED_APPS_DIR:
            restored_cv = APPS_DIR / old_cv.name
            data = old_cv.read_bytes()
            atomic_write_bytes(restored_cv, data)
            old_cv.unlink(missing_ok=True)
            record["cv_file_path"] = str(restored_cv)

        record["archived"] = False
        record["restored_at_utc"] = datetime.now(timezone.utc).isoformat()
        record["status"] = str(
            record.get("previous_status") or ("ANALYSE_TERMINEE" if record.get("report") else "EN_ATTENTE")
        )

        dst_json = APPS_DIR / f"{application_id}.json"
        atomic_write_text(dst_json, json.dumps(record, ensure_ascii=False, indent=2))
        src_json.unlink(missing_ok=True)

    _append_retention_event(
        {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "action": "UNARCHIVE",
            "application_id": application_id,
        }
    )
    return record


def delete_application_completely(
    application_id: str, reason: str = "Suppression RGPD / fin de rétention"
) -> dict[str, int]:
    deleted_files = 0
    with resource_lock(f"app_{application_id}"):
        for base_dir in (APPS_DIR, ARCHIVED_APPS_DIR):
            meta_path = base_dir / f"{application_id}.json"
            if meta_path.exists():
                try:
                    data = json.loads(meta_path.read_text(encoding="utf-8"))
                    cv_p = Path(str(data.get("cv_file_path", "")))
                    if cv_p.exists():
                        cv_p.unlink(missing_ok=True)
                        deleted_files += 1
                except Exception:
                    pass
                meta_path.unlink(missing_ok=True)
                deleted_files += 1

            for leftover in base_dir.glob(f"{application_id}_*"):
                leftover.unlink(missing_ok=True)
                deleted_files += 1

        if LOGS_DIR.exists():
            for log_file in LOGS_DIR.glob(f"screening_{application_id}_*.json"):
                log_file.unlink(missing_ok=True)
                deleted_files += 1

    _append_retention_event(
        {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "action": "PURGE_COMPLETE",
            "application_id": application_id,
            "reason": reason.strip() or "Suppression RGPD / fin de rétention",
            "deleted_artifacts_count": deleted_files,
        }
    )
    return {"deleted_artifacts_count": deleted_files}


# ==============================================================================
# AUTHENTIFICATION ADMINISTRATEUR (CODE SECRET HACHÉ, EXPIRATION & TENTATIVES)
# ==============================================================================
def _derive_admin_digest(secret_code: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        secret_code.encode("utf-8"),
        bytes.fromhex(salt_hex),
        200_000,
    )
    return dk.hex()


def verify_admin_secret_code(entered_code: str) -> bool:
    """Vérifie le code secret saisi face à ADMIN_SECRET_CODE (ou un hash PBKDF2 fourni)."""
    if not entered_code:
        return False

    configured = os.getenv("ADMIN_SECRET_CODE", "ADMIN2026").strip()
    if not configured:
        return False

    if configured.startswith("pbkdf2_sha256$"):
        parts = configured.split("$", 2)
        if len(parts) != 3:
            return False
        _, salt_hex, expected_digest = parts
        actual_digest = _derive_admin_digest(entered_code.strip(), salt_hex)
        return hmac.compare_digest(actual_digest, expected_digest)

    salt_hex = hashlib.sha256(b"talentflow_admin_salt_v1").hexdigest()[:32]
    expected = _derive_admin_digest(configured, salt_hex)
    actual = _derive_admin_digest(entered_code.strip(), salt_hex)
    return hmac.compare_digest(actual, expected)