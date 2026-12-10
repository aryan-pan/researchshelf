"""Funding: who has funded work like this. Searches public award databases
— NIH RePORTER and the NSF Award Search — for funded projects matching a
project's keywords, so a researcher can see programmes, amounts and
investigators before writing an application. Fail-soft: a service that
doesn't answer contributes nothing."""

import logging
from concurrent.futures import ThreadPoolExecutor

import httpx

logger = logging.getLogger(__name__)

NIH_URL = "https://api.reporter.nih.gov/v2/projects/search"
NSF_URL = "https://api.nsf.gov/services/v1/awards.json"
NSF_FIELDS = ("id,title,agency,awardeeName,piFirstName,piLastName,fundsObligatedAmt,"
              "startDate,expDate,fundProgramName,abstractText")


# RePORTER also lists these HHS and VA agencies, which are not NIH institutes.
_HHS_NOT_NIH = {"VA", "AHRQ", "CDC", "FDA", "ACF", "HRSA", "SAMHSA", "IHS", "CMS", "ACL"}


def _post_nih(body: dict, timeout: float) -> dict | None:
    try:
        resp = httpx.post(NIH_URL, json=body, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        logger.info("NIH RePORTER search failed: %s", exc)
        return None


def _get_nsf(params: dict, timeout: float) -> dict | None:
    try:
        resp = httpx.get(NSF_URL, params=params, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        logger.info("NSF award search failed: %s", exc)
        return None


def _snippet(text: str | None, limit: int = 400) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def parse_nih(payload: dict | None) -> list[dict]:
    out = []
    for item in (payload or {}).get("results") or []:
        pis = item.get("principal_investigators") or []
        org = item.get("organization") or {}
        agency = (item.get("agency_ic_admin") or {}).get("abbreviation") or "NIH"
        number = item.get("project_num") or ""
        out.append({
            "source": "nih",
            "funder": agency if agency in _HHS_NOT_NIH or agency == "NIH" else f"NIH {agency}",
            "id": number,
            "title": (item.get("project_title") or "").strip(),
            "investigators": [p.get("full_name", "").strip() for p in pis if p.get("full_name")],
            "organization": org.get("org_name") or "",
            "amount": item.get("award_amount"),
            "currency": "USD",
            "year": item.get("fiscal_year"),
            "start": (item.get("project_start_date") or "")[:10],
            "end": (item.get("project_end_date") or "")[:10],
            "programme": item.get("activity_code") or "",
            "abstract": _snippet(item.get("abstract_text")),
            "url": item.get("project_detail_url")
            or (f"https://reporter.nih.gov/project-details/{item['appl_id']}"
                if item.get("appl_id") else ""),
        })
    return [r for r in out if r["title"]]


def _nsf_date(value: str | None) -> str:
    """NSF dates are MM/DD/YYYY."""
    parts = (value or "").split("/")
    return f"{parts[2]}-{parts[0]}-{parts[1]}" if len(parts) == 3 else ""


def parse_nsf(payload: dict | None) -> list[dict]:
    awards = ((payload or {}).get("response") or {}).get("award") or []
    out = []
    for item in awards:
        pi = " ".join(x for x in (item.get("piFirstName"), item.get("piLastName")) if x)
        amount = item.get("fundsObligatedAmt")
        try:
            amount = int(float(amount)) if amount not in (None, "") else None
        except ValueError:
            amount = None
        start = _nsf_date(item.get("startDate"))
        out.append({
            "source": "nsf",
            "funder": "NSF",
            "id": item.get("id") or "",
            "title": (item.get("title") or "").strip(),
            "investigators": [pi] if pi else [],
            "organization": item.get("awardeeName") or "",
            "amount": amount,
            "currency": "USD",
            "year": int(start[:4]) if start[:4].isdigit() else None,
            "start": start,
            "end": _nsf_date(item.get("expDate")),
            "programme": item.get("fundProgramName") or "",
            "abstract": _snippet(item.get("abstractText")),
            "url": f"https://www.nsf.gov/awardsearch/showAward?AWD_ID={item['id']}"
            if item.get("id") else "",
        })
    return [r for r in out if r["title"]]


def _nsf_search(query: str, limit: int, timeout: float) -> dict | None:
    """NSF reads spaces as OR, so a phrase is tried quoted first (on topic),
    then unquoted when the exact phrase finds nothing."""
    params = {"printFields": NSF_FIELDS, "rpp": limit}
    if " " in query:
        found = _get_nsf({**params, "keyword": f'"{query}"'}, timeout)
        if found is None or parse_nsf(found):
            return found
    return _get_nsf({**params, "keyword": query}, timeout)


def search(query: str, sources: list[str], limit: int = 15, timeout: float = 15) -> list[dict]:
    """Funded awards matching ``query`` from the enabled sources, each in
    its service's relevance order, interleaved."""
    query = " ".join(query.split())[:300]
    if len(query) < 3:
        return []
    jobs = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        if "nih" in sources:
            jobs["nih"] = pool.submit(_post_nih, {
                "criteria": {"advanced_text_search": {
                    "operator": "and", "search_field": "projecttitle,terms,abstracttext",
                    "search_text": query}},
                "include_fields": ["ApplId", "ProjectNum", "ProjectTitle", "PrincipalInvestigators",
                                   "Organization", "AwardAmount", "FiscalYear", "ProjectStartDate",
                                   "ProjectEndDate", "ActivityCode", "AbstractText",
                                   "AgencyIcAdmin", "ProjectDetailUrl"],
                "limit": limit,
            }, timeout)
        if "nsf" in sources:
            jobs["nsf"] = pool.submit(_nsf_search, query, limit, timeout)
        lists = [
            parse_nih(jobs["nih"].result()) if "nih" in jobs else [],
            parse_nsf(jobs["nsf"].result()) if "nsf" in jobs else [],
        ]
    merged, seen = [], set()
    for i in range(max((len(x) for x in lists), default=0)):
        for results in lists:
            if i < len(results):
                key = results[i]["title"].lower()
                if key not in seen:
                    seen.add(key)
                    merged.append(results[i])
    return merged
