# CV Job Matcher

**Live demo:** *(add your Streamlit Cloud URL here once deployed)*

## Description

`CV Job Matcher` is a web application that helps junior developers compare their CV (PDF) against real job postings and identify:

- Which **skills are present** in the CV (normalized skill catalog)
- Which job offers match better based on skills overlap (**match score**)
- Which skills a job offer requires that are **missing** from the CV (**missing skills**)

The application is designed to run locally first and deploy easily to production (Streamlit Community Cloud), using a **lightweight NLP approach** that is deterministic and explainable (no external LLM APIs).

---

## Key features

### CV ingestion (PDF → text)
- Upload CV in **PDF**
- Extract text using **PyMuPDF**
- Show a preview or full text in the UI

### Skill extraction (deterministic + normalized)
- Skills detection using a **catalog** (`data/skills.txt`) with canonical forms and aliases
- Optional token-level patterns using **spaCy EntityRuler** (`data/skill_patterns.jsonl`)
- Output is a normalized list of skills ready for comparison

### Job search (Spain)
- Job search via **Adzuna API** (country = `es`)
- Multiple short queries are executed and results are **deduplicated** by job ID
- Results are ranked by match score and include “missing skills”

### Catalog maintenance (observatory + approval)
- Detect unknown tech terms in CV text and store them in SQLite (`data/observations.db`)
- UI allows **approving** a term:
  - Add as a new canonical skill, or
  - Add as an alias of an existing canonical skill
- Approvals are recorded (audit trail) in SQLite

---

## Tech stack

### Frontend / App
- **Streamlit** (web UI + server)

### NLP & Parsing
- **PyMuPDF** (`pymupdf`) for PDF text extraction
- **spaCy** (blank pipeline)
  - `PhraseMatcher` for dictionary/alias matching
  - `EntityRuler` (optional) for token patterns

### Job Provider
- **Adzuna REST API**
- `requests` for HTTP calls

### Data persistence
- **SQLite** for observations/approvals (`data/observations.db`)

---

## Project structure (src-layout)

This project uses a **src-layout** packaging structure:

```
.
├─ app.py
├─ requirements.txt
├─ pyproject.toml
├─ data/
│  ├─ skills.txt
│  ├─ skill_patterns.jsonl
│  └─ observations.db              # generated at runtime (local)
└─ src/
   └─ cv_job_matcher/
      ├─ pdf_reader.py
      ├─ skill_extractor.py
      ├─ skills_catalog.py
      ├─ catalog_observer.py
      ├─ approval_service.py
      └─ providers/
         └─ adzuna_client.py
```

**Why src-layout matters:** it avoids accidental imports from the project root in development and forces correct packaging/install behavior. For Streamlit Cloud you must install the project package (see deployment section).

---

## Requirements

- Python 3.11+ recommended
- `pip` (or `uv`)
- Adzuna API credentials (`app_id`, `app_key`)

---

## Installation (local)

### 1) Clone the repository

```bash
git clone <YOUR_REPO_URL>
cd cv-job-matcher
```

### 2) Create a virtual environment (Fedora / zsh)

```bash
python -m venv .venv
source .venv/bin/activate
```

- `python -m venv .venv` creates an isolated environment.
- `source .../activate` activates it in the current shell session.

### 3) Install dependencies

```bash
pip install -r requirements.txt
```

### 4) Configure Adzuna credentials (local)

Create:

```
.streamlit/secrets.toml
```

with:

```toml
ADZUNA_APP_ID = "YOUR_APP_ID"
ADZUNA_APP_KEY = "YOUR_APP_KEY"
```

### 5) Run the app

```bash
streamlit run app.py
```

---

## Usage

1) Upload your CV PDF  
2) The app extracts text and detects normalized skills  
3) The app generates search queries and calls Adzuna (Spain)  
4) The UI shows job results with:
- `score` (skills overlap ratio)
- `missing_skills` (skills in offer not found in CV)

Optional:
- Review “observatory” terms (unknown technologies detected)
- Approve terms to expand `skills.txt` and keep audit in SQLite

---

## Configuration

### Skill catalog (`data/skills.txt`)
Format:

```
CANONICAL|alias1|alias2|alias3
```

- Canonical is the normalized form used for comparison.
- Aliases match typical variants found in CVs and job postings.

### Patterns (`data/skill_patterns.jsonl`) — optional
Used only for cases where token patterns are better than simple aliases (e.g., punctuation tokens such as `C#`, `.NET`, `C++`).

### Secrets
- Local: `.streamlit/secrets.toml`
- Streamlit Cloud: set secrets in the app settings panel (do not commit secrets)

---

## Deployment (Streamlit Community Cloud)

### Important: install the package (src-layout)
Streamlit Cloud installs dependencies from `requirements.txt`. If you use src-layout, your package will not be importable unless the project itself is installed.

**Fix:** ensure `requirements.txt` includes:

```txt
-e .
```

Without this, you may see:

`ModuleNotFoundError: No module named 'cv_job_matcher'`

### Steps
1) Push the repo to GitHub
2) Create a new app in Streamlit Community Cloud
3) Select:
   - repository + branch
   - main file: `app.py`
4) Add secrets in the Streamlit Cloud UI:
   - `ADZUNA_APP_ID`
   - `ADZUNA_APP_KEY`
5) Deploy

---

## Notes & limitations

- Adzuna “search” responses often include a **description snippet**, not always the full posting text. This can reduce recall when extracting offer skills.
- The “approve term” feature modifies `skills.txt` and writes to SQLite. In managed hosting environments, filesystem persistence may not be guaranteed across redeploys/restarts. For production-grade persistence, migrate approvals/catalog to a managed database and keep `skills.txt` as a build artifact.

---

## Roadmap (next iterations)

- Improve query generation:
  - weighting skills (high-signal vs low-signal)
  - multi-language queries (Spanish/English)
- Provider abstraction (multiple job boards)
- Better scoring:
  - weighted matching (core skills vs optional)
  - seniority detection
- Production persistence:
  - move approvals/observations to Postgres
  - role-based access for catalog edits

---

## License

This project is licensed under the MIT License. You are free to use, modify and distribute it under the terms of that license.