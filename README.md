# TalentFlow IA — Screening & Ranking API (`FastAPI` + `Docker`)

Service backend REST développé en **Python / FastAPI** et conteneurisé avec **Docker** pour l'ingestion sécurisée de CVs, l'évaluation structurée par critères pondérés et le classement déterministe des candidats, avec supervision humaine systématique.

> **Architecture découplée :**
> - **Backend API (`cv-ranker-api`)** : exposition REST, validation Pydantic, authentification administrateur (`X-Admin-Code`), gestion de concurrence, rétention/purge et conteneurisation Docker.
> - **Frontend Web (`cv-ranker`)** : interface interactive Streamlit dédiée au dépôt candidat et au pilotage visuel.

---

## Architecture du projet

```text
cv-ranker-api/
├── app/
│   ├── __init__.py
│   ├── main.py              # Routes FastAPI (/health, /projects, /job-profiles, /applications, /admin/*)
│   ├── schemas.py           # Schémas Pydantic d'entrée / sortie
│   ├── auth.py              # Vérification du code secret administrateur via X-Admin-Code
│   └── scoring_engine.py    # Extraction CV, repli OCR, masquage PII, évaluation Gemini, ranking & audit
├── tests/
│   └── test_api.py          # Tests d'intégration de l'API avec FastAPI TestClient
├── Dockerfile               # Image Python 3.12 slim, utilisateur non-root et healthcheck
├── docker-compose.yml       # Déploiement local avec volumes persistants (data/ et logs/)
├── .dockerignore
├── .gitignore
└── requirements.txt
