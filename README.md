# TalentFlow IA — Pré-sélection et classement de candidatures assistés par IA

Application web en Python et Streamlit dédiée au dépôt de CV, à l'évaluation structurée selon des critères pondérés par poste et au classement des candidatures, avec traçabilité d'audit et supervision humaine systématique.

## Fonctionnalités principales

- **Parcours candidat** : sélection du projet et du poste, saisie des coordonnées, dépôt de CV (`.pdf`, `.docx`, `.txt`, `.md`, jusqu'à 5 Mo par défaut) avec contrôle de taille, d'extension et de signature réelle, possibilité de retirer ou remplacer le fichier avant ou juste après soumission, et confirmation avec identifiant de dossier (`APP-...`).
- **Extraction et repli OCR** : extraction texte native selon le format et détection des PDF scannés sans texte exploitable (repli OCR optionnel si `pypdfium2` et `pytesseract` sont installés, ou message d'alerte explicite).
- **Évaluation structurée et anti-biais** : masquage des coordonnées directes (e-mail, téléphone) avant analyse, schéma de sortie typé (`Pydantic`), vérification d'ancrage des preuves dans le texte du CV, calcul d'un indice de confiance et signalement des alertes de seuil.
- **Calcul déterministe et classement par poste** : normalisation des pondérations à `1.0`, calcul déterministe du score global pondéré (`/10`), comparaison avec la moyenne brute des critères, tri du classement du `#1` au dernier avec départage des ex-æquo par horodatage de soumission croissant, et comparateur côte à côte (Top 2 / Top 3).
- **Pilotage administrateur, concurrence et rétention** : accès administrateur protégé par code secret, création dynamique de projets, postes et critères pondérés, recherche par nom ou référence, vue synthétique par poste, exports CSV et JSON (avec scores par critère et date d'analyse), verrouillage fichier avec écriture atomique, archivage et purge complète des dossiers.

## Architecture du projet

- `app.py` : interface Streamlit (portail candidat, verrouillage d'accès et espace administrateur).
- `scoring_engine.py` : validation de fichiers, extraction/OCR, masquage PII, appel Gemini structuré, vérification d'ancrage, scoring déterministe, verrous/écritures atomiques et gestion de la rétention.
- `tests/test_scoring_engine.py` : tests unitaires hors ligne (`pytest`) sur la normalisation, le scoring, le classement, la validation de fichiers, le masquage et l'extraction.
- `data/` : projets, postes personnalisés, candidatures actives et dossiers archivés.
- `logs/` : journaux d'évaluation (`screening_*.json`) et historique des actions de rétention (`retention_audit.jsonl`).

## Installation

1. Cloner le dépôt et créer un environnement virtuel :

```bash
git clone <url-du-depot>
cd <dossier-du-projet>
python -m venv .venv
source .venv/bin/activate   # sous Windows : .venv\Scripts\activate