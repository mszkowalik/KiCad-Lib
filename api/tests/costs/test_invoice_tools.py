"""Tests for invoice validation + MF White List, KSeF FA(3) PDF rendering,
attachment make_primary, MCP binary/customs tools, and safe paid_date updates.
"""
from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import patch

import anyio
import httpx
import pymupdf
import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import models as M
from app.db import engine
from app.services import document_files, invoice_validation, storage
from app.services.invoicing import pdf as invoice_pdf
from app.services.invoicing import service as inv_svc
from app.services.mcp_server import server as mcp_srv


@pytest.fixture
def db():
    conn = engine.connect()
    tx = conn.begin()
    sess = Session(bind=conn)
    try:
        yield sess
    finally:
        sess.close()
        tx.rollback()
        conn.close()

SAMPLE_FA3_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">
  <Naglowek>
    <KodFormularza kodSystemowy="FA (3)" wersjaSchemy="1-0E">FA</KodFormularza>
    <WariantFormularza>3</WariantFormularza>
    <DataWytworzeniaFa>2026-10-15T10:00:00Z</DataWytworzeniaFa>
  </Naglowek>
  <Podmiot1>
    <DaneIdentyfikacyjne>
      <NIP>5261040828</NIP>
      <Nazwa>Dostawca Testowy Sp. z o.o.</Nazwa>
    </DaneIdentyfikacyjne>
    <Adres>
      <KodKraju>PL</KodKraju>
      <AdresL1>ul. Prosta 1</AdresL1>
      <AdresL2>00-001 Warszawa</AdresL2>
    </Adres>
  </Podmiot1>
  <Podmiot2>
    <DaneIdentyfikacyjne>
      <NIP>8513315635</NIP>
      <Nazwa>9SIGMA Sp. z o.o.</Nazwa>
    </DaneIdentyfikacyjne>
    <Adres>
      <KodKraju>PL</KodKraju>
      <AdresL1>ul. Szczecinska 2G</AdresL1>
      <AdresL2>70-001 Szczecin</AdresL2>
    </Adres>
  </Podmiot2>
  <Fa>
    <KodWaluty>PLN</KodWaluty>
    <P_1>2026-10-15</P_1>
    <P_1M>Warszawa</P_1M>
    <P_2>FV/10/2026</P_2>
    <P_6>2026-10-15</P_6>
    <P_13_1>1000.00</P_13_1>
    <P_14_1>230.00</P_14_1>
    <P_15>1230.00</P_15>
    <RodzajFaktury>VAT</RodzajFaktury>
    <FaWiersz>
      <NrWierszaFa>1</NrWierszaFa>
      <P_7>Usluga inzynierska</P_7>
      <P_8A>szt.</P_8A>
      <P_8B>2</P_8B>
      <P_9A>500.00</P_9A>
      <P_11>1000.00</P_11>
      <P_12>23</P_12>
    </FaWiersz>
    <Platnosc>
      <TerminPlatnosci><Termin>2026-10-29</Termin></TerminPlatnosci>
      <FormaPlatnosci>6</FormaPlatnosci>
      <RachunekBankowy>
        <NrRB>12114020040000310212345678</NrRB>
        <NazwaBanku>mBank</NazwaBanku>
      </RachunekBankowy>
    </Platnosc>
  </Fa>
</Faktura>
"""


# ------------------------------------------------ 1. Validation & White List

def test_nip_checksum():
    assert invoice_validation.valid_nip("8513262910") is True
    assert invoice_validation.valid_nip("8513315635") is True
    assert invoice_validation.valid_nip("PL 851-326-29-10") is True
    assert invoice_validation.valid_nip("8513262911") is False
    assert invoice_validation.valid_nip("123456789") is False


def test_validate_xml_ok_and_whitelist_daily_cache():
    invoice_validation.clear_whitelist_cache()
    calls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append((url, params))
        return httpx.Response(200, json={
            "result": {
                "requestId": "req-1",
                "subject": {
                    "name": "DOSTAWCA TESTOWY SP. Z O.O.",
                    "statusVat": "Czynny",
                    "accountNumbers": ["12114020040000310212345678"],
                },
            }
        })

    with patch("app.services.invoice_validation.httpx.get", side_effect=fake_get):
        r1 = invoice_validation.validate_xml(SAMPLE_FA3_XML, on_date="2026-10-15")
        r2 = invoice_validation.validate_xml(SAMPLE_FA3_XML, on_date="2026-10-15")

    assert r1["ok"] is True
    assert r1["company"] == "9sigma"
    assert r1["side"] == "purchase"
    assert r1["problems"] == []
    assert r1["warnings"] == []
    assert r1["whitelist"]["5261040828"]["status_vat"] == "Czynny"
    assert r1["whitelist"]["5261040828"]["cached"] is False
    assert r1["bank_accounts_check"] == [
        {"nip": "5261040828", "account": "12114020040000310212345678", "on_whitelist": True}
    ]
    # Second call on the same day hits cache
    assert len(calls) == 1
    assert r2["whitelist"]["5261040828"]["cached"] is True


def test_validate_xml_detects_mixup_bad_p15_and_inactive_vat():
    invoice_validation.clear_whitelist_cache()
    # Mix 7Sigma NIP with 9Sigma Sp. z o.o. name AND corrupt P_15
    bad_xml = (
        SAMPLE_FA3_XML
        .replace(b"<NIP>8513315635</NIP>", b"<NIP>8513262910</NIP>")
        .replace(b"<P_15>1230.00</P_15>", b"<P_15>1250.00</P_15>")
    )

    def fake_get(url, params=None, timeout=None, headers=None):
        return httpx.Response(200, json={
            "result": {
                "subject": {
                    "name": "DOSTAWCA",
                    "statusVat": "Zwolniony",
                    "accountNumbers": ["99114020040000310212345678"],
                }
            }
        })

    with patch("app.services.invoice_validation.httpx.get", side_effect=fake_get):
        res = invoice_validation.validate_xml(bad_xml, on_date="2026-10-15")

    assert res["ok"] is False
    joined_p = " | ".join(res["problems"])
    joined_w = " | ".join(res["warnings"])
    assert "8513262910" in joined_p
    assert "spółki z o.o." in joined_p
    assert "1250.00" in joined_p
    assert "Zwolniony" in joined_p
    assert "nie jest na białej liście" in joined_w


def test_validate_text_and_pdf_mixup_detection():
    text = (
        "FAKTURA VAT nr 1/10/2026\n"
        "Data wystawienia: 2026-10-15\n"
        "Sprzedawca: ACME Sp. z o.o., NIP 526-104-08-28\n"
        "Nabywca: 9SIGMA Sp. z o.o.\n"
        "ul. Szczecińska 2G\n"
        "NIP: 851-326-29-10\n"
        "Nr konta: PL 12 1140 2004 0000 3102 1234 5678\n"
    )
    res = invoice_validation.validate_text(text, check_whitelist=False)
    assert res["ok"] is False
    assert any("7sigma" in p.lower() and "9sigma" in p.lower() for p in res["problems"])
    assert any("spółki z o.o." in p for p in res["problems"])
    assert res["bank_accounts"] == ["12114020040000310212345678"]
    assert res["issue_date"] == "2026-10-15"


def test_validate_pdf_via_pymupdf():
    pdf_bytes = invoice_pdf.render_fa3_xml(SAMPLE_FA3_XML, ksef_number="5261040828-20261015-0123456789AB-CD")
    res = invoice_validation.validate_pdf(pdf_bytes, filename="fv.pdf", check_whitelist=False)
    assert res["source"] == "pdf"
    assert res["company"] == "9sigma"
    assert res["side"] == "purchase"
    assert res["ok"] is True


# ------------------------------------------------ 2. FA(3) PDF with KOD I QR

def test_render_fa3_xml_pdf_contains_text_and_qr():
    ksef_nr = "5261040828-20261015-0123456789AB-CD"
    pdf_bytes = invoice_pdf.render_fa3_xml(SAMPLE_FA3_XML, ksef_number=ksef_nr)
    assert pdf_bytes.startswith(b"%PDF-")
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        assert len(doc) >= 1
        text = "\n".join(p.get_text() for p in doc)
        images = sum(len(p.get_images()) for p in doc)
    assert "FV/10/2026" in text
    assert ksef_nr in text
    assert "Wizualizacja faktury z KSeF" in text
    assert images >= 1  # embedded KOD I QR PNG


def test_render_fa3_xml_foreign_currency_no_zlotych():
    eur_xml = (
        SAMPLE_FA3_XML
        .replace(b"<KodWaluty>PLN</KodWaluty>", b"<KodWaluty>EUR</KodWaluty>")
        .replace(b"<P_14_1>230.00</P_14_1>", b"<P_14_1>230.00</P_14_1><P_14_1W>989.00</P_14_1W>")
    )
    pdf_bytes = invoice_pdf.render_fa3_xml(eur_xml, ksef_number="5261040828-20261015-0123456789AB-CD")
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        text = "\n".join(p.get_text() for p in doc)
    assert "EUR" in text
    assert "989,00 zł" in text
    assert "Słownie:" not in text


# ------------------------------------------------ 3. Attachment make_primary

def test_document_files_make_primary_preserves_existing(db, monkeypatch):
    stored = {}
    monkeypatch.setattr(storage, "put_bytes", lambda key, data, ct="": stored.setdefault(key, data))

    comp = db.query(M.Company).first()
    doc = M.RunCostDocument(
        company_id=comp.id, supplier="DHL", doc_number="TEST-ATTACH-1",
        doc_date="2049-10-15", currency="PLN", kind="supplier_invoice",
    )
    db.add(doc)
    db.flush()

    a1 = document_files.add(db, doc, "invoice.pdf", "application/pdf", b"%PDF-1")
    assert doc.attachment_id == a1.id

    # Default (make_primary=None) and explicit make_primary=False keep a1 as primary
    a2 = document_files.add(db, doc, "awb.pdf", "application/pdf", b"%PDF-2")
    assert doc.attachment_id == a1.id
    assert a2.id != a1.id

    a3 = document_files.add(db, doc, "proforma.pdf", "application/pdf", b"%PDF-3", make_primary=False)
    assert doc.attachment_id == a1.id

    # Explicit make_primary=True switches primary to a4
    a4 = document_files.add(db, doc, "invoice-corrected.pdf", "application/pdf", b"%PDF-4", make_primary=True)
    assert doc.attachment_id == a4.id


# ------------------------------------------------ 4. MCP local tools

def test_mcp_local_file_tools(tmp_path):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url)))
        if request.url.path == "/api/run-documents/7/attachment":
            return httpx.Response(200, json={
                "id": 99, "document_id": 7, "filename": "awb.pdf", "size_bytes": 5,
                "is_primary": request.url.params.get("make_primary") == "true",
                "primary_attachment_id": 99 if request.url.params.get("make_primary") == "true" else 12,
            })
        if request.url.path == "/api/customs-documents":
            return httpx.Response(200, json={"status": "created", "document": {"id": 55}})
        if request.url.path == "/api/invoices/validate":
            return httpx.Response(200, json={"ok": True, "problems": [], "warnings": []})
        if request.url.path == "/api/ksef/inbox/12/pdf":
            return httpx.Response(200, content=b"%PDF-1.7-ok", headers={"content-type": "application/pdf"})
        return httpx.Response(404, json={"detail": "not found"})

    transport = httpx.MockTransport(handler)
    pdf_src = tmp_path / "awb.pdf"
    pdf_src.write_bytes(b"%PDF-")
    xml_src = tmp_path / "ZC429.xml"
    xml_src.write_bytes(b"<ZC429/>")
    out_ok = tmp_path / "out" / "inv.pdf"
    out_404 = tmp_path / "out" / "missing.pdf"

    async def run():
        tok = mcp_srv.CALLER.set(("tok", transport))
        try:
            r1 = json.loads(await mcp_srv._attach_invoice_file(
                {"document_id": 7, "file_path": str(pdf_src), "make_primary": False}
            ))
            assert r1["is_primary"] is False
            assert r1["primary_attachment_id"] == 12

            r2 = json.loads(await mcp_srv._upload_customs_xml(
                {"file_path": str(xml_src), "received_date": "2026-10-16"}
            ))
            assert r2["status"] == "created"

            r3 = json.loads(await mcp_srv._validate_invoice_file(
                {"file_path": str(xml_src), "check_whitelist": False}
            ))
            assert r3["ok"] is True

            r4 = json.loads(await mcp_srv._download_platform_file(
                {"path": "/api/ksef/inbox/12/pdf", "save_to": str(out_ok)}
            ))
            assert r4["status"] == 200
            assert out_ok.read_bytes() == b"%PDF-1.7-ok"

            r5 = await mcp_srv._download_platform_file(
                {"path": "/api/ksef/inbox/999/pdf", "save_to": str(out_404)}
            )
            assert "404" in r5
            assert not out_404.exists()

            r6 = await mcp_srv._api_request(
                {"method": "GET", "path": "/api/ksef/inbox/999/pdf", "save_to": str(out_404)}
            )
            assert "404" in r6
            assert not out_404.exists()
        finally:
            mcp_srv.CALLER.reset(tok)

    anyio.run(run)


# ------------------------------------------------ 5. Safe paid_date on settled advances

def test_mark_paid_force_and_payment_only_patch_on_issued_advance(db):
    comp = db.query(M.Company).first()
    adv = M.SalesInvoice(
        company_id=comp.id, kind="advance", status="issued",
        number="ZAL/TEST/01/2049", issue_date="2049-08-10", sale_date="2049-08-10",
        currency="PLN", source="ksef", paid=True, paid_date="2049-08-10",
        net_total=Decimal("1000.00"), vat_total=Decimal("230.00"),
        gross_total=Decimal("1230.00"), amount_due=Decimal("0.00"),
        body={"title": "FAKTURA ZALICZKOWA", "totals": {"net": "1000.00", "vat": "230.00", "gross": "1230.00"}},
    )
    db.add(adv)
    db.flush()

    # Without force, re-marking an already-paid invoice still returns 409
    with pytest.raises(HTTPException) as e:
        inv_svc.mark_paid(db, adv, "2049-08-12")
    assert e.value.status_code == 409

    # With force=True, paid_date updates cleanly without touching body
    inv_svc.mark_paid(db, adv, "2049-08-12", force=True)
    assert adv.paid is True
    assert adv.paid_date == "2049-08-12"
    assert adv.body["title"] == "FAKTURA ZALICZKOWA"

    # PATCH with ONLY payment also succeeds on an issued advance invoice
    inv_svc.update(db, adv, {"payment": {"paid": True, "paid_date": "2049-08-14"}})
    assert adv.paid_date == "2049-08-14"

    # PATCH touching any non-payment field on an issued invoice is STILL refused (409)
    with pytest.raises(HTTPException) as e2:
        inv_svc.update(db, adv, {"payment": {"paid": True, "paid_date": "2049-08-15"}, "title": "CHANGED"})
    assert e2.value.status_code == 409

    # Clearing paid status requires force=True
    with pytest.raises(HTTPException) as e3:
        inv_svc.mark_paid(db, adv, "", paid=False, force=False)
    assert e3.value.status_code == 409
    inv_svc.mark_paid(db, adv, "", paid=False, force=True)
    assert adv.paid is False
    assert adv.paid_date == ""
    assert adv.amount_due == Decimal("1230.00")


def test_ksef_inbox_pdf_and_validate_routes(db, monkeypatch):
    from app.routers import ksef as ksef_router
    from app.routers import sales_invoices as sales_router

    comp = db.query(M.Company).first()
    xml_key = "ksef/test/sample.xml"
    monkeypatch.setattr(storage, "get_bytes", lambda key: SAMPLE_FA3_XML if key == xml_key else None)

    row = M.KsefInvoice(
        company_id=comp.id, side="purchase",
        ksef_number="5261040828-20261015-0123456789AB-CD",
        invoice_number="FV/10/2026", invoice_type="VAT",
        issue_date="2026-10-15", seller_nip="5261040828", seller_name="Dostawca Testowy Sp. z o.o.",
        buyer_nip="8513315635", buyer_name="9SIGMA Sp. z o.o.",
        net=Decimal("1000.00"), vat=Decimal("230.00"), gross=Decimal("1230.00"),
        currency="PLN", xml_key=xml_key,
        xml_hash=invoice_pdf.xml_sha256_b64url(SAMPLE_FA3_XML),
        status="new",
    )
    db.add(row)
    db.flush()

    pdf_resp = ksef_router.inbox_pdf(row.id, inline=False, db=db)
    assert pdf_resp.media_type == "application/pdf"
    assert pdf_resp.body.startswith(b"%PDF-")
    assert "KSeF-5261040828-20261015-0123456789AB-CD.pdf" in pdf_resp.headers["Content-Disposition"]

    val = ksef_router.validate_inbox_invoice(row.id, check_whitelist=False, db=db)
    assert val["ok"] is True
    assert val["ksef_id"] == row.id
    assert val["ksef_number"] == row.ksef_number
    assert val["company"] == "9sigma"

    # Sales invoice imported from KSeF/Taxxo with empty body.lines renders from stored XML + QR
    sinv = M.SalesInvoice(
        company_id=comp.id, kind="vat", status="issued",
        number="FV/10/2026", issue_date="2026-10-15", sale_date="2026-10-15",
        currency="PLN", source="ksef",
        ksef_number=row.ksef_number, ksef_hash="", official_xml_key=xml_key,
        net_total=Decimal("1000.00"), vat_total=Decimal("230.00"),
        gross_total=Decimal("1230.00"), amount_due=Decimal("1230.00"),
        body={},
    )
    db.add(sinv)
    db.flush()
    spdf = sales_router.invoice_pdf_file(sinv.id, inline=False, db=db)
    assert spdf.body.startswith(b"%PDF-")
    with pymupdf.open(stream=spdf.body, filetype="pdf") as doc:
        txt = "\n".join(p.get_text() for p in doc)
        imgs = sum(len(p.get_images()) for p in doc)
    assert "FV/10/2026" in txt
    assert imgs >= 1

