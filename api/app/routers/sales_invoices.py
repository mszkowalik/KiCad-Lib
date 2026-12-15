"""Sales invoices of a company that issues them (decision 0066).

Writing invoices is work and open to any signed-in user of the company, like
orders and supplier invoices. Importing the old register is a one-off
migration and admin work.
"""
from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models as M
from ..db import get_db
from ..services import companies as company_svc
from ..services import storage
from ..services.invoicing import amounts as A
from ..services.invoicing import fa3, numbering
from ..services.invoicing import pdf as invoice_pdf
from ..services.invoicing import service as svc
from .users import require_admin
from .util import acting_name, audit, content_disposition

router = APIRouter(prefix="/api", tags=["sales-invoices"])


def _inv(db: Session, invoice_id: int) -> M.SalesInvoice:
    inv = db.get(M.SalesInvoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "invoice not found")
    return inv


def _visible(db: Session, request: Request | None, company_id: int) -> None:
    """A company named in a body or a query is the caller's, or it does not
    exist for them (decision 0065): 404, as for a record opened by its id.
    An admin sees every company."""
    user = getattr(request.state, "user", None) if request is not None else None
    if company_id not in company_svc.visible_ids(db, user):
        raise HTTPException(404, "no such company")


class LineIn(BaseModel):
    name: str
    qty: float | str = 1
    unit_net: float | str
    vat_rate: str = "23"
    unit: str = "szt."


class BuyerIn(BaseModel):
    name: str = ""
    address_l1: str = ""
    address_l2: str = ""
    nip: str = ""
    country: str = "PL"
    vat_eu: str = ""


class PaymentIn(BaseModel):
    due_date: str | None = None
    terms_days: int | None = None
    method: str = "przelew"
    paid: bool = False
    paid_date: str | None = None
    note: str = ""


class InvoiceIn(BaseModel):
    company_id: int
    kind: str = "vat"                       # vat | proforma | advance
    customer_id: int | None = None
    buyer: BuyerIn | None = None
    issue_date: str = ""
    sale_date: str = ""
    lines: list[LineIn] = []
    payment: PaymentIn | None = None
    extra_info: list[str] = []
    place: str = ""
    title: str = ""
    number: str = ""
    split_payment: bool = False
    # an advance invoice: the order it is paid against, and the gross received
    order_lines: list[LineIn] = []
    advance_gross: float | str | None = None
    # the legal basis of a VAT exemption, required when a position is `zw`
    exemption_basis: str = Field(default="", max_length=240)


class InvoicePatch(BaseModel):
    customer_id: int | None = None
    buyer: BuyerIn | None = None
    issue_date: str | None = None
    sale_date: str | None = None
    number: str | None = None
    lines: list[LineIn] | None = None
    payment: PaymentIn | None = None
    extra_info: list[str] | None = None
    place: str | None = None
    title: str | None = None
    split_payment: bool | None = None
    order_lines: list[LineIn] | None = None
    advance_gross: float | str | None = None
    exemption_basis: str | None = Field(default=None, max_length=240)
    correction: dict | None = None


@router.get("/sales-invoices")
def list_invoices(kind: str = "", status: str = "", year: str = "", request: Request = None,
                  db: Session = Depends(get_db)):
    """The scope's invoices, newest first."""
    scope = company_svc.scope_ids(db, request)
    q = db.query(M.SalesInvoice).filter(M.SalesInvoice.company_id.in_(scope))
    if kind:
        q = q.filter(M.SalesInvoice.kind == kind)
    if status:
        q = q.filter(M.SalesInvoice.status == status)
    if year:
        q = q.filter(M.SalesInvoice.issue_date.like(f"{year}%"))
    rows = q.order_by(M.SalesInvoice.issue_date.desc(), M.SalesInvoice.id.desc()).all()
    return [svc.invoice_json(db, i) for i in rows]


@router.get("/sales-invoices/next-number")
def next_number(company_id: int, kind: str = "vat", issue_date: str = "", request: Request = None,
                db: Session = Depends(get_db)):
    _visible(db, request, company_id)
    try:
        day = date.fromisoformat(issue_date[:10]) if issue_date else date.today()
        return {"number": numbering.next_number(db, company_id, kind, day)}
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/sales-invoices/{invoice_id}")
def get_invoice(invoice_id: int, db: Session = Depends(get_db)):
    return svc.invoice_json(db, _inv(db, invoice_id), full=True)


@router.post("/sales-invoices")
def create_invoice(body: InvoiceIn, request: Request = None, db: Session = Depends(get_db)):
    _visible(db, request, body.company_id)
    data = body.model_dump()
    inv = svc.create(db, company_id=data["company_id"], kind=data["kind"], customer_id=data["customer_id"],
                     buyer=data["buyer"], issue_date=data["issue_date"], sale_date=data["sale_date"],
                     lines=data["lines"], payment=data["payment"], extra_info=data["extra_info"],
                     place=data["place"], title=data["title"], number=data["number"],
                     split_payment=data["split_payment"], order_lines=data["order_lines"],
                     advance_gross=data["advance_gross"], exemption_basis=data["exemption_basis"],
                     actor=acting_name())
    audit(db, "sales_invoice.create", "sales_invoice", inv.id,
          {"number": inv.number, "kind": inv.kind, "status": inv.status, "gross": str(inv.gross_total)})
    db.commit()
    return svc.invoice_json(db, inv, full=True)


@router.patch("/sales-invoices/{invoice_id}")
def update_invoice(invoice_id: int, body: InvoicePatch, db: Session = Depends(get_db)):
    inv = _inv(db, invoice_id)
    fields = body.model_dump(exclude_unset=True)
    svc.update(db, inv, fields)
    audit(db, "sales_invoice.update", "sales_invoice", inv.id, {"number": inv.number, "fields": sorted(fields)})
    db.commit()
    return svc.invoice_json(db, inv, full=True)


@router.post("/sales-invoices/{invoice_id}/cancel")
def cancel_invoice(invoice_id: int, db: Session = Depends(get_db)):
    inv = _inv(db, invoice_id)
    svc.cancel(db, inv)
    audit(db, "sales_invoice.cancel", "sales_invoice", inv.id, {"number": inv.number})
    db.commit()
    return svc.invoice_json(db, inv)


@router.post("/sales-invoices/{invoice_id}/issue")
async def issue_invoice(invoice_id: int, ksef_number: str, received_at: str = "",
                        xml: UploadFile | None = File(default=None), db: Session = Depends(get_db)):
    """KSeF accepted the invoice. With the official XML downloaded from KSeF its
    hash is kept, which prints the verification QR code on the PDF."""
    inv = _inv(db, invoice_id)
    data = await xml.read() if xml is not None else None
    svc.issue(db, inv, ksef_number=ksef_number, xml=data, received_at=received_at)
    audit(db, "sales_invoice.issue", "sales_invoice", inv.id,
          {"number": inv.number, "ksef_number": inv.ksef_number, "with_xml": bool(data)})
    db.commit()
    return svc.invoice_json(db, inv, full=True)


class PaidIn(BaseModel):
    paid_date: str = ""
    paid: bool = True
    force: bool = False


@router.post("/sales-invoices/{invoice_id}/paid")
def mark_paid(invoice_id: int, body: PaidIn, db: Session = Depends(get_db)):
    """Record or (with `force=true`) correct the payment date/status on an
    invoice, including issued or settled advance invoices, without altering the
    legal invoice document."""
    inv = _inv(db, invoice_id)
    prev_date = inv.paid_date
    svc.mark_paid(db, inv, body.paid_date, paid=body.paid, force=body.force)
    audit(db, "sales_invoice.paid", "sales_invoice", inv.id,
          {"number": inv.number, "paid": inv.paid, "paid_date": inv.paid_date,
           **({"previous_paid_date": prev_date, "force": True} if body.force else {})})
    db.commit()
    return svc.invoice_json(db, inv)


class CorrectIn(BaseModel):
    issue_date: str = ""
    reason: str = Field(default="", max_length=240)


@router.post("/sales-invoices/{invoice_id}/correction")
def correct_invoice(invoice_id: int, body: CorrectIn, db: Session = Depends(get_db)):
    inv = _inv(db, invoice_id)
    kor = svc.correct(db, inv, issue_date=body.issue_date, reason=body.reason, actor=acting_name())
    audit(db, "sales_invoice.correction", "sales_invoice", kor.id, {"number": kor.number, "corrects": inv.number})
    db.commit()
    return svc.invoice_json(db, kor, full=True)


@router.get("/sales-invoices/{invoice_id}/xml")
def invoice_xml(invoice_id: int, db: Session = Depends(get_db)):
    """The FA(3) XML to upload to KSeF, refused unless the schema accepts it.
    An issued invoice with the official XML on file returns that file."""
    inv = _inv(db, invoice_id)
    if inv.official_xml_key:
        data = storage.get_bytes(inv.official_xml_key)
        if data:
            return Response(data, media_type="application/xml",
                            headers={"Content-Disposition": content_disposition("attachment", f"{_file(inv)}-KSeF.xml")})
    try:
        xml = fa3.build(inv)
    except fa3.Refused as e:
        raise HTTPException(422, str(e)) from e
    errors = fa3.validate(xml)
    if errors:
        raise HTTPException(422, {"error": f"the FA(3) schema refuses this invoice: {errors[0]}",
                                  "errors": errors[:20]})
    return Response(xml, media_type="application/xml",
                    headers={"Content-Disposition": content_disposition("attachment", f"{_file(inv)}.xml")})


@router.get("/sales-invoices/{invoice_id}/pdf")
def invoice_pdf_file(invoice_id: int, inline: bool = True, db: Session = Depends(get_db)):
    inv = _inv(db, invoice_id)
    # If this sales invoice came from KSeF/Taxxo and lacks rendered positions
    # or its KSeF hash, pull the stored FA(3) XML so the PDF and KOD I QR code
    # render cleanly.
    b = inv.body or {}
    has_rows = bool(b.get("lines") or (b.get("order") or {}).get("lines") or (b.get("correction") or {}).get("before_lines"))
    xml_bytes = None
    if (not has_rows or (inv.ksef_number and not inv.ksef_hash)):
        xml_key = inv.official_xml_key
        if not xml_key and inv.ksef_number:
            krow = db.query(M.KsefInvoice).filter(
                M.KsefInvoice.sales_invoice_id == inv.id, M.KsefInvoice.xml_key != "",
            ).first() or db.query(M.KsefInvoice).filter(
                M.KsefInvoice.ksef_number == inv.ksef_number, M.KsefInvoice.xml_key != "",
            ).first()
            xml_key = krow.xml_key if krow is not None else ""
        xml_bytes = storage.get_bytes(xml_key) if xml_key else None
    if xml_bytes and not has_rows:
        data = invoice_pdf.render_fa3_xml(
            xml_bytes,
            ksef_number=inv.ksef_number or "",
            ksef_hash=inv.ksef_hash or "",
        )
    else:
        if xml_bytes and inv.ksef_number and not inv.ksef_hash:
            inv.ksef_hash = invoice_pdf.xml_sha256_b64url(xml_bytes)
        data = invoice_pdf.render(inv)
    disp = "inline" if inline else "attachment"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": content_disposition(disp, f"{_file(inv)}.pdf")})


def _file(inv: M.SalesInvoice) -> str:
    """2026-10-02-ZPUE: the date, the series and the buyer, as the script named files."""
    import re

    stem = re.sub(r"[^A-Za-z0-9]+", "", (inv.buyer_name or "").split(" ")[0])[:20] or "faktura"
    prefix = {"proforma": "PROFORMA-", "correction": "KOR-", "advance": "ZALICZKA-"}.get(inv.kind, "")
    num = re.sub(r"[^0-9]", "", inv.number.split("/")[0]) or "0"
    return f"{inv.issue_date[:7]}-{int(num):02d}-{prefix}{stem}"


# ------------------------------------------------------------ templates

class TemplateIn(BaseModel):
    company_id: int
    key: str = Field(min_length=1, max_length=40)
    description: str = ""
    customer_id: int | None = None
    day: str = "last"
    payment_terms_days: int = 14
    lines: list[LineIn] = []
    extra_info: list[str] = []
    active: bool = True


def _check_day(day: object) -> None:
    """"last", or a day every month has. A 31 would fail on the first short month."""
    if str(day) != "last" and not (str(day).isdigit() and 1 <= int(str(day)) <= 28):
        raise HTTPException(422, 'the day is "last" or a number from 1 to 28')


def _template_json(t: M.SalesInvoiceTemplate) -> dict:
    return {"id": t.id, "company_id": t.company_id, "key": t.key, "description": t.description,
            "customer_id": t.customer_id, "day": t.day, "payment_terms_days": t.payment_terms_days,
            "lines": t.lines or [], "extra_info": t.extra_info or [], "active": t.active}


@router.get("/sales-invoice-templates")
def list_templates(request: Request = None, db: Session = Depends(get_db)):
    scope = company_svc.scope_ids(db, request)
    return [_template_json(t) for t in db.query(M.SalesInvoiceTemplate)
            .filter(M.SalesInvoiceTemplate.company_id.in_(scope)).order_by(M.SalesInvoiceTemplate.key).all()]


@router.post("/sales-invoice-templates")
def create_template(body: TemplateIn, request: Request = None, db: Session = Depends(get_db)):
    _check_day(body.day)
    _visible(db, request, body.company_id)
    svc.issuing_company(db, body.company_id)
    try:
        A.lines([ln.model_dump() for ln in body.lines])
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    # `uq_sales_template_key` would answer this with a 500.
    if db.query(M.SalesInvoiceTemplate).filter_by(company_id=body.company_id, key=body.key).first():
        raise HTTPException(409, f"a recurring invoice with the key {body.key!r} already exists")
    t = M.SalesInvoiceTemplate(**{**body.model_dump(), "lines": [ln.model_dump() for ln in body.lines]})
    db.add(t)
    db.flush()
    audit(db, "sales_template.create", "sales_invoice_template", t.id, {"key": t.key})
    db.commit()
    return _template_json(t)


@router.patch("/sales-invoice-templates/{template_id}")
def update_template(template_id: int, body: dict, db: Session = Depends(get_db)):
    t = db.get(M.SalesInvoiceTemplate, template_id)
    if t is None:
        raise HTTPException(404, "template not found")
    if "day" in body:
        _check_day(body["day"])
    allowed = {"description", "customer_id", "day", "payment_terms_days", "lines", "extra_info", "active"}
    for k, v in body.items():
        if k not in allowed:
            raise HTTPException(422, f"{k} cannot be changed")
        if k == "lines":
            try:
                A.lines(v)
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
        setattr(t, k, v)
    audit(db, "sales_template.update", "sales_invoice_template", t.id, {"key": t.key, "fields": sorted(body)})
    db.commit()
    return _template_json(t)


class GenerateIn(BaseModel):
    month: str


@router.post("/sales-invoice-templates/{template_id}/generate")
def generate(template_id: int, body: GenerateIn, db: Session = Depends(get_db)):
    t = db.get(M.SalesInvoiceTemplate, template_id)
    if t is None:
        raise HTTPException(404, "template not found")
    inv = svc.generate(db, t, body.month, actor=acting_name())
    audit(db, "sales_invoice.create", "sales_invoice", inv.id,
          {"number": inv.number, "template": t.key, "month": body.month})
    db.commit()
    return svc.invoice_json(db, inv, full=True)


@router.get("/sales-products")
def list_products(request: Request = None, db: Session = Depends(get_db)):
    scope = company_svc.scope_ids(db, request)
    return [{"id": p.id, "company_id": p.company_id, "name": p.name, "unit_net": str(p.unit_net),
             "vat_rate": p.vat_rate, "unit": p.unit, "source": p.source}
            for p in db.query(M.SalesProduct).filter(M.SalesProduct.company_id.in_(scope))
            .order_by(M.SalesProduct.name).all()]


# --------------------------------------------------------------- import

@router.post("/sales-invoices/import")
async def import_register(company_id: int, dry_run: bool = True,
                          register_file: UploadFile | None = File(default=None),
                          clients_file: UploadFile | None = File(default=None),
                          recurring_file: UploadFile | None = File(default=None),
                          products_file: UploadFile | None = File(default=None),
                          db: Session = Depends(get_db), admin: M.User = Depends(require_admin)):
    """7Sigma's script files, once: `register_file` = `rejestr.json`,
    `clients_file` = `klienci.json`, `recurring_file` = `cykliczne.json`,
    `products_file` = `produkty.json`. Dry run by default."""
    async def read(f):
        return json.loads(await f.read()) if f is not None else None

    res = svc.import_register(db, company_id, register=await read(register_file),
                              clients=await read(clients_file), recurring=await read(recurring_file),
                              products=await read(products_file), dry_run=dry_run)
    if dry_run:
        db.rollback()
    else:
        audit(db, "sales_invoice.import", "sales_invoice", None,
              {"documents": res["documents"], "customers": len(res["customers"]["created"]),
               "templates": len(res["templates"]), "products": len(res["products"])})
        db.commit()
    return res


# ------------------------------------------------------------ files (0077)

@router.post("/sales-invoices/{invoice_id}/files")
async def add_invoice_file(invoice_id: int, file: UploadFile = File(...), note: str = "",
                           db: Session = Depends(get_db)):
    """File the printed document (a PDF, a scan) with the invoice it is."""
    from ..services import record_files

    inv = _inv(db, invoice_id)
    data = await file.read()
    row = record_files.add(db, "sales_invoice", inv, file.filename or "document", file.content_type or "", data,
                           actor=acting_name(), note=note)
    audit(db, "sales_invoice.file.add", "sales_invoice", inv.id,
          {"file_id": row.id, "filename": row.filename, "size_bytes": row.size_bytes})
    db.commit()
    return record_files.file_json(row)


@router.get("/sales-invoices/{invoice_id}/files")
def list_invoice_files(invoice_id: int, db: Session = Depends(get_db)):
    from ..services import record_files

    _inv(db, invoice_id)
    return [record_files.file_json(f) for f in record_files.listed(db, "sales_invoice", invoice_id)]


@router.get("/sales-invoices/{invoice_id}/files/{file_id}")
def get_invoice_file(invoice_id: int, file_id: int, inline: bool = True, db: Session = Depends(get_db)):
    from ..services import record_files

    _inv(db, invoice_id)
    f = record_files.one(db, "sales_invoice", invoice_id, file_id)
    disp = "inline" if inline else "attachment"
    return Response(record_files.content(f), media_type=f.content_type,
                    headers={"Content-Disposition": content_disposition(disp, f.filename)})


# ------------------------------------------------------------ history (0077)

class HistoryLineIn(BaseModel):
    name: str = ""
    qty: float | str | None = None
    unit: str = ""
    unit_net: float | str | None = None
    vat_rate: str = ""
    net: float | str = 0
    vat: float | str = 0


class HistoryIn(BaseModel):
    company_id: int
    kind: str
    number: str = Field(min_length=1, max_length=60)
    issue_date: str
    sale_date: str = ""
    due_date: str = ""
    buyer: BuyerIn
    currency: str = "PLN"
    lines: list[HistoryLineIn] = []
    totals: dict
    advance_numbers: list[str] = []
    corrects_number: str = ""
    paid: bool = False
    paid_date: str = ""
    order_id: int | None = None
    note: str = Field(default="", max_length=500)


@router.post("/sales-invoices/history")
def record_history(body: HistoryIn, db: Session = Depends(get_db), admin: M.User = Depends(require_admin)):
    """A sales document a company issued elsewhere, before the platform or
    KSeF wrote its invoices, recorded as printed (decision 0077). Admin: it
    writes a company's past revenue."""
    d = body.model_dump()
    inv = svc.record_history(db, company_id=d["company_id"], kind=d["kind"], number=d["number"],
                             issue_date=d["issue_date"], sale_date=d["sale_date"], due_date=d["due_date"],
                             buyer=d["buyer"], currency=d["currency"], lines=d["lines"], totals=d["totals"],
                             advance_numbers=d["advance_numbers"], corrects_number=d["corrects_number"],
                             paid=d["paid"], paid_date=d["paid_date"], order_id=d["order_id"], note=d["note"],
                             actor=acting_name())
    audit(db, "sales_invoice.history", "sales_invoice", inv.id,
          {"company_id": inv.company_id, "number": inv.number, "kind": inv.kind, "gross": str(inv.gross_total)})
    db.commit()
    return svc.invoice_json(db, inv, full=True)
