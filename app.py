from __future__ import annotations

import hashlib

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
    approve_observation,
)

from cv_job_matcher.skills_catalog import add_canonical, add_alias


st.set_page_config(page_title="CV Job Matcher", layout="wide")
st.title("CV Job Matcher")
st.write(
    "Sube tu CV en PDF. Extraemos el texto y detectamos habilidades (skills) usando un diccionario con sinónimos."
)

uploaded = st.file_uploader("Sube tu CV (PDF)", type=["pdf"])

if uploaded is None:
    st.info("Selecciona un PDF para empezar.")
else:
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

    # --- Extracción de skills con normalización por sinónimos ---
    st.subheader("Extracción de habilidades (skills)")

    skills_path = "data/skills.txt"
    try:
        lexicon = SkillLexicon.from_file(skills_path)
    except FileNotFoundError:
        st.error(
            f"No se encontró el diccionario de skills en '{skills_path}'. "
            "Crea el archivo con una skill por línea, o usa el formato CANONICA|alias1|alias2. "
            "Puedes añadir comentarios con #."
        )
        st.stop()

    if not lexicon.canonicals:
        st.warning(
            f"El diccionario '{skills_path}' está vacío. Añade skills (una por línea) y vuelve a ejecutar."
        )
        st.stop()

    entity_patterns_path = "data/skill_patterns.jsonl"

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

    # --- Observatorio de tecnologías desconocidas (SQLite) ---
    # Evita recontar en cada rerun de Streamlit (p.ej. al cambiar filtros/inputs)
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

                mode = st.radio(
                    "¿Cómo quieres añadirlo a skills.txt?",
                    ["Como canónica nueva", "Como alias de una canónica existente"],
                )

                if mode == "Como canónica nueva":
                    canonical_name = st.text_input("Nombre canónico", value=term)
                    target_canonical = None
                else:
                    target_canonical = st.selectbox(
                        "Canónica destino", lexicon.canonicals
                    )
                    canonical_name = None

                submitted = st.form_submit_button("Aprobar")

            if submitted:
                try:
                    if mode == "Como canónica nueva":
                        assert canonical_name is not None
                        add_canonical(skills_path, canonical_name)
                        approve_observation(
                            db_path,
                            term,
                            approved_as="canonical",
                            approved_canonical=canonical_name,
                        )
                        st.success(
                            f"Aprobado: '{term}' añadido como canónica '{canonical_name}' y registrado en SQLite."
                        )
                    else:
                        assert target_canonical is not None
                        add_alias(skills_path, target_canonical, term)
                        approve_observation(
                            db_path,
                            term,
                            approved_as="alias",
                            approved_canonical=target_canonical,
                        )
                        st.success(
                            f"Aprobado: '{term}' añadido como alias de '{target_canonical}' y registrado en SQLite."
                        )

                    st.rerun()

                except Exception as e:
                    st.error(f"No se pudo aprobar el término: {e}")
        else:
            st.info("No hay términos pendientes de aprobación en el rango actual.")
