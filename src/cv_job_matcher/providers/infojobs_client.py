from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

import requests


class InfoJobsApiError(RuntimeError):
    """Error de API (HTTP) al llamar a InfoJobs."""


@dataclass(frozen=True)
class OfferSummary:
    id: str
    title: str
    company: str | None
    province: str | None
    city: str | None
    link: str | None


@dataclass(frozen=True)
class OfferDetail:
    id: str
    title: str
    description: str
    requirements: str
    link: str | None


class InfoJobsClient:
    """
    Cliente mínimo para InfoJobs (REST):
    - GET /api/1/offer           (listado/búsqueda)
    - GET /api/7/offer/{offerId} (detalle)
    """

    BASE_URL = "https://api.infojobs.net/api"

    def __init__(
        self, client_id: str, client_secret: str, *, timeout: int = 20
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.timeout = timeout

    def _auth_header(self) -> str:
        # Authorization: Basic base64(client_id:client_secret)
        raw = f"{self.client_id}:{self.client_secret}".encode("utf-8")
        token = base64.b64encode(raw).decode("ascii")
        return f"Basic {token}"

    def _get(
        self, path: str, *, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        url = f"{self.BASE_URL}{path}"
        headers = {
            "Authorization": self._auth_header(),
            "Accept": "application/json",
        }
        r = requests.get(url, headers=headers, params=params, timeout=self.timeout)
        if r.status_code >= 400:
            body = r.text[:5000]
            raise InfoJobsApiError(
                f"InfoJobs API error {r.status_code} on {path}: {body}"
            )
        return r.json()

    def search_offers(self, q: str, *, limit: int = 50) -> list[OfferSummary]:
        """
        Busca ofertas por keyword 'q' usando GET /api/1/offer.
        Documentación: operation offer-list-1. :contentReference[oaicite:3]{index=3}
        """
        q = (q or "").strip()
        if not q:
            return []

        data = self._get("/1/offer", params={"q": q})
        items = data.get("items")
        if not isinstance(items, list):
            items = data.get("offers") if isinstance(data.get("offers"), list) else []

        out: list[OfferSummary] = []
        for it in items[: max(0, int(limit))]:
            if not isinstance(it, dict):
                continue

            offer_id = str(it.get("id") or it.get("offerId") or "").strip()
            title = str(it.get("title") or it.get("position") or "").strip()

            company = None
            author = it.get("author")
            if isinstance(author, dict):
                company = author.get("name") or author.get("corporateName")
            if not company and isinstance(it.get("company"), str):
                company = it.get("company")

            province = None
            city = None
            prov = it.get("province")
            if isinstance(prov, dict):
                province = prov.get("value") or prov.get("name")
            elif isinstance(prov, str):
                province = prov

            cty = it.get("city")
            if isinstance(cty, dict):
                city = cty.get("value") or cty.get("name")
            elif isinstance(cty, str):
                city = cty

            link = it.get("link") if isinstance(it.get("link"), str) else None

            if offer_id and title:
                out.append(
                    OfferSummary(
                        id=offer_id,
                        title=title,
                        company=company,
                        province=province,
                        city=city,
                        link=link,
                    )
                )

        return out

    def get_offer_detail(self, offer_id: str) -> OfferDetail:
        """
        Obtiene detalle de oferta usando GET /api/7/offer/{offerId}.
        Documentación: operation offer-get-7. :contentReference[oaicite:4]{index=4}
        """
        offer_id = (offer_id or "").strip()
        if not offer_id:
            raise ValueError("offer_id vacío")

        data = self._get(f"/7/offer/{offer_id}")

        title = str(data.get("title") or "").strip()
        link = data.get("link") if isinstance(data.get("link"), str) else None

        description = ""
        if isinstance(data.get("description"), str):
            description = data["description"]
        elif isinstance(data.get("jobDescription"), str):
            description = data["jobDescription"]

        requirements = ""
        if isinstance(data.get("requirements"), str):
            requirements = data["requirements"]
        elif isinstance(data.get("minRequirements"), str):
            requirements = data["minRequirements"]

        return OfferDetail(
            id=offer_id,
            title=title or offer_id,
            description=description or "",
            requirements=requirements or "",
            link=link,
        )
