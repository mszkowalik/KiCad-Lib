"""Invoice validation and Polish MF VAT White List checks.

Replaces the local `7sigma.py kontrola` script with server-side validation for:
  - KSeF FA(3) XML files (from the KSeF inbox or uploaded directly),
  - PDF invoices (text extracted with PyMuPDF),
  - structured invoice fields / plain text.

Checks performed:
  1. Polish NIP checksum (weights 6,5,7,2,3,4,5,6,7 mod 11) for seller & buyer.
  2. Mix-up detection between our companies (7Sigma NIP 8513262910 vs 9Sigma
     NIP 8513315635 — both share Szczecińska 2G, only 9Sigma is a sp. z o.o.).
  3. Ministry of Finance VAT White List (`wl-api.mf.gov.pl`) with a daily
     in-memory cache: `statusVat` ("Czynny"), registered name, and bank account
     verification against `accountNumbers`.
  4. FA(3) XML arithmetic: line `qty * unit_net == net`, sum of positions vs
     `P_15`, and `net + vat == gross` on header totals.
"""
from __future__ import annotations

import calendar
import re
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy.orm import Session

from .. import models as M
from .invoicing.amounts import d2
from .ksef import parse as ksef_parse

WL_API_URL = "https://wl-api.mf.gov.pl/api/search/nip/{nip}"
WL_TIMEOUT_S = 10.0

_SP_Z_OO_RE = re.compile(r"sp\.?\s*z\s*o\.?\s*o|spółka z ograniczoną", re.I)
_BUYER_WORDS = re.compile(r"nabywca|odbiorca|buyer|bill(?:ed)? to|sold to|customer|purchaser|klient", re.I)
_SELLER_WORDS = re.compile(r"sprzedawca|wystawca|seller|sold by|supplier|vendor|dostawca", re.I)
_NIP_TOKEN_RE = re.compile(r"(?<![\d])(\d{3}[- ]?\d{3}[- ]?\d{2}[- ]?\d{2}|\d{3}[- ]?\d{2}[- ]?\d{2}[- ]?\d{3})(?![\d])")
_BANK_ACCOUNT_RE = re.compile(r"(?:PL)?\s*\d{2}(?:\s?\d{4}){6}", re.I)
_DEFAULT_ADDRESS_RE = re.compile(r"szczeci[nń]ska\s*2\s*g", re.I)

_MONTHS_PARSE = {
    "stycz": 1, "lut": 2, "mar": 3, "kwie": 4, "maj": 5, "czerw": 6, "lip": 7, "sierp": 8,
    "wrze": 9, "paźdz": 10, "pazdz": 10, "listop": 11, "grud": 12,
    "jan": 1, "feb": 2, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

_DOC_KINDS = [
    ("proforma", re.compile(r"pro[\s_-]?forma", re.I)),
    ("korekta", re.compile(r"korygując|korekt|credit note", re.I)),
    ("nota", re.compile(r"\bnota\b|nota (?:księgowa|obciążeniowa|uznaniowa|odsetkowa)|debit note", re.I)),
    ("polisa", re.compile(r"polis|ubezpiecz|insurance", re.I)),
    ("leasing", re.compile(r"leasing|harmonogram|umow[ay] leasingu", re.I)),
    ("wezwanie", re.compile(r"wezwanie do zapłaty|ponaglenie|przypomnienie o (?:płatności|zaległ)|payment reminder", re.I)),
    ("celne", re.compile(r"zgłoszeni[ea] celne|\bzc429\b|\bzcx\d*|\bsad\b|customs|odprawa celna|komunikat ie", re.I)),
    ("faktura", re.compile(r"faktur|invoice|rachunek|receipt|paragon|\bfv\b", re.I)),
    ("potwierdzenie", re.compile(r"potwierdzenie (?:zapłaty|przelewu|wpłaty)|payment confirmation|statement|saldo", re.I)),
    ("umowa", re.compile(r"\bumow|\baneks|contract|agreement", re.I)),
]
_NOT_A_DOC = re.compile(
    r"regulamin|terms of service|privacy policy|polityk\w* prywatno|newsletter|katalog|datasheet|instrukcj"
    r"|warunki|(?<![a-z])owu?(?![a-z])|ogólne warunki|ankieta|oświadczen|o_wiadczen|szczeg\w*[ _]?informacj|prawo odst"
    r"|prawo_odst|podpisywanie|packing.?list|wydruk.?rejestru",
    re.I,
)


@dataclass(frozen=True)
class CompanyProfile:
    key: str
    nip: str
    name_re: re.Pattern[str]
    is_sp_z_oo: bool
    address_l1: str


_DEFAULT_COMPANIES: tuple[CompanyProfile, ...] = (
    CompanyProfile(
        key="7sigma",
        nip="8513262910",
        name_re=re.compile(r"7\s?sigma", re.I),
        is_sp_z_oo=False,
        address_l1="Szczecińska 2G",
    ),
    CompanyProfile(
        key="9sigma",
        nip="8513315635",
        name_re=re.compile(r"9\s?sigma", re.I),
        is_sp_z_oo=True,
        address_l1="Szczecińska 2G",
    ),
)


def _name_pattern(key: str, name: str) -> re.Pattern[str]:
    k = (key or "").strip().lower()
    if k == "7sigma":
        return re.compile(r"7\s?sigma", re.I)
    if k == "9sigma":
        return re.compile(r"9\s?sigma", re.I)
    token = re.escape((name or key or "").strip())
    return re.compile(token, re.I) if token else re.compile(r"(?!)")


def load_companies(db: Session | None) -> list[CompanyProfile]:
    """Our companies from Postgres, with the built-in 7Sigma/9Sigma profiles
    as fallback when no DB session or rows are present."""
    if db is None:
        return list(_DEFAULT_COMPANIES)
    rows = db.query(M.Company).all()
    out: list[CompanyProfile] = []
    seen_nips: set[str] = set()
    for c in rows:
        nip = normalize_nip(c.nip)
        if not nip:
            continue
        legal = c.legal_name or c.name or ""
        out.append(CompanyProfile(
            key=(c.key or c.name or nip).lower(),
            nip=nip,
            name_re=_name_pattern(c.key or "", c.name or ""),
            is_sp_z_oo=bool(_SP_Z_OO_RE.search(legal)),
            address_l1=c.address_l1 or "",
        ))
        seen_nips.add(nip)
    for d in _DEFAULT_COMPANIES:
        if d.nip not in seen_nips:
            out.append(d)
    return out


# --------------------------------------------------------------- NIP & accounts

def normalize_nip(raw: str | None) -> str:
    s = re.sub(r"[^0-9A-Za-z]", "", raw or "").upper()
    if s.startswith("PL") and len(s) == 12 and s[2:].isdigit():
        return s[2:]
    return re.sub(r"\D", "", raw or "")


def valid_nip(nip: str | None) -> bool:
    """Polish 10-digit NIP checksum (weights 6,5,7,2,3,4,5,6,7 mod 11)."""
    n = normalize_nip(nip)
    if len(n) != 10 or not n.isdigit():
        return False
    weights = (6, 5, 7, 2, 3, 4, 5, 6, 7)
    return sum(int(d) * w for d, w in zip(n, weights)) % 11 == int(n[9])


def normalize_account(raw: str | None) -> str:
    s = re.sub(r"\s+", "", raw or "").upper()
    if s.startswith("PL"):
        s = s[2:]
    return re.sub(r"\D", "", s)


def extract_bank_accounts(text: str) -> list[str]:
    found = {normalize_account(m.group(0)) for m in _BANK_ACCOUNT_RE.finditer(text or "")}
    return sorted(a for a in found if len(a) == 26)


# --------------------------------------------------------------- MF White List

_WL_LOCK = threading.Lock()
_WL_CACHE: dict[tuple[str, str], dict] = {}


def clear_whitelist_cache() -> None:
    with _WL_LOCK:
        _WL_CACHE.clear()


def _parse_date(on_date: date | str | None) -> str:
    if on_date is None or on_date == "":
        return date.today().isoformat()
    if isinstance(on_date, date):
        return on_date.isoformat()
    return date.fromisoformat(str(on_date).strip()[:10]).isoformat()


def whitelist_lookup(nip: str, *, on_date: date | str | None = None, use_cache: bool = True) -> dict:
    """Query the Polish MF VAT White List for `nip` on `on_date` (default today).

    Caches successful answers per `(nip, YYYY-MM-DD)` in memory. Transient
    network / 5xx failures are NOT cached and return `error` instead of raising.
    """
    clean = normalize_nip(nip)
    day = _parse_date(on_date)
    if not valid_nip(clean):
        return {"nip": clean, "date": day, "found": False, "error": "invalid NIP checksum", "cached": False}

    key = (clean, day)
    if use_cache:
        with _WL_LOCK:
            hit = _WL_CACHE.get(key)
            if hit is not None:
                return {**hit, "cached": True}

    url = WL_API_URL.format(nip=clean)
    try:
        r = httpx.get(url, params={"date": day}, timeout=WL_TIMEOUT_S,
                      headers={"Accept": "application/json", "User-Agent": "Henry/1.0"})
    except httpx.HTTPError as e:
        return {"nip": clean, "date": day, "found": None, "error": f"MF White List unreachable: {e}", "cached": False}

    if r.status_code >= 500:
        return {"nip": clean, "date": day, "found": None,
                "error": f"MF White List returned HTTP {r.status_code}", "cached": False}

    try:
        payload = r.json()
    except ValueError:
        return {"nip": clean, "date": day, "found": None,
                "error": f"MF White List returned non-JSON (HTTP {r.status_code})", "cached": False}

    if r.status_code != 200:
        msg = payload.get("message") if isinstance(payload, dict) else r.text[:200]
        return {"nip": clean, "date": day, "found": False,
                "error": f"MF White List HTTP {r.status_code}: {msg}", "cached": False}

    result = (payload.get("result") or {}) if isinstance(payload, dict) else {}
    subject = result.get("subject")
    if not subject:
        entry = {
            "nip": clean, "date": day, "found": False, "name": None,
            "status_vat": None, "account_numbers": [],
            "request_id": result.get("requestId"),
        }
    else:
        entry = {
            "nip": clean, "date": day, "found": True,
            "name": subject.get("name"),
            "status_vat": subject.get("statusVat"),
            "account_numbers": [normalize_account(a) for a in (subject.get("accountNumbers") or []) if a],
            "request_id": result.get("requestId"),
        }

    if use_cache:
        with _WL_LOCK:
            # Drop entries from previous days so cache stays bounded
            for old_k in [k for k in _WL_CACHE if k[1] != day]:
                _WL_CACHE.pop(old_k, None)
            _WL_CACHE[key] = entry
    return {**entry, "cached": False}


def _apply_whitelist_checks(
    nips_to_check: list[str],
    bank_accounts: list[str],
    *,
    on_date: date | str | None,
    problems: list[str],
    warnings: list[str],
) -> tuple[dict[str, dict], list[dict]]:
    wl_map: dict[str, dict] = {}
    acct_checks: list[dict] = []
    for n in dict.fromkeys(normalize_nip(x) for x in nips_to_check if x):
        if not valid_nip(n):
            continue
        bl = whitelist_lookup(n, on_date=on_date)
        wl_map[n] = bl
        if bl.get("error"):
            warnings.append(f"nie udało się sprawdzić NIP {n} na białej liście MF: {bl['error']}")
            continue
        if not bl.get("found"):
            warnings.append(f"NIP sprzedawcy {n} nie figuruje w wykazie podatników VAT")
            continue
        if bl.get("status_vat") != "Czynny":
            problems.append(f"sprzedawca {n} ma status VAT „{bl.get('status_vat')}”")
        wl_accounts = set(bl.get("account_numbers") or [])
        for acc in bank_accounts:
            nr = normalize_account(acc)
            if len(nr) != 26:
                continue
            on_wl = nr in wl_accounts if wl_accounts else None
            acct_checks.append({"nip": n, "account": nr, "on_whitelist": on_wl})
            if wl_accounts and not on_wl:
                warnings.append(f"rachunek {nr} z dokumentu nie jest na białej liście sprzedawcy {n}")
    return wl_map, acct_checks


# --------------------------------------------------------------- company mix-up

def _check_party_company_mixup(
    role_label: str,
    nip: str,
    name: str,
    companies: list[CompanyProfile],
    problems: list[str],
) -> CompanyProfile | None:
    by_nip = {c.nip: c for c in companies}
    clean = normalize_nip(nip)
    comp = by_nip.get(clean)
    if comp is None:
        return None
    low = (name or "").lower()
    for other in companies:
        if other.key == comp.key:
            continue
        if other.name_re.search(low) and not comp.name_re.search(low):
            problems.append(
                f"NIP {role_label} {clean} należy do {comp.key}, a nazwa {role_label} to „{name}” ({other.key})"
            )
    if not comp.is_sp_z_oo and _SP_Z_OO_RE.search(low):
        problems.append(
            f"NIP {comp.key} ({clean}) przy nazwie spółki z o.o.: „{name}”"
        )
    return comp


# --------------------------------------------------------------- text / PDF helpers

def _date_from_text(t) -> tuple[str | None, str | None]:
    if t is None or t == "":
        return None, None
    if isinstance(t, (int, float)):
        return (date(1899, 12, 30) + timedelta(days=int(t))).isoformat(), None
    s = str(t).strip().lower()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        y, mo, d = map(int, m.groups())
        try:
            return date(y, mo, d).isoformat(), None
        except ValueError:
            return date(y, mo, calendar.monthrange(y, mo)[1]).isoformat(), f"na dokumencie nieistniejąca data {m.group(0)}"
    m = re.search(r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})", s)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat(), None
        except ValueError:
            return None, None
    m = re.search(r"(\d{1,2})\s+([a-ząćęłńóśźż]+)\s+(\d{4})", s)
    if m:
        for k, v in _MONTHS_PARSE.items():
            if m.group(2).startswith(k):
                try:
                    return date(int(m.group(3)), v, int(m.group(1))).isoformat(), None
                except ValueError:
                    return None, None
    return None, None


def _issue_date_from_text(text: str) -> str | None:
    for pat in (
        r"data wystawienia[^\n\d]{0,40}",
        r"(?:invoice|issue|issued) date[^\n\d]{0,20}",
        r"date of issue[^\n\d]{0,20}",
        r"wystawion[ao][^\n\d]{0,20}",
        r"date issued[^\n\d]{0,20}",
    ):
        m = re.search(pat + r"(.{0,40})", text, re.I)
        if m:
            d, _ = _date_from_text(m.group(1))
            if d:
                return d
    return None


def _doc_kind_from_text(text: str, filename: str = "") -> str | None:
    if filename and _NOT_A_DOC.search(filename.lower()):
        return None
    head = (text[:4000] + " " + filename).lower()
    for kind, pat in _DOC_KINDS:
        if pat.search(head):
            return kind
    return None


def _nips_in_text(text: str) -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []
    for i, line in enumerate(text.splitlines()):
        for m in _NIP_TOKEN_RE.finditer(line):
            out.append((i, m.start(), re.sub(r"\D", "", m.group(1))))
    return out


def _nip_role(lines: list[str], line_idx: int, col: int) -> str | None:
    fallback: str | None = None
    for i in range(line_idx, max(-1, line_idx - 40), -1):
        hits = [(m.start(), "buyer") for m in _BUYER_WORDS.finditer(lines[i])]
        hits += [(m.start(), "seller") for m in _SELLER_WORDS.finditer(lines[i])]
        if i == line_idx:
            hits = [x for x in hits if x[0] < col]
        if not hits:
            continue
        best_col, best_role = min(hits, key=lambda x: abs(x[0] - col))
        if abs(best_col - col) <= 30:
            return best_role
        if fallback is None:
            fallback = best_role
    return fallback


def _window_around(lines: list[str], line_idx: int, col: int, up: int = 7, width: int = 70) -> str:
    line = lines[line_idx]
    labels = [m.start() for m in re.finditer(r"nip|vat|tax", line, re.I)]
    start = max([e for e in labels if e < col] or [max(0, col - 8)])
    end = min([e for e in labels if e > col + 10] or [start + width])
    start = max(0, start - 2)
    return "\n".join(x[start:end] for x in lines[max(0, line_idx - up):line_idx + 1])


def _classify_text(text: str, companies: list[CompanyProfile]) -> tuple[str | None, str | None, str | None]:
    by_nip = {c.nip: c.key for c in companies}
    lines = text.splitlines()
    ours = [(i, k, n) for i, k, n in _nips_in_text(text) if n in by_nip]
    if not ours:
        names = {c.key for c in companies if c.name_re.search(text)}
        if len(names) == 1:
            return names.pop(), "purchase", "brak NIP, firma rozpoznana po nazwie – przyjęto zakup"
        return None, None, "brak NIP naszych firm (7Sigma/9Sigma) w dokumencie"
    firms = {by_nip[n] for _, _, n in ours}
    roles: dict[str, set[str]] = {}
    for i, k, n in ours:
        r = _nip_role(lines, i, k)
        if r:
            roles.setdefault(by_nip[n], set()).add(r)
    if len(firms) == 1:
        f = firms.pop()
        r = roles.get(f, set())
        if r == {"seller"}:
            return f, "sales", None
        if r == {"buyer"}:
            return f, "purchase", None
        if not r:
            return f, "purchase", "rola nieopisana w dokumencie – przyjęto zakup"
        return f, None, "NIP firmy jako sprzedawca i nabywca"
    buyers = [f for f in firms if roles.get(f) == {"buyer"}]
    if len(buyers) == 1:
        return buyers[0], "purchase", None
    return None, None, "w dokumencie są NIP-y obu firm, rola niejasna"


# --------------------------------------------------------------- public validators

def validate_xml(
    xml_bytes: bytes,
    *,
    db: Session | None = None,
    check_whitelist: bool = True,
    on_date: date | str | None = None,
) -> dict:
    """Validate an FA(3) KSeF XML invoice: NIP checksums, 7Sigma/9Sigma mix-up,
    FA(3) arithmetic (positions and P_15), and MF White List + bank account."""
    companies = load_companies(db)
    our_nips = {c.nip for c in companies}

    try:
        parsed = ksef_parse.parse(xml_bytes)
    except (ET.ParseError, ValueError) as e:
        return {
            "ok": False, "source": "xml",
            "problems": [f"niepoprawny XML FA(3): {e}"], "warnings": [],
        }

    root = ET.fromstring(xml_bytes)
    for el in root.iter():
        el.tag = el.tag.split("}")[-1]
    fa = root.find("Fa")
    rodzaj = (fa.findtext("RodzajFaktury") if fa is not None else "") or "VAT"

    body = parsed["body"]
    seller = body.get("seller") or {}
    buyer = body.get("buyer") or {}
    totals = body.get("totals") or {}
    lines = body.get("lines") or []

    problems: list[str] = []
    warnings: list[str] = []

    # Arithmetic checks
    for note in body.get("notes") or []:
        problems.append(note)

    # Check header totals consistency (net + vat == gross) when non-correction with P_13_x
    try:
        t_net = d2(totals.get("net") or 0)
        t_vat = d2(totals.get("vat") or 0)
        t_gross = d2(totals.get("gross") or 0)
        if rodzaj == "VAT" and totals.get("rates") and abs((t_net + t_vat) - t_gross) > Decimal("0.01"):
            problems.append(f"suma netto ({t_net}) + VAT ({t_vat}) ≠ P_15 ({t_gross})")
    except (InvalidOperation, TypeError):
        pass

    # Per-line arithmetic check on VAT invoices (qty * unit_net == net)
    if rodzaj == "VAT" and fa is not None:
        for idx, w in enumerate(fa.findall("FaWiersz"), 1):
            p8b = w.findtext("P_8B")
            p9a = w.findtext("P_9A")
            p11 = w.findtext("P_11")
            if p8b and p9a and p11:
                try:
                    calc = d2(Decimal(p8b.strip()) * Decimal(p9a.strip()))
                    stated = d2(Decimal(p11.strip()))
                    if abs(calc - stated) > Decimal("0.02"):
                        lp = w.findtext("NrWierszaFa") or str(idx)
                        problems.append(f"pozycja {lp}: ilość × cena netto ({calc}) ≠ P_11 ({stated})")
                except InvalidOperation:
                    pass

    if fa is not None and fa.find("P_6") is None and fa.find("OkresFa") is None:
        warnings.append("brak P_6 w KSeF: data sprzedaży = data wystawienia")

    # NIP checksum checks (Polish parties)
    seller_nip = normalize_nip(seller.get("nip"))
    buyer_nip = normalize_nip(buyer.get("nip"))
    seller_pl = (seller.get("country") or "PL").upper() == "PL"
    buyer_pl = (buyer.get("country") or "PL").upper() == "PL"

    if seller_nip and seller_pl and not valid_nip(seller_nip):
        problems.append(f"NIP sprzedawcy {seller_nip} ma niepoprawną sumę kontrolną")
    if buyer_nip and buyer_pl and not valid_nip(buyer_nip):
        problems.append(f"NIP nabywcy {buyer_nip} ma niepoprawną sumę kontrolną")

    # Mix-up detection for our companies
    buyer_comp = _check_party_company_mixup("nabywcy", buyer_nip, buyer.get("name") or "", companies, problems)
    seller_comp = _check_party_company_mixup("sprzedawcy", seller_nip, seller.get("name") or "", companies, problems)

    company = None
    side = None
    if buyer_comp and not seller_comp:
        company, side = buyer_comp.key, "purchase"
    elif seller_comp and not buyer_comp:
        company, side = seller_comp.key, "sales"
    elif buyer_comp and seller_comp:
        company, side = buyer_comp.key, "purchase"

    # Extract all bank accounts from XML
    accounts: list[str] = []
    if fa is not None:
        pl = fa.find("Platnosc")
        if pl is not None:
            for rb in pl.findall("RachunekBankowy"):
                nr = normalize_account(rb.findtext("NrRB"))
                if nr and nr not in accounts:
                    accounts.append(nr)
    bank_acc = normalize_account((body.get("bank") or {}).get("account"))
    if bank_acc and bank_acc not in accounts:
        accounts.append(bank_acc)

    # White List check on Polish counterparty seller (always check seller NIP if PL & valid)
    wl_nips = [seller_nip] if (seller_nip and seller_pl and valid_nip(seller_nip)
                               and (seller_nip not in our_nips or side != "sales")) else []
    wl_map: dict[str, dict] = {}
    acct_checks: list[dict] = []
    if check_whitelist and wl_nips:
        wl_map, acct_checks = _apply_whitelist_checks(
            wl_nips, accounts, on_date=on_date, problems=problems, warnings=warnings,
        )

    return {
        "ok": not problems,
        "source": "xml",
        "company": company,
        "side": side,
        "doc_kind": parsed["kind"],
        "invoice_type": rodzaj,
        "number": parsed["number"],
        "issue_date": parsed["issue_date"],
        "sale_date": parsed["sale_date"],
        "currency": parsed["currency"],
        "seller": {**seller, "nip_valid": valid_nip(seller_nip) if seller_nip else None},
        "buyer": {**buyer, "nip_valid": valid_nip(buyer_nip) if buyer_nip else None},
        "totals": {
            "net": totals.get("net"),
            "vat": totals.get("vat"),
            "gross": totals.get("gross"),
            "currency": parsed["currency"],
        },
        "positions_count": len(lines),
        "bank_accounts": accounts,
        "whitelist": wl_map,
        "bank_accounts_check": acct_checks,
        "problems": problems,
        "warnings": warnings,
    }


def validate_text(
    text: str,
    *,
    filename: str = "",
    db: Session | None = None,
    check_whitelist: bool = True,
    on_date: date | str | None = None,
    source: str = "text",
) -> dict:
    """Validate invoice plain text (typically extracted from a PDF): NIP
    checksums, 7Sigma/9Sigma & sp. z o.o. mix-ups, company classification,
    bank accounts, and MF White List."""
    companies = load_companies(db)
    by_nip = {c.nip: c for c in companies}
    lines = text.splitlines()

    problems: list[str] = []
    warnings: list[str] = []
    nips_out: list[dict] = []

    for i, col, n in _nips_in_text(text):
        role = _nip_role(lines, i, col)
        block = _window_around(lines, i, col).lower()
        names_in_block = [c.key for c in companies if c.name_re.search(block)]
        comp = by_nip.get(n)
        checksum_ok = valid_nip(n)
        nips_out.append({
            "nip": n,
            "role": role,
            "company": comp.key if comp else None,
            "names_in_block": names_in_block,
            "checksum_valid": checksum_ok,
        })
        if comp is not None:
            for other in companies:
                if other.key != comp.key and other.key in names_in_block and comp.key not in names_in_block:
                    problems.append(f"NIP {n} należy do {comp.key}, a w bloku danych jest nazwa {other.key}")
            if not comp.is_sp_z_oo and _SP_Z_OO_RE.search(block):
                problems.append(
                    f"NIP {comp.key} ({n}) przy nazwie spółki z o.o. (9Sigma to spółka, 7Sigma nie)"
                )
        elif not checksum_ok and role:
            warnings.append(f"{n} ({role}) nie ma poprawnej sumy kontrolnej NIP – może to inny numer")

    our_found = {x["company"] for x in nips_out if x["company"]}
    names_anywhere = {c.key for c in companies if c.name_re.search(text)}
    if our_found and names_anywhere and not (names_anywhere & our_found):
        problems.append(f"NIP wskazuje {sorted(our_found)}, a nazwa w dokumencie to {sorted(names_anywhere)}")

    company, side, note = _classify_text(text, companies)
    if note:
        warnings.append(note)
    if not our_found and not names_anywhere:
        problems.append("brak NIP i nazwy 7Sigma/9Sigma – nie wiadomo, której firmy to faktura")
    if not _DEFAULT_ADDRESS_RE.search(text) and (our_found or names_anywhere):
        warnings.append("brak adresu Szczecińska 2G w dokumencie")

    bank_accounts = extract_bank_accounts(text)
    seller_nips = [x["nip"] for x in nips_out if x["nip"] not in by_nip and x["role"] != "buyer"]
    wl_map: dict[str, dict] = {}
    acct_checks: list[dict] = []
    if check_whitelist and seller_nips:
        wl_map, acct_checks = _apply_whitelist_checks(
            seller_nips, bank_accounts, on_date=on_date, problems=problems, warnings=warnings,
        )

    return {
        "ok": not problems,
        "source": source,
        "company": company,
        "side": side,
        "doc_kind": _doc_kind_from_text(text, filename),
        "issue_date": _issue_date_from_text(text),
        "nips": nips_out,
        "bank_accounts": bank_accounts,
        "whitelist": wl_map,
        "bank_accounts_check": acct_checks,
        "problems": problems,
        "warnings": warnings,
    }


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Extract layout-ordered text from a PDF using PyMuPDF."""
    import pymupdf

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        return "\n".join(page.get_text("text", sort=True) for page in doc)


def validate_pdf(
    pdf_bytes: bytes,
    *,
    filename: str = "",
    db: Session | None = None,
    check_whitelist: bool = True,
    on_date: date | str | None = None,
) -> dict:
    try:
        text = extract_pdf_text(pdf_bytes)
    except Exception as e:
        return {
            "ok": False, "source": "pdf",
            "problems": [f"nie udało się odczytać PDF: {e}"], "warnings": [],
        }
    return validate_text(
        text, filename=filename, db=db, check_whitelist=check_whitelist, on_date=on_date, source="pdf",
    )


def validate_data(
    *,
    seller_nip: str = "",
    seller_name: str = "",
    buyer_nip: str = "",
    buyer_name: str = "",
    bank_accounts: list[str] | None = None,
    text: str = "",
    filename: str = "",
    db: Session | None = None,
    check_whitelist: bool = True,
    on_date: date | str | None = None,
) -> dict:
    """Validate structured invoice data (or plain text if `text` is passed)."""
    if text.strip() and not (seller_nip or buyer_nip):
        return validate_text(
            text, filename=filename, db=db, check_whitelist=check_whitelist, on_date=on_date, source="text",
        )

    companies = load_companies(db)
    our_nips = {c.nip for c in companies}
    problems: list[str] = []
    warnings: list[str] = []

    s_nip = normalize_nip(seller_nip)
    b_nip = normalize_nip(buyer_nip)
    if s_nip and not valid_nip(s_nip):
        problems.append(f"NIP sprzedawcy {s_nip} ma niepoprawną sumę kontrolną")
    if b_nip and not valid_nip(b_nip):
        problems.append(f"NIP nabywcy {b_nip} ma niepoprawną sumę kontrolną")

    b_comp = _check_party_company_mixup("nabywcy", b_nip, buyer_name, companies, problems)
    s_comp = _check_party_company_mixup("sprzedawcy", s_nip, seller_name, companies, problems)

    company = b_comp.key if b_comp else (s_comp.key if s_comp else None)
    side = "purchase" if b_comp and not s_comp else ("sales" if s_comp and not b_comp else None)

    accounts = sorted({normalize_account(a) for a in (bank_accounts or []) if normalize_account(a)})
    wl_nips = [s_nip] if (s_nip and valid_nip(s_nip) and (s_nip not in our_nips or side != "sales")) else []
    wl_map: dict[str, dict] = {}
    acct_checks: list[dict] = []
    if check_whitelist and wl_nips:
        wl_map, acct_checks = _apply_whitelist_checks(
            wl_nips, accounts, on_date=on_date, problems=problems, warnings=warnings,
        )

    return {
        "ok": not problems,
        "source": "data",
        "company": company,
        "side": side,
        "seller": {"nip": s_nip, "name": seller_name, "nip_valid": valid_nip(s_nip) if s_nip else None},
        "buyer": {"nip": b_nip, "name": buyer_name, "nip_valid": valid_nip(b_nip) if b_nip else None},
        "bank_accounts": accounts,
        "whitelist": wl_map,
        "bank_accounts_check": acct_checks,
        "problems": problems,
        "warnings": warnings,
    }
