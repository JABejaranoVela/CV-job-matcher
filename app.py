from __future__ import annotations
import streamlit as st

from cv_job_matcher.pdf_reader import extract_text_from_pdf_bytes

st.set_page_config(page_title="CV Job Matcher", layout="wide")
st.title("CV Job Matcher")
st.write("Sube tu CV en PDF. Extraemos el texto y lo mostramos.")

uploaded = st.file_uploader("Sube tu CV (PDF)", type=["pdf"])

if uploaded is None:
    st.info("Selecciona un PDF para empezar.")
else:
    # UploadedFile es file-like (BytesIO). read() es válido.
    pdf_bytes = uploaded.read()

    with st.spinner("Extrayendo texto del PDF..."):
        cv_text = extract_text_from_pdf_bytes(pdf_bytes, sort=True)

    st.success("PDF procesado correctamente.")

    st.subheader("Vista previa del texto extraído")
    st.text_area(
        "Texto",
        cv_text[:12000]
        + ("\n\n...[texto truncado]..." if len(cv_text) > 12000 else ""),
        height=420,
    )
