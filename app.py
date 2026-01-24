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
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def uniq_keep_order(items: Iterable[str]) -> list[str]:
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
    Construye 2-3 queries “cortas” y de alta señal para buscar ofertas.
    Evita meter 20 skills en un solo query porque suele devolver 0 resultados.

    En vez de “todo junto”, hacemos “tracks”:
    - Java backend
    - Python backend
    - Fullstack JS (React/Node/TS)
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

    # Track: Full stack JS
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

    # Fallback si no detectamos “tracks”
    if not queries:
        top = skills[:4]
        if top:
            queries.append(" ".join(top) + " junior developer")
        else:
            queries.append("junior developer")

    return uniq_keep_order(queries)[:3]


st.set_page_config(page_title="CV Job Matcher", layout="wide")
st.title("CV Job Matcher")
st.write(
    "Sube tu CV en PDF. Extraemos el texto y detectamos habilidades (skills) usando un diccionario con sinónimos."
)

uploaded = st.file_uploader("Sube tu CV (PDF)", type=["pdf"])

if uploaded is None:
    st.info("Selecciona un PDF para empezar.")
    st.stop()

pdf_bytes = uploaded.read()
pdf_hash = hashlib.sha256(pdf_bytes).hexdigest()

with st.spinner("Extrayendo texto del PDF..."):
    cv_text = extract_text_from_pdf_bytes(pdf_bytes, sort=True)
    pages = extract_pages_from_pdf_bytes(pdf_bytes, sort=True)

st.success("PDF procesado correctamente.")

# --- Visualización del texto ---
st.subheader("Texto extraído del CV")
show_full = st.checkbox("Mostrar texto completo", value=False)

if show_full:
    st.text_area("Texto", cv_text, height=420)
else:
    max_chars = 12000
    preview = cv_text[:max_chars] + (
        "\n\n[mostrando una vista previa. Activa 'Mostrar texto completo' para ver todo el texto]"
        if len(cv_text) > max_chars
        else ""
    )
    st.text_area("Texto", preview, height=420)

st.divider()

# --- Extracción de skills ---
st.subheader("Extracción de habilidades (skills)")

skills_path = "data/skills.txt"
entity_patterns_path = "data/skill_patterns.jsonl"

try:
    lexicon = SkillLexicon.from_file(skills_path)
except FileNotFoundError:
    st.error(
        f"No se encontró el diccionario de skills en '{skills_path}'. "
        "Crea skills.txt con CANONICA|alias1|alias2 (comentarios con #)."
    )
    st.stop()

if not lexicon.canonicals:
    st.warning(
        f"El diccionario '{skills_path}' está vacío. Añade skills y vuelve a ejecutar."
    )
    st.stop()

extractor = SkillExtractor(
    lexicon,
    language="es",
    case_insensitive=True,
    entity_patterns_path=entity_patterns_path,
)

if extractor.pattern_parse_errors:
    st.warning(
        "Hay líneas inválidas en skill_patterns.jsonl:\n- "
        + "\n- ".join(extractor.pattern_parse_errors)
    )

if extractor.unknown_pattern_ids:
    st.warning(
        "Hay patrones con 'id' que NO existe como canónica en skills.txt:\n- "
        + "\n- ".join(extractor.unknown_pattern_ids)
        + "\n\nSolución: corrige el 'id' en skill_patterns.jsonl o añade esa canónica a skills.txt."
    )

with st.spinner("Detectando skills en el CV..."):
    skills_detected, _evidences = extractor.extract_from_pages(pages)

# --- Observatorio (registro automático por PDF) ---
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

# --- UI: Skills detectadas ---
st.markdown("### Skills detectadas (normalizadas)")
st.write(
    skills_detected
    if skills_detected
    else "No se detectaron skills con el diccionario actual."
)

st.divider()

# ============================================================
# Búsqueda de ofertas en Adzuna (España) — MEJORADA
# ============================================================
st.subheader("Búsqueda de ofertas en Adzuna (España)")

# Streamlit busca secrets en .streamlit/secrets.toml del directorio de trabajo :contentReference[oaicite:1]{index=1}
if "ADZUNA_APP_ID" not in st.secrets or "ADZUNA_APP_KEY" not in st.secrets:
    st.error(
        "Faltan credenciales de Adzuna en .streamlit/secrets.toml.\n\n"
        "Crea en la RAÍZ del proyecto:\n"
        "  .streamlit/secrets.toml\n\n"
        'Con:\nADZUNA_APP_ID = "..." \nADZUNA_APP_KEY = "..."'
    )
    st.stop()


@st.cache_resource
def get_adzuna_client() -> AdzunaClient:
    return AdzunaClient(
        app_id=st.secrets["ADZUNA_APP_ID"],
        app_key=st.secrets["ADZUNA_APP_KEY"],
    )


adzuna = get_adzuna_client()

# Default: varias queries “cortas” (mejor recall que 20 skills en una sola)
default_queries = build_default_adzuna_queries(skills_detected)

# Guardamos las queries en session_state para que el usuario pueda editarlas sin que se “reseteen”
# Se recalculan automáticamente si cambias de PDF (hash distinto).
if st.session_state.get("adzuna_queries_source_hash") != pdf_hash:
    st.session_state["adzuna_queries"] = "\n".join(default_queries)
    st.session_state["adzuna_queries_source_hash"] = pdf_hash


@st.cache_data(ttl=3600)
def cached_adzuna_search(
    country: str, what: str, where: str, page: int, results_per_page: int
) -> list[dict]:
    jobs = adzuna.search_jobs(
        country=country,
        what=what,
        where=where if where.strip() else None,
        page=page,
        results_per_page=results_per_page,
    )
    return [j.__dict__ for j in jobs]


with st.form("adzuna_search_form"):
    queries_text = st.text_area(
        "Queries (una por línea)",
        key="adzuna_queries",
        height=110,
        help=(
            "Mejor varias consultas cortas (2–4 términos fuertes) que 20 skills juntas. "
            "Cada línea se consulta y luego se unen resultados."
        ),
    )
    where = st.text_input("Ubicación (where) [opcional]", value="")
    results_per_page = st.number_input(
        "Resultados por página", min_value=5, value=30, step=5
    )
    page = st.number_input("Página", min_value=1, value=1, step=1)
    top_n = st.number_input("Top N a analizar (match)", min_value=1, value=30, step=5)

    submitted_search = st.form_submit_button("Buscar y analizar")

if submitted_search:
    queries = [q.strip() for q in queries_text.splitlines() if q.strip()]
    queries = uniq_keep_order(queries)

    if not queries:
        st.warning("No hay queries. Añade al menos una línea.")
        st.stop()

    # Ejecutamos varias búsquedas y unimos por id (deduplicación)
    all_by_id: dict[str, dict] = {}
    with st.spinner("Consultando Adzuna..."):
        try:
            for q in queries:
                for jd in cached_adzuna_search(
                    "es", q, where, int(page), int(results_per_page)
                ):
                    jid = str(jd.get("id") or "").strip()
                    if jid and jid not in all_by_id:
                        all_by_id[jid] = jd
        except AdzunaApiError as e:
            st.error(f"Error llamando a Adzuna: {e}")
            st.stop()

    jobs = list(all_by_id.values())
    st.caption(
        f"Consultas realizadas: {len(queries)} · Ofertas únicas recuperadas: {len(jobs)} "
        f"(límite API: 25 req/min por defecto)."
    )  # límites oficiales :contentReference[oaicite:2]{index=2}

    if not jobs:
        st.info(
            "No se encontraron ofertas con esas queries. Prueba a simplificar o cambiar términos."
        )
        st.stop()

    # Match
    cv_set = set(skills_detected)
    rows_scored: list[dict] = []

    # Analizamos top_n ofertas tras unión (si quieres, luego optimizamos con paginación)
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
                "score": round(score, 3),
                "title": jd.get("title"),
                "company": jd.get("company"),
                "location": jd.get("location"),
                "created": jd.get("created"),
                "url": jd.get("redirect_url"),
                "matched_count": len(matched),
                "offer_skills_count": len(offer_set),
                "missing_skills": ", ".join(missing[:20]),
            }
        )

    df = pd.DataFrame(rows_scored).sort_values("score", ascending=False)
    st.markdown("### Resultados (ordenados por score)")
    st.dataframe(df, use_container_width=True)

st.divider()

# --- UI: Observatorio ---
st.subheader("Tecnologías detectadas fuera del catálogo (observatorio)")

show_approved = st.checkbox("Mostrar también aprobadas", value=False)
min_count = st.number_input(
    "Mostrar términos con apariciones >= ", min_value=1, value=3, step=1
)
limit = st.number_input("Límite de resultados", min_value=10, value=50, step=10)

rows = list_observations(
    db_path,
    min_count=int(min_count),
    limit=int(limit),
    include_approved=show_approved,
)

if not rows:
    st.info("Aún no hay términos observados fuera del catálogo.")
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
        label="Descargar observatorio (CSV)",
        data=csv_obs,
        file_name="observatorio_tecnologias.csv",
        mime="text/csv",
    )

    # --- Aprobar (solo pendientes) ---
    pending_terms = [r.term for r in rows if not r.approved]
    if pending_terms:
        st.markdown("### Aprobar un término (queda registrado en SQLite)")
        with st.form("approve_term_form"):
            term = st.selectbox("Término a aprobar", pending_terms)

            ui_mode = st.radio(
                "¿Cómo quieres añadirlo a skills.txt?",
                ["Como canónica nueva", "Como alias de una canónica existente"],
            )

            if ui_mode == "Como canónica nueva":
                canonical_name = st.text_input("Nombre canónico", value=term)
                target_canonical = None
            else:
                target_canonical = st.selectbox("Canónica destino", lexicon.canonicals)
                canonical_name = None

            submitted = st.form_submit_button("Aprobar")

        if submitted:
            try:
                if ui_mode == "Como canónica nueva":
                    result = approve_term(
                        db_path=db_path,
                        skills_path=skills_path,
                        term=term,
                        mode="canonical",
                        canonical_name=canonical_name,
                    )
                    st.success(
                        f"Aprobado: '{result.term}' añadido como canónica '{result.approved_canonical}' y registrado en SQLite."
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
                        f"Aprobado: '{result.term}' añadido como alias de '{result.approved_canonical}' y registrado en SQLite."
                    )

                st.rerun()

            except ApproveTermError as e:
                st.error(f"No se pudo aprobar el término: {e}")
    else:
        st.info("No hay términos pendientes de aprobación en el rango actual.")
