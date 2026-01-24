from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class ObservationRow:
    term: str
    count: int
    last_seen: str
    examples: list[str]
    approved: bool
    approved_at: str | None
    approved_as: str | None
    approved_canonical: str | None


@dataclass(frozen=True)
class ApprovalLogRow:
    id: int
    term: str
    approved_as: str
    approved_canonical: str | None
    approved_at: str
    pdf_hash: str | None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def init_db(db_path: str | Path) -> None:
    """
    Crea la base de datos SQLite si no existe y aplica migraciones de esquema.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS observations (
                term TEXT PRIMARY KEY,
                count INTEGER NOT NULL,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                examples_json TEXT NOT NULL,
                approved INTEGER NOT NULL DEFAULT 0,
                approved_at TEXT,
                approved_as TEXT,
                approved_canonical TEXT
            );
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_observations_count ON observations(count);"
        )
        _migrate_observations_schema(conn)

        # NUEVO: tabla de log de aprobaciones (auditoría)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS approval_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                term TEXT NOT NULL,
                approved_as TEXT NOT NULL,
                approved_canonical TEXT,
                approved_at TEXT NOT NULL,
                pdf_hash TEXT
            );
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_approval_log_time ON approval_log(approved_at);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_approval_log_term ON approval_log(term);"
        )


def _migrate_observations_schema(conn: sqlite3.Connection) -> None:
    """
    Añade columnas si faltan (para DBs antiguas).
    """
    cur = conn.execute("PRAGMA table_info(observations);")
    cols = {row[1] for row in cur.fetchall()}

    if "approved" not in cols:
        conn.execute(
            "ALTER TABLE observations ADD COLUMN approved INTEGER NOT NULL DEFAULT 0;"
        )
    if "approved_at" not in cols:
        conn.execute("ALTER TABLE observations ADD COLUMN approved_at TEXT;")
    if "approved_as" not in cols:
        conn.execute("ALTER TABLE observations ADD COLUMN approved_as TEXT;")
    if "approved_canonical" not in cols:
        conn.execute("ALTER TABLE observations ADD COLUMN approved_canonical TEXT;")


def upsert_observation(
    db_path: str | Path,
    term: str,
    examples: Sequence[str],
    *,
    max_examples: int = 5,
    increment_by: int = 1,
) -> None:
    """
    Inserta o actualiza un término observado.
    - incrementa count por increment_by
    - actualiza last_seen
    - mantiene ejemplos
    Nota: no toca los campos de aprobación.
    """
    db_path = Path(db_path)
    now = _utc_now_iso()

    term = term.strip()
    if not term or increment_by <= 0:
        return

    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            "SELECT count, examples_json FROM observations WHERE term = ?;",
            (term,),
        )
        row = cur.fetchone()

        if row is None:
            examples_list = _merge_examples([], examples, max_examples=max_examples)
            conn.execute(
                """
                INSERT INTO observations(term, count, first_seen, last_seen, examples_json)
                VALUES(?, ?, ?, ?, ?);
                """,
                (
                    term,
                    int(increment_by),
                    now,
                    now,
                    json.dumps(examples_list, ensure_ascii=False),
                ),
            )
        else:
            current_count, examples_json = row
            try:
                existing_examples = json.loads(examples_json)
                if not isinstance(existing_examples, list):
                    existing_examples = []
            except json.JSONDecodeError:
                existing_examples = []

            merged = _merge_examples(
                existing_examples, examples, max_examples=max_examples
            )

            conn.execute(
                """
                UPDATE observations
                SET count = ?, last_seen = ?, examples_json = ?
                WHERE term = ?;
                """,
                (
                    int(current_count) + int(increment_by),
                    now,
                    json.dumps(merged, ensure_ascii=False),
                    term,
                ),
            )


def approve_observation(
    db_path: str | Path,
    term: str,
    *,
    approved_as: str,  # "canonical" o "alias"
    approved_canonical: str | None = None,
    pdf_hash: str | None = None,
) -> None:
    """
    Marca un término como aprobado en SQLite y registra el evento en approval_log.

    Importante:
    - Se hace en la MISMA conexión SQLite (misma transacción) para consistencia DB.
    """
    if approved_as not in {"canonical", "alias"}:
        raise ValueError("approved_as debe ser 'canonical' o 'alias'")

    db_path = Path(db_path)
    init_db(db_path)

    term = term.strip()
    if not term:
        raise ValueError("term vacío")

    now = _utc_now_iso()

    with sqlite3.connect(db_path) as conn:
        # Robustez: si por cualquier motivo no existiese el término, lo insertamos “vacío”
        conn.execute(
            """
            INSERT OR IGNORE INTO observations(term, count, first_seen, last_seen, examples_json, approved)
            VALUES(?, 0, ?, ?, '[]', 0);
            """,
            (term, now, now),
        )

        # 1) Marcar aprobado en observations
        conn.execute(
            """
            UPDATE observations
            SET approved = 1,
                approved_at = ?,
                approved_as = ?,
                approved_canonical = ?
            WHERE term = ?;
            """,
            (now, approved_as, approved_canonical, term),
        )

        # 2) NUEVO: escribir en approval_log
        conn.execute(
            """
            INSERT INTO approval_log(term, approved_as, approved_canonical, approved_at, pdf_hash)
            VALUES(?, ?, ?, ?, ?);
            """,
            (term, approved_as, approved_canonical, now, pdf_hash),
        )


def list_observations(
    db_path: str | Path,
    *,
    min_count: int = 1,
    limit: int = 100,
    include_approved: bool = False,
) -> list[ObservationRow]:
    """
    Devuelve términos observados ordenados por count DESC.
    Por defecto solo pendientes. Si include_approved=True, incluye aprobados.
    """
    db_path = Path(db_path)
    if not db_path.exists():
        return []

    where_approved = "" if include_approved else "AND approved = 0"

    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            f"""
            SELECT term, count, last_seen, examples_json, approved, approved_at, approved_as, approved_canonical
            FROM observations
            WHERE count >= ?
            {where_approved}
            ORDER BY count DESC, term ASC
            LIMIT ?;
            """,
            (min_count, limit),
        )

        out: list[ObservationRow] = []
        for (
            term,
            count,
            last_seen,
            examples_json,
            approved,
            approved_at,
            approved_as,
            approved_canonical,
        ) in cur.fetchall():
            try:
                examples = json.loads(examples_json)
                if not isinstance(examples, list):
                    examples = []
            except json.JSONDecodeError:
                examples = []

            out.append(
                ObservationRow(
                    term=str(term),
                    count=int(count),
                    last_seen=str(last_seen),
                    examples=examples,
                    approved=bool(approved),
                    approved_at=str(approved_at) if approved_at else None,
                    approved_as=str(approved_as) if approved_as else None,
                    approved_canonical=str(approved_canonical)
                    if approved_canonical
                    else None,
                )
            )
        return out


def list_approval_log(
    db_path: str | Path,
    *,
    limit: int = 200,
) -> list[ApprovalLogRow]:
    """
    NUEVO: devuelve el histórico de aprobaciones (últimas N filas).
    """
    db_path = Path(db_path)
    if not db_path.exists():
        return []

    init_db(db_path)

    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            SELECT id, term, approved_as, approved_canonical, approved_at, pdf_hash
            FROM approval_log
            ORDER BY id DESC
            LIMIT ?;
            """,
            (limit,),
        )
        return [
            ApprovalLogRow(
                id=int(r[0]),
                term=str(r[1]),
                approved_as=str(r[2]),
                approved_canonical=str(r[3]) if r[3] else None,
                approved_at=str(r[4]),
                pdf_hash=str(r[5]) if r[5] else None,
            )
            for r in cur.fetchall()
        ]


# ----------------------------
# Extracción de candidatos (heurística)
# ----------------------------

_CAND_PHRASE_RE = re.compile(
    r"(?<!\w)"
    r"([A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9][A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9.#\+\-_]{1,}"
    r"(?:\s+[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9][A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9.#\+\-_]{1,}){0,3})"
    r"(?!\w)"
)

_STOP_TERMS = {
    "dam",
    "fp",
    "grado",
    "superior",
    "proyecto",
    "proyectos",
    "experiencia",
    "educacion",
    "formacion",
    "universidad",
    "instituto",
    "empresa",
    "empresas",
    "responsable",
    "responsabilidades",
    "desarrollo",
    "desarrollador",
    "desarrolladora",
    "backend",
    "front",
    "frontend",
    "fullstack",
    "full-stack",
    "stack",
    "tecnologias",
    "tecnología",
    "tecnologia",
    "skills",
    "habilidades",
    "junior",
    "intern",
    "practicas",
    "prácticas",
}


def build_known_terms_set(lexicon) -> set[str]:
    """
    Construye un set en minúsculas con canonicals + alias para filtrar candidatos ya conocidos.
    """
    known: set[str] = set()
    for c, variants in lexicon.variants_by_canonical.items():
        known.add(c.strip().lower())
        for v in variants:
            known.add(v.strip().lower())
    return known


def extract_candidate_terms(text: str, *, known_terms_lower: set[str]) -> list[str]:
    """
    Extrae candidatos 'tipo tecnología' a partir de regex.
    Devuelve una lista deduplicada (preserva orden) de términos no presentes en known_terms_lower.
    """
    if not text:
        return []

    seen = set()
    candidates: list[str] = []

    for m in _CAND_PHRASE_RE.finditer(text):
        phrase = m.group(1).strip()
        if not phrase:
            continue

        low = phrase.lower()

        if low in known_terms_lower:
            continue
        if len(phrase) < 3:
            continue
        if low in _STOP_TERMS:
            continue

        has_upper = any(ch.isupper() for ch in phrase)
        has_digit = any(ch.isdigit() for ch in phrase)
        has_symbol = any(ch in ".#+-_" for ch in phrase)

        if not (has_upper or has_digit or has_symbol):
            continue

        if low in seen:
            continue
        seen.add(low)
        candidates.append(phrase)

    return candidates


def _merge_examples(
    existing: list[str], new: Sequence[str], *, max_examples: int
) -> list[str]:
    out = list(existing)
    seen = {e.strip().lower() for e in out if isinstance(e, str)}

    for ex in new:
        ex = (ex or "").strip()
        if not ex:
            continue
        key = ex.lower()
        if key in seen:
            continue
        out.append(ex)
        seen.add(key)
        if len(out) >= max_examples:
            break

    return out


def record_unknown_terms_from_pages(
    db_path: str | Path,
    pages: Sequence[str],
    *,
    known_terms_lower: set[str],
    max_examples_per_term: int = 2,
    max_terms_per_page: int = 50,
) -> None:
    """
    Registra términos candidatos desconocidos en SQLite.

    Importante:
    - incrementa count por número de apariciones del término en el texto (no +1 fijo).
    """
    init_db(db_path)

    term_counts: dict[str, int] = {}
    term_examples: dict[str, list[str]] = {}

    for page_text in pages:
        if not page_text:
            continue

        candidates = extract_candidate_terms(
            page_text, known_terms_lower=known_terms_lower
        )
        if not candidates:
            continue

        candidates = candidates[:max_terms_per_page]

        for term in candidates:
            # filtro básico: evita números puros
            if term.replace(" ", "").isdigit():
                continue

            escaped = re.escape(term)
            pattern = re.compile(rf"(?<!\w){escaped}(?!\w)", flags=re.IGNORECASE)
            occurrences = len(pattern.findall(page_text))
            if occurrences <= 0:
                continue

            term_counts[term] = term_counts.get(term, 0) + occurrences

            examples = _extract_examples_for_term(
                page_text, term, max_examples=max_examples_per_term
            )
            if examples:
                if term not in term_examples:
                    term_examples[term] = []
                term_examples[term] = _merge_examples(
                    term_examples[term], examples, max_examples=5
                )

    for term, inc in term_counts.items():
        upsert_observation(
            db_path, term, term_examples.get(term, []), max_examples=5, increment_by=inc
        )


def _extract_examples_for_term(text: str, term: str, *, max_examples: int) -> list[str]:
    out: list[str] = []
    term_low = term.lower()

    for line in text.splitlines():
        if term_low in line.lower():
            cleaned = " ".join(line.strip().split())
            if cleaned:
                out.append(cleaned)
                if len(out) >= max_examples:
                    break

    return out
