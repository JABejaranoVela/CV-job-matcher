from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cv_job_matcher.catalog_observer import approve_observation
from cv_job_matcher.skills_catalog import (
    add_alias,
    add_canonical,
    cleanup_backup,
    create_backup,
    restore_backup,
)


@dataclass(frozen=True)
class ApproveResult:
    term: str
    approved_as: str  # "canonical" | "alias"
    approved_canonical: str


class ApproveTermError(RuntimeError):
    """Error de caso de uso al aprobar un término."""


def approve_term(
    *,
    db_path: str | Path,
    skills_path: str | Path,
    term: str,
    mode: str,  # "canonical" o "alias"
    canonical_name: str | None = None,
    target_canonical: str | None = None,
    pdf_hash: str | None = None,  # NUEVO (para log)
) -> ApproveResult:
    """
    Caso de uso: aprobar un término observado y consolidarlo en el catálogo.

    Garantía principal (compensación):
    - Si se modifica skills.txt pero falla el UPDATE en SQLite, se restaura skills.txt desde backup.

    Orden:
    0) backup de skills.txt
    1) modificar skills.txt (canónica o alias)
    2) marcar aprobado en SQLite (y ahora también loguear)
    3) limpiar backup

    Nota: no existe transacción real entre archivo y SQLite; esto es un patrón de compensación.
    """
    db_path = Path(db_path)
    skills_path = Path(skills_path)

    term = (term or "").strip()
    if not term:
        raise ApproveTermError("El término a aprobar está vacío.")

    if mode not in {"canonical", "alias"}:
        raise ApproveTermError("mode debe ser 'canonical' o 'alias'.")

    backup_path: Path | None = None

    try:
        # 0) Backup del archivo antes de tocarlo
        backup_path = create_backup(skills_path)

        # 1) Modificar catálogo (skills.txt)
        if mode == "canonical":
            canonical = (canonical_name or "").strip()
            if not canonical:
                raise ApproveTermError("Nombre canónico vacío.")
            add_canonical(skills_path, canonical)

            # 2) Marcar aprobado en SQLite + escribir log
            approve_observation(
                db_path,
                term,
                approved_as="canonical",
                approved_canonical=canonical,
                pdf_hash=pdf_hash,
            )

            return ApproveResult(
                term=term, approved_as="canonical", approved_canonical=canonical
            )

        # mode == "alias"
        canonical = (target_canonical or "").strip()
        if not canonical:
            raise ApproveTermError("Canónica destino vacía.")
        add_alias(skills_path, canonical, term)

        approve_observation(
            db_path,
            term,
            approved_as="alias",
            approved_canonical=canonical,
            pdf_hash=pdf_hash,
        )

        return ApproveResult(
            term=term, approved_as="alias", approved_canonical=canonical
        )

    except Exception as e:
        # Compensación: si ya tocamos el archivo y luego falló DB (o lo que sea),
        # restauramos desde el backup.
        if backup_path is not None:
            try:
                restore_backup(skills_path, backup_path)
            except Exception as restore_err:
                raise ApproveTermError(
                    f"Falló la aprobación: {e}. Además no se pudo restaurar el backup: {restore_err}"
                ) from e

        # Envolvemos con error de caso de uso
        raise ApproveTermError(str(e)) from e

    finally:
        # Limpieza best-effort
        if backup_path is not None:
            cleanup_backup(backup_path)
