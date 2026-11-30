# TalentFlow IA — Screening & Ranking API (`FastAPI` + `Docker`)

[![CI — Tests & Docker Build](https://github.com/KarimBamos/cv-ranker-api/actions/workflows/ci.yml/badge.svg)](https://github.com/KarimBamos/cv-ranker-api/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-REST%20API-009688?logo=fastapi&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)

**TalentFlow IA — Screening & Ranking API** est un service backend REST développé en **Python / FastAPI** et conteneurisé avec **Docker** pour l'ingestion sécurisée de candidatures, l'extraction de CVs multi-formats, l'évaluation structurée par critères pondérés et le classement déterministe des candidats, avec supervision humaine systématique.

> **Architecture découplée :**
> - **Backend API (`cv-ranker-api`)** : exposition REST, validation stricte Pydantic, authentification administrateur (`X-Admin-Code`), gestion de concurrence, rétention/purge et conteneurisation Docker.
> - **Frontend Web (`cv-ranker`)** : interface interactive Streamlit dédiée au dépôt candidat et au pilotage visuel.

---

## Sommaire

1. [Architecture du projet](#architecture-du-projet)
2. [Fonctionnalités & méthodologie d'ingénierie](#fonctionnalités--méthodologie-dingénierie)
3. [Endpoints principaux](#endpoints-principaux)
4. [Variables d'environnement](#variables-denvironnement)
5. [Démarrage rapide (Local & Docker)](#démarrage-rapide-local--docker)
6. [Exemples d'appels API](#exemples-dappels-api)
7. [Tests automatisés & CI/CD](#tests-automatisés--cicd)
8. [Déploiement cloud](#déploiement-cloud)
9. [Auteur](#auteur)

---

## Architecture du projet

```text
cv-ranker-api/
├── .github/
│   └── workflows/
│       └── ci.yml           # Pipeline CI : pytest + vérification docker build
├── app/
│   ├── __init__.py
│   ├── main.py              # Routes FastAPI (/health, /projects, /job-profiles, /applications, /admin/*)
│   ├── schemas.py           # Modèles Pydantic de validation et de réponse
│   ├── auth.py              # Contrôle d'accès administrateur via l'en-tête X-Admin-Code
│   └── scoring_engine.py    # Extraction CV, repli OCR, masquage PII, scoring pondéré, ranking & audit
├── tests/
│   └── test_api.py          # Tests d'intégration FastAPI (TestClient)
├── pytest.ini               # Configuration pytest (pythonpath = .)
├── Dockerfile               # Image Python 3.12 slim, exécution non-root et healthcheck
├── docker-compose.yml       # Orchestration locale avec volumes persistants (data/ et logs/)
├── .dockerignore
├── .gitignore
├── requirements.txt
└── README.md
