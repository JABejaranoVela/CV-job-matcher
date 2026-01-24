from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests


class AdzunaApiError(RuntimeError):
    """Error al llamar a la API de Adzuna (HTTP o respuesta inesperada)."""


@dataclass(frozen=True)
class AdzunaJob:
    id: str
    title: str
    company: str | None
    location: str | None
    created: str | None
    redirect_url: str | None
    description: str | None


class AdzunaClient:
    """
    Cliente mínimo para Adzuna "Search ads".
    Doc oficial: /v1/api/jobs/{country}/search/{page}  :contentReference[oaicite:0]{index=0}
    """

    BASE_URL = "https://api.adzuna.com/v1/api"

    def __init__(self, app_id: str, app_key: str, *, timeout: int = 20) -> None:
        self.app_id = (app_id or "").strip()
        self.app_key = (app_key or "").strip()
        self.timeout = timeout

        if not self.app_id or not self.app_key:
            raise ValueError("AdzunaClient requiere app_id y app_key (no vacíos).")

    def _get(self, path: str, *, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.BASE_URL}{path}"
        headers = {"Accept": "application/json"}

        r = requests.get(url, params=params, headers=headers, timeout=self.timeout)
        if r.status_code >= 400:
            raise AdzunaApiError(
                f"Adzuna API error {r.status_code} on {path}: {r.text[:5000]}"
            )
        try:
            return r.json()
        except Exception as e:  # pragma: no cover
            raise AdzunaApiError(f"Respuesta no-JSON de Adzuna en {path}: {e}") from e

    def search_jobs(
        self,
        *,
        country: str = "es",
        what: str,
        where: str | None = None,
        page: int = 1,
        results_per_page: int = 30,
    ) -> list[AdzunaJob]:
        """
        Busca ofertas con keywords (what) y ubicación opcional (where).
        """
        what = (what or "").strip()
        if not what:
            return []

        page = max(1, int(page))
        results_per_page = max(1, min(50, int(results_per_page)))

        params: dict[str, Any] = {
            "app_id": self.app_id,
            "app_key": self.app_key,
            "results_per_page": results_per_page,
            "what": what,
            "content-type": "application/json",
        }
        if where and where.strip():
            params["where"] = where.strip()

        data = self._get(f"/jobs/{country}/search/{page}", params=params)
        results = data.get("results")
        if not isinstance(results, list):
            return []

        out: list[AdzunaJob] = []
        for it in results:
            if not isinstance(it, dict):
                continue

            job_id = str(it.get("id") or "").strip()
            title = str(it.get("title") or "").strip()

            company = None
            comp = it.get("company")
            if isinstance(comp, dict):
                company = comp.get("display_name")

            location = None
            loc = it.get("location")
            if isinstance(loc, dict):
                location = loc.get("display_name")

            created = it.get("created") if isinstance(it.get("created"), str) else None
            redirect_url = (
                it.get("redirect_url")
                if isinstance(it.get("redirect_url"), str)
                else None
            )
            description = (
                it.get("description")
                if isinstance(it.get("description"), str)
                else None
            )

            if job_id and title:
                out.append(
                    AdzunaJob(
                        id=job_id,
                        title=title,
                        company=company,
                        location=location,
                        created=created,
                        redirect_url=redirect_url,
                        description=description,
                    )
                )

        return out
