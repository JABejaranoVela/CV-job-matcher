from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import json

import spacy
from spacy.language import Language
from spacy.matcher import PhraseMatcher
from spacy.util import filter_spans


@dataclass(frozen=True)
class SkillEvidence:
    """
    Evidencia de una skill detectada.

    - skill: forma canónica (normalizada)
    - matched_text: texto exacto encontrado en el CV (puede ser alias)
    - page: número de página (1-indexed)
    - sentence: frase (o segmento) donde aparece
    - start_char/end_char: offsets dentro del texto de esa página
    - source: "phrase_matcher" o "entity_ruler" (si lo activas)
    """

    skill: str
    matched_text: str
    page: int
    sentence: str
    start_char: int
    end_char: int
    source: str


class SkillLexicon:
    """
    Diccionario de skills con normalización por alias.

    Formato skills.txt:
        CANONICA|alias1|alias2
        Python
        AWS|Amazon Web Services
    """

    def __init__(self, variants_by_canonical: dict[str, list[str]]) -> None:
        self.variants_by_canonical = variants_by_canonical

    @property
    def canonicals(self) -> list[str]:
        return list(self.variants_by_canonical.keys())

    @classmethod
    def from_file(cls, path: str | Path, *, sep: str = "|") -> "SkillLexicon":
        p = Path(path)
        lines = p.read_text(encoding="utf-8").splitlines()

        variants_by_canonical: dict[str, list[str]] = {}
        seen_canonicals = set()

        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue

            parts = [x.strip() for x in line.split(sep)]
            parts = [x for x in parts if x]  # quita vacíos

            if not parts:
                continue

            canonical = parts[0]
            if canonical.lower() in seen_canonicals:
                # Si repiten una canónica, ignoramos la línea para evitar ambigüedad
                continue
            seen_canonicals.add(canonical.lower())

            # Variantes = canónica + alias, sin duplicados por lower()
            variants: list[str] = []
            seen_variants = set()
            for v in parts:
                key = v.lower()
                if key in seen_variants:
                    continue
                seen_variants.add(key)
                variants.append(v)

            variants_by_canonical[canonical] = variants

        return cls(variants_by_canonical)


class SkillExtractor:
    """
    Extractor híbrido:
    - PhraseMatcher para diccionario + alias (normalización inmediata)
    - (Opcional) EntityRuler para patrones avanzados (token patterns / IDs)

    Añadido:
    - Validación de los IDs del skill_patterns.jsonl: si un 'id' no existe como canónica en skills.txt, se guarda en self.unknown_pattern_ids.
    - Captura de errores de parseo JSONL en self.pattern_parse_errors.
    """

    def __init__(
        self,
        lexicon: SkillLexicon,
        *,
        language: str = "es",
        case_insensitive: bool = True,
        entity_patterns_path: str | None = None,
    ) -> None:
        self.lexicon = lexicon
        self.case_insensitive = case_insensitive

        # Resultados de validación (para avisos en UI)
        self.unknown_pattern_ids: list[str] = []
        self.pattern_parse_errors: list[str] = []

        # Validar IDs antes de construir el pipeline
        if entity_patterns_path:
            self._validate_pattern_ids(entity_patterns_path)

        self.nlp = self._build_nlp(language, entity_patterns_path)
        self.matcher = self._build_phrase_matcher()

    def _validate_pattern_ids(self, entity_patterns_path: str) -> None:
        """
        Lee el JSONL y verifica que cada 'id' exista como canónica en skills.txt.
        Guarda:
            - unknown_pattern_ids: ids no presentes en el lexicón
            - pattern_parse_errors: líneas inválidas JSON
        """
        path = Path(entity_patterns_path)
        if not path.exists():
            return

        canon_set = set(self.lexicon.canonicals)

        unknown: set[str] = set()
        errors: list[str] = []

        for line_no, raw in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            line = raw.strip()
            if not line:
                continue

            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                errors.append(f"Línea {line_no}: JSON inválido")
                continue

            pid = obj.get("id")
            if pid and pid not in canon_set:
                unknown.add(pid)

        self.unknown_pattern_ids = sorted(unknown, key=str.lower)
        self.pattern_parse_errors = errors

    def _build_nlp(self, language: str, entity_patterns_path: str | None) -> Language:
        nlp = spacy.blank(language)

        # Sentencizer para poder usar span.sent / ent.sent como evidencia
        if "sentencizer" not in nlp.pipe_names:
            nlp.add_pipe("sentencizer")

        # Opcional: EntityRuler con patrones (JSONL) si existe
        if entity_patterns_path:
            path = Path(entity_patterns_path)
            if path.exists():
                ruler = nlp.add_pipe("entity_ruler", config={"overwrite_ents": False})
                ruler.from_disk(path)

        return nlp

    def _build_phrase_matcher(self) -> PhraseMatcher:
        attr = "LOWER" if self.case_insensitive else "ORTH"
        matcher = PhraseMatcher(self.nlp.vocab, attr=attr)

        # Importante: añadimos TODAS las variantes, pero con la misma key (canónica).
        # Así, span.label_ siempre será la skill canónica => normalización automática.
        for canonical, variants in self.lexicon.variants_by_canonical.items():
            pattern_docs = [self.nlp.make_doc(v) for v in variants]
            matcher.add(canonical, pattern_docs)

        return matcher

    def extract_from_pages(
        self, pages: Sequence[str]
    ) -> tuple[list[str], list[SkillEvidence]]:
        evidences: list[SkillEvidence] = []
        detected: set[str] = set()

        for page_number, page_text in enumerate(pages, start=1):
            if not page_text:
                continue

            doc = self.nlp(page_text)

            # 1) PhraseMatcher (diccionario + alias)
            spans = self.matcher(doc, as_spans=True)
            spans = filter_spans(spans)  # elimina solapes/duplicados

            for span in spans:
                canonical = span.label_  # la key (canónica) usada en matcher.add(...)
                detected.add(canonical)

                evidences.append(
                    SkillEvidence(
                        skill=canonical,
                        matched_text=span.text,
                        page=page_number,
                        sentence=span.sent.text.strip(),
                        start_char=span.start_char,
                        end_char=span.end_char,
                        source="phrase_matcher",
                    )
                )

            # 2) Opcional: EntityRuler (si lo has activado con patrones)
            for ent in doc.ents:
                if ent.label_ != "SKILL":
                    continue

                canonical = ent.ent_id_ if ent.ent_id_ else ent.text
                detected.add(canonical)

                evidences.append(
                    SkillEvidence(
                        skill=canonical,
                        matched_text=ent.text,
                        page=page_number,
                        sentence=ent.sent.text.strip(),
                        start_char=ent.start_char,
                        end_char=ent.end_char,
                        source="entity_ruler",
                    )
                )

        skills_detected = sorted(detected, key=str.lower)
        return skills_detected, evidences
