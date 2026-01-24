from __future__ import annotations

import hashlib
import re
from typing import Iterable

import pandas as pd
import streamlit as st

from cv_job_matcher.pdf_reader import (
    extract_pages_from_pdf_bytes,
    extract_text_from_pdf_bytes,
)
from cv_job_matcher.skill_extractor import SkillLexicon, SkillExtractor

from cv_job_matcher.catalog_observer import (
    build_known_terms_set,
    record_unknown_terms_from_pages,
    list_observations,
)

from cv_job_matcher.approval_service import approve_term, ApproveTermError
from cv_job_matcher.providers.adzuna_client import AdzunaClient, AdzunaApiError


def strip_html(text: str) -> str:
    """Remove HTML tags and normalize whitespace."""
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def uniq_keep_order(items: Iterable[str]) -> list[str]:
    """Deduplicate while preserving order."""
    seen = set()
    out: list[str] = []
    for x in items:
        x = (x or "").strip()
        if not x or x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def build_default_adzuna_queries(skills: list[str]) -> list[str]:
    """
    Build 2–3 short, high-signal searches.
    Avoid putting 20 skills into a single query (often returns 0 results).
    """
    s = set(skills)
    queries: list[str] = []

    # Track: Java backend
    if "Java" in s:
        parts = ["Java"]
        if "Spring Boot" in s:
            parts.append("Spring Boot")
        parts += ["backend", "junior"]
        queries.append(" ".join(parts))

    # Track: Python backend
    if "Python" in s:
        parts = ["Python"]
        for fw in ("FastAPI", "Django", "Flask"):
            if fw in s:
                parts.append(fw)
        parts += ["backend", "junior"]
        queries.append(" ".join(parts))

    # Track: Full-stack JS
    if ("React" in s) or ("Node.js" in s) or ("TypeScript" in s) or ("JavaScript" in s):
        parts: list[str] = []
        if "React" in s:
            parts.append("React")
        if "Node.js" in s:
            parts.append("Node.js")
        if "TypeScript" in s:
            parts.append("TypeScript")
        elif "JavaScript" in s:
            parts.append("JavaScript")
        parts += ["full stack", "junior"]
        queries.append(" ".join(parts).strip())

    # Fallback
    if not queries:
        top = skills[:4]
        if top:
            queries.append(" ".join(top) + " junior developer")
        else:
            queries.append("junior developer")

    return uniq_keep_order(queries)[:3]


# ---------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------
st.set_page_config(page_title="CV Job Matcher", layout="wide")
st.title("CV Job Matcher")
st.write(
    "Upload your CV (PDF). We extract the text, detect your skills, and search job offers that match your profile."
)

uploaded = st.file_uploader("Upload your CV (PDF)", type=["pdf"])

if uploaded is None:
    st.info("Upload a PDF to get started.")
    st.stop()

pdf_bytes = uploaded.read()
pdf_hash = hashlib.sha256(pdf_bytes).hexdigest()

with st.spinner("Extracting text from the PDF..."):
    cv_text = extract_text_from_pdf_bytes(pdf_bytes, sort=True)
    pages = extract_pages_from_pdf_bytes(pdf_bytes, sort=True)

st.success("PDF processed successfully.")

# --- Extracted text preview ---
st.subheader("Extracted CV text")
show_full = st.checkbox("Show full text (may be long)", value=False)

if show_full:
    st.text_area("Text", cv_text, height=420)
else:
    max_chars = 12000
    preview = cv_text[:max_chars] + (
        "\n\n[showing a preview. Enable 'Show full text' to see everything]"
        if len(cv_text) > max_chars
        else ""
    )
    st.text_area("Text", preview, height=420)

st.divider()

# --- Skills detection ---
st.subheader("Detected skills")

skills_path = "data/skills.txt"
entity_patterns_path = "data/skill_patterns.jsonl"

try:
    lexicon = SkillLexicon.from_file(skills_path)
except FileNotFoundError:
    st.error(
        f"Skills dictionary not found at '{skills_path}'. "
        "Create skills.txt using CANONICAL|alias1|alias2 (comments with #)."
    )
    st.stop()

if not lexicon.canonicals:
    st.warning(f"The dictionary '{skills_path}' is empty. Add skills and run again.")
    st.stop()

extractor = SkillExtractor(
    lexicon,
    language="es",
    case_insensitive=True,
    entity_patterns_path=entity_patterns_path,
)

if extractor.pattern_parse_errors:
    st.warning(
        "There are invalid lines in skill_patterns.jsonl:\n- "
        + "\n- ".join(extractor.pattern_parse_errors)
    )

if extractor.unknown_pattern_ids:
    st.warning(
        "Some patterns have an 'id' that is NOT present as a canonical skill in skills.txt:\n- "
        + "\n- ".join(extractor.unknown_pattern_ids)
        + "\n\nFix: correct the 'id' in skill_patterns.jsonl or add that canonical to skills.txt."
    )

with st.spinner("Detecting skills in your CV..."):
    skills_detected, _evidences = extractor.extract_from_pages(pages)

st.write(
    skills_detected
    if skills_detected
    else "No skills were detected with the current catalog."
)

# --- Observatory (auto record unknown terms per PDF) ---
db_path = "data/observations.db"
known_terms_lower = build_known_terms_set(lexicon)

last_hash = st.session_state.get("observed_pdf_hash")
if last_hash != pdf_hash:
    record_unknown_terms_from_pages(
        db_path,
        pages,
        known_terms_lower=known_terms_lower,
    )
    st.session_state["observed_pdf_hash"] = pdf_hash

st.divider()

# ---------------------------------------------------------------------
# Job search (Adzuna)
# ---------------------------------------------------------------------
st.subheader("Find job offers (Adzuna Spain)")

if "ADZUNA_APP_ID" not in st.secrets or "ADZUNA_APP_KEY" not in st.secrets:
    st.error(
        "Adzuna credentials are missing.\n\n"
        "Local: create .streamlit/secrets.toml (at the project root) with:\n"
        'ADZUNA_APP_ID = "..." \nADZUNA_APP_KEY = "..." \n\n'
        "Streamlit Cloud: set these keys in the app Secrets settings."
    )
    st.stop()


@st.cache_resource
def get_adzuna_client() -> AdzunaClient:
    return AdzunaClient(
        app_id=st.secrets["ADZUNA_APP_ID"],
        app_key=st.secrets["ADZUNA_APP_KEY"],
    )


adzuna = get_adzuna_client()

# Default: multiple short searches (better recall than 20 skills in a single query)
default_queries = build_default_adzuna_queries(skills_detected)

# Keep queries editable and stable; refresh defaults when the PDF changes
if st.session_state.get("adzuna_queries_source_hash") != pdf_hash:
    st.session_state["adzuna_queries"] = "\n".join(default_queries)
    st.session_state["adzuna_queries_source_hash"] = pdf_hash


@st.cache_data(ttl=3600)
def cached_adzuna_search(
    country: str, what: str, where: str, results_per_page: int
) -> list[dict]:
    # Page intentionally fixed to 1 (we removed the "Page" UI control).
    jobs = adzuna.search_jobs(
        country=country,
        what=what,
        where=where if where.strip() else None,
        page=1,
        results_per_page=results_per_page,
    )
    return [j.__dict__ for j in jobs]


with st.form("adzuna_search_form"):
    queries_text = st.text_area(
        "Search phrases (one per line)",
        key="adzuna_queries",
        height=110,
        help=(
            "Each line runs as a separate search. We merge and deduplicate results. "
            "Short searches (2–4 strong terms) work better than a single long query."
        ),
    )

    location = st.text_input(
        "Location (optional)",
        value="",
        help='Examples: "Seville", "Madrid", "Remote". Leave empty for all Spain.',
    )

    results_per_page = st.number_input(
        "Results per search",
        min_value=5,
        value=30,
        step=5,
        help="Higher values may take longer.",
    )

    top_n = st.number_input(
        "How many job offers to evaluate",
        min_value=1,
        value=30,
        step=5,
        help="We compute relevance and missing skills for this number of job offers.",
    )

    submitted_search = st.form_submit_button("Search and analyze")

if submitted_search:
    queries = [q.strip() for q in queries_text.splitlines() if q.strip()]
    queries = uniq_keep_order(queries)

    if not queries:
        st.warning("Please add at least one search phrase.")
        st.stop()

    # Run multiple searches and deduplicate by job ID
    all_by_id: dict[str, dict] = {}
    with st.spinner("Searching Adzuna..."):
        try:
            for q in queries:
                for jd in cached_adzuna_search(
                    "es", q, location, int(results_per_page)
                ):
                    jid = str(jd.get("id") or "").strip()
                    if jid and jid not in all_by_id:
                        all_by_id[jid] = jd
        except AdzunaApiError as e:
            st.error(f"Adzuna API error: {e}")
            st.stop()

    jobs = list(all_by_id.values())
    st.caption(f"Searches run: {len(queries)} · Unique job offers: {len(jobs)}")

    if not jobs:
        st.info(
            "No job offers found. Try simpler search phrases (e.g., 'Java backend junior')."
        )
        st.stop()

    # Match
    cv_set = set(skills_detected)
    rows_scored: list[dict] = []

    for jd in jobs[: int(top_n)]:
        title = jd.get("title") or ""
        desc = jd.get("description") or ""
        offer_text = strip_html(f"{title}\n\n{desc}")

        offer_skills, _ = extractor.extract_from_pages([offer_text])
        offer_set = set(offer_skills)

        matched = sorted(cv_set & offer_set, key=str.lower)
        missing = sorted(offer_set - cv_set, key=str.lower)

        score = (len(matched) / max(1, len(offer_set))) if offer_set else 0.0

        rows_scored.append(
            {
                "Match (%)": round(score * 100, 1),
                "Title": jd.get("title"),
                "Company": jd.get("company"),
                "Location": jd.get("location"),
                "Date": jd.get("created"),
                "URL": jd.get("redirect_url"),
                "Shared skills": len(matched),
                "Skills in offer": len(offer_set),
                "Missing skills": ", ".join(missing[:20]),
            }
        )

    df = pd.DataFrame(rows_scored).sort_values("Match (%)", ascending=False)
    st.markdown("### Job matches (sorted by relevance)")
    st.caption(
        "Higher relevance means more overlap between your CV skills and the job offer skills."
    )
    st.dataframe(df, use_container_width=True)

st.divider()

# ---------------------------------------------------------------------
# Advanced: catalog improvement
# ---------------------------------------------------------------------
with st.expander("Advanced: improve the skill catalog (optional)", expanded=False):
    st.subheader("Unrecognized terms (review)")

    show_approved = st.checkbox("Show approved terms too", value=False)
    min_count = st.number_input(
        "Show terms with occurrences ≥", min_value=1, value=3, step=1
    )
    limit = st.number_input("Max results", min_value=10, value=50, step=10)

    rows = list_observations(
        db_path,
        min_count=int(min_count),
        limit=int(limit),
        include_approved=show_approved,
    )

    if not rows:
        st.info("No unrecognized terms yet.")
    else:
        obs_df = pd.DataFrame(
            [
                {
                    "term": r.term,
                    "count": r.count,
                    "last_seen": r.last_seen,
                    "approved": r.approved,
                    "approved_as": r.approved_as,
                    "approved_canonical": r.approved_canonical,
                    "approved_at": r.approved_at,
                    "examples": " | ".join(r.examples),
                }
                for r in rows
            ]
        )
        st.dataframe(obs_df, use_container_width=True)

        csv_obs = obs_df.to_csv(index=False).encode("utf-8")
        st.download_button(
            label="Download table (CSV)",
            data=csv_obs,
            file_name="unrecognized_terms.csv",
            mime="text/csv",
        )

        pending_terms = [r.term for r in rows if not r.approved]
        if pending_terms:
            st.markdown("### Add to catalog")
            st.caption(
                "Approve a term only if it is a real technology/skill. "
                "This helps the detector improve over time."
            )

            with st.form("approve_term_form"):
                term = st.selectbox("Term to approve", pending_terms)

                ui_mode = st.radio(
                    "How do you want to add it?",
                    ["Create a new skill", "Add as an alias of an existing skill"],
                )

                if ui_mode == "Create a new skill":
                    canonical_name = st.text_input("Canonical skill name", value=term)
                    target_canonical = None
                else:
                    target_canonical = st.selectbox(
                        "Target canonical skill", lexicon.canonicals
                    )
                    canonical_name = None

                submitted = st.form_submit_button("Approve")

            if submitted:
                try:
                    if ui_mode == "Create a new skill":
                        result = approve_term(
                            db_path=db_path,
                            skills_path=skills_path,
                            term=term,
                            mode="canonical",
                            canonical_name=canonical_name,
                        )
                        st.success(
                            f"Approved: '{result.term}' added as canonical '{result.approved_canonical}'."
                        )
                    else:
                        result = approve_term(
                            db_path=db_path,
                            skills_path=skills_path,
                            term=term,
                            mode="alias",
                            target_canonical=target_canonical,
                        )
                        st.success(
                            f"Approved: '{result.term}' added as an alias of '{result.approved_canonical}'."
                        )

                    st.rerun()

                except ApproveTermError as e:
                    st.error(f"Could not approve the term: {e}")
        else:
            st.info("No pending terms to approve in the current range.")
