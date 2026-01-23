from __future__ import annotations

from pathlib import Path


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
        return  # ya existe

    # añadimos con newline limpio
    if lines and lines[-1].strip() != "":
        lines.append("")
    lines.append(canonical)

    skills_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def add_alias(skills_path: str | Path, canonical: str, alias: str) -> None:
    """
    Añade un alias a una canónica existente en skills.txt:
      Canonica|alias1|alias2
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
            out.append(line)  # ya está
            continue

        new_line = can + "|" + "|".join(aliases + [alias])
        out.append(new_line)

    if not found:
        raise ValueError(f"La canónica '{canonical}' no existe en skills.txt")

    skills_path.write_text("\n".join(out) + "\n", encoding="utf-8")
