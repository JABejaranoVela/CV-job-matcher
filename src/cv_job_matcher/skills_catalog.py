from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


def _atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """
    Escritura atómica:
    - escribe en un temporal en el mismo directorio
    - fsync
    - os.replace() para swap atómico
    """
    path.parent.mkdir(parents=True, exist_ok=True)

    if text and not text.endswith("\n"):
        text += "\n"

    fd, tmp_path = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def create_backup(skills_path: str | Path) -> Path:
    """
    Crea un backup temporal de skills.txt y devuelve su Path.
    """
    skills_path = Path(skills_path)

    if not skills_path.exists():
        raise FileNotFoundError(f"No existe skills.txt en: {skills_path}")

    # Backup único (evita colisiones)
    fd, tmp = tempfile.mkstemp(
        prefix=skills_path.name + ".", suffix=".bak", dir=str(skills_path.parent)
    )
    os.close(fd)
    backup_path = Path(tmp)

    shutil.copy2(skills_path, backup_path)
    return backup_path


def restore_backup(skills_path: str | Path, backup_path: str | Path) -> None:
    """
    Restaura skills.txt desde backup (escritura atómica).
    """
    skills_path = Path(skills_path)
    backup_path = Path(backup_path)

    if not backup_path.exists():
        raise FileNotFoundError(f"No existe el backup: {backup_path}")

    content = backup_path.read_text(encoding="utf-8")
    _atomic_write_text(skills_path, content)


def cleanup_backup(backup_path: str | Path) -> None:
    """
    Limpieza best-effort del backup temporal.
    """
    backup_path = Path(backup_path)
    if backup_path.exists():
        try:
            backup_path.unlink()
        except OSError:
            pass


def add_canonical(skills_path: str | Path, canonical: str) -> None:
    """
    Añade una canónica nueva al final de skills.txt si no existe ya.
    """
    skills_path = Path(skills_path)
    canonical = canonical.strip()
    if not canonical:
        raise ValueError("canonical vacío")

    if not skills_path.exists():
        raise FileNotFoundError(f"No existe skills.txt en: {skills_path}")

    lines = skills_path.read_text(encoding="utf-8").splitlines()
    existing_canonicals = set()

    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        first = s.split("|", 1)[0].strip()
        existing_canonicals.add(first.lower())

    if canonical.lower() in existing_canonicals:
        return

    # añadimos con newline limpio
    if lines and lines[-1].strip() != "":
        lines.append("")
    lines.append(canonical)

    _atomic_write_text(skills_path, "\n".join(lines), encoding="utf-8")


def add_alias(skills_path: str | Path, canonical: str, alias: str) -> None:
    """
    Añade un alias a una canónica existente en skills.txt.
    Si el alias ya está, no hace nada.
    """
    skills_path = Path(skills_path)
    canonical = canonical.strip()
    alias = alias.strip()

    if not canonical:
        raise ValueError("canonical vacío")
    if not alias:
        raise ValueError("alias vacío")

    if not skills_path.exists():
        raise FileNotFoundError(f"No existe skills.txt en: {skills_path}")

    lines = skills_path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    found = False

    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            out.append(line)
            continue

        parts = [p.strip() for p in s.split("|")]
        can = parts[0]

        if can.lower() != canonical.lower():
            out.append(line)
            continue

        found = True
        aliases = parts[1:]
        aliases_lower = {a.lower() for a in aliases}

        if alias.lower() in aliases_lower or alias.lower() == can.lower():
            out.append(line)
            continue

        new_line = can + "|" + "|".join(aliases + [alias])
        out.append(new_line)

    if not found:
        raise ValueError(f"La canónica '{canonical}' no existe en skills.txt")

    _atomic_write_text(skills_path, "\n".join(out), encoding="utf-8")
