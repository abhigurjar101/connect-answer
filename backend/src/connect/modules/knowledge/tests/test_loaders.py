"""Each dataset parser reads a small invented file laid out as its publisher's. Nothing is
downloaded."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import date

import pytest

from connect.modules.knowledge.application.ports import NeedsAuthorizedAccess
from connect.modules.knowledge.domain.library import CATALOGUE
from connect.modules.knowledge.infrastructure.loaders import PARSERS
from connect.modules.knowledge.infrastructure.loaders.cms_coverage import (
    ArticleParser,
    LcdParser,
    NcdParser,
)
from connect.modules.knowledge.infrastructure.loaders.common import day, plain
from connect.modules.knowledge.infrastructure.loaders.dmepos import DmeposFeeParser
from connect.modules.knowledge.infrastructure.loaders.lists import (
    CompetitiveBiddingParser,
    GudidParser,
    LeieParser,
    PdacParser,
    RecallParser,
    RequiredListParser,
)


def _zip(files: dict[str, str], *, nested: bool = False) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    if not nested:
        return buffer.getvalue()
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w") as archive:
        archive.writestr("inner_csv.zip", buffer.getvalue())
    return outer.getvalue()


def test_every_catalogued_loader_has_a_parser() -> None:
    for source in CATALOGUE:
        if source.loader:
            assert source.loader in PARSERS, source.code


def test_dates_and_html_are_read() -> None:
    assert day("2026-10-01") == day("10/01/2026 00:00:00") == day("20261001") == date(2026, 10, 1)
    assert day("00000000") is None and day("") is None and day("2026-13-40") is None
    assert plain("<p>One &amp; two</p><ul><li>three</li></ul>") == "One & two\n\nthree"


def test_lcd_download_reads_active_lcds_with_codes_and_contractors() -> None:
    data = _zip(
        {
            "lcd.csv": "lcd_id,lcd_version,display_id,title,status,indication,rev_eff_date\n"
            "33718,5,,Positive airway pressure devices,A,"
            '"<p>Covered when the AHI is at least 15.</p>",2026-01-01\n'
            "99999,1,L99999,Retired policy,R,old,2020-01-01\n",
            "lcd_x_hcpc_code.csv": "lcd_id,lcd_version,hcpc_code_id\n"
            "33718,5,E0601\n33718,5,A7030\n",
            "contractor.csv": "contractor_id,contractor_bus_name,contractor_number\n"
            "7,Example DME MAC,19003\n",
            "lcd_x_contractor.csv": "lcd_id,lcd_version,contractor_id\n33718,5,7\n",
        },
        nested=True,
    )
    parsed = LcdParser().parse(data, "current_lcd.zip")
    assert [i.key for i in parsed.items] == ["L33718"]
    lcd = parsed.items[0]
    assert lcd.hcpcs == ("E0601", "A7030")
    assert lcd.jurisdiction == "Example DME MAC (19003)"
    assert lcd.text == "Covered when the AHI is at least 15."
    assert parsed.effective_from == date(2026, 1, 1)
    with pytest.raises(ValueError):
        LcdParser().parse(b"not a zip", "x.csv")


def test_ncd_download_keeps_the_newest_version_of_each() -> None:
    data = _zip(
        {
            "ncd_trkg.csv": "ncd_id,ncd_vrsn_num,ncd_mnl_sect,ncd_mnl_sect_title,"
            "indctn_lmtn,ncd_efctv_dt\n"
            "1,1,240.4,CPAP for OSA,Old wording.,2008-03-13\n"
            "1,2,240.4,CPAP for OSA,New wording.,2026-04-01\n"
            "2,1,280.1,DME reference list,The list.,2005-05-05\n"
        }
    )
    parsed = NcdParser().parse(data, "ncd.zip")
    by_key = {i.key: i for i in parsed.items}
    assert set(by_key) == {"NCD 240.4", "NCD 280.1"}
    assert by_key["NCD 240.4"].text == "New wording."
    assert by_key["NCD 240.4"].jurisdiction == "National"


def test_article_download_reads_codes() -> None:
    data = _zip(
        {
            "article.csv": "article_id,article_version,display_id,title,status,description\n"
            "52467,3,,PAP devices policy article,A,Billing guidance.\n",
            "article_x_hcpc_code.csv": "article_id,article_version,hcpc_code_id\n52467,3,E0601\n",
        }
    )
    parsed = ArticleParser().parse(data, "articles.zip")
    assert [(i.key, i.hcpcs) for i in parsed.items] == [("A52467", ("E0601",))]


def test_required_lists_read_csv_or_plain_text() -> None:
    csv_file = (
        b"HCPCS,Description,Effective Date\nK0856,Power wheelchair group 3,04/13/2026\nbad,x,\n"
    )
    parsed = RequiredListParser().parse(csv_file, "required_pa.csv")
    assert [(i.key, i.effective_from) for i in parsed.items] == [("K0856", date(2026, 4, 13))]
    text = b"Items on the list:\nE0748 Osteogenesis stimulator\nK0813 Power wheelchair\n"
    assert [i.key for i in RequiredListParser().parse(text, "wopd.txt").items] == ["E0748", "K0813"]


def test_leie_keeps_no_date_of_birth_or_street_address() -> None:
    data = (
        b"LASTNAME,FIRSTNAME,MIDNAME,BUSNAME,GENERAL,SPECIALTY,UPIN,NPI,DOB,ADDRESS,CITY,STATE,ZIP,"
        b"EXCLTYPE,EXCLDATE,REINDATE,WAIVERDATE,WVRSTATE\n"
        b"SAMPLE,PAT,,,PHYSICIAN,,,1234567893,19700101,1 INVENTED WAY,SPRINGFIELD,ZZ,00000,"
        b"1128a1,20260115,00000000,00000000,\n"
        b",,,EXAMPLE SUPPLY LLC,DME COMPANY,,,0000000000,,,TOWN,ZZ,,1128b4,20250601,,,\n"
    )
    parsed = LeieParser().parse(data, "UPDATED.csv")
    assert len(parsed.items) == 2
    person, business = parsed.items
    assert person.key.startswith("1234567893:") and business.key.startswith("no-npi:")
    assert person.effective_from == date(2026, 1, 15) and person.effective_to is None
    for item in parsed.items:
        assert "dob" not in item.body and "address" not in item.body
        assert "19700101" not in json.dumps(item.body)
    assert business.title == "EXAMPLE SUPPLY LLC"


def test_competitive_bidding_reads_codes_and_zip_codes() -> None:
    data = _zip(
        {
            "products.csv": "Round,Product Category,HCPCS\n"
            "Remote item delivery,CPAP devices,E0601\n",
            "areas.csv": "Round,CBA,ZIP\nRemote item delivery,Example area,00501\n",
        }
    )
    keys = sorted(i.key for i in CompetitiveBiddingParser().parse(data, "cbp.zip").items)
    assert keys == ["hcpcs:E0601:CPAP devices", "zip:00501:Example area"]


def test_gudid_reads_devices_and_their_product_codes() -> None:
    data = _zip(
        {
            "device.txt": "PrimaryDI|BrandName|CompanyName|DevicePublishDate\n"
            "00000000000017|Example CPAP|Example Co|2026-02-02\n",
            "productCodes.txt": "PrimaryDI|ProductCode\n00000000000017|BZD\n",
        }
    )
    parsed = GudidParser().parse(data, "gudid.zip")
    assert [(i.key, i.title, i.body["product_codes"]) for i in parsed.items] == [
        ("00000000000017", "Example CPAP", ["BZD"])
    ]


def test_recalls_read_openfda_json() -> None:
    answer = {
        "results": [
            {
                "product_res_number": "Z-0001-2026",
                "res_event_number": "90001",
                "product_code": "BZD",
                "recall_status": "Open, Classified",
                "event_date_initiated": "2026-03-01",
                "openfda": {"device_name": "Invented ventilator", "device_class": "2"},
            },
            {"res_event_number": ""},
        ]
    }
    parsed = RecallParser().parse(json.dumps(answer).encode(), "recalls.json")
    assert [(i.key, i.title) for i in parsed.items] == [("Z-0001-2026", "Invented ventilator")]
    with pytest.raises(ValueError):
        RecallParser().parse(b"<html>", "recalls.json")


def test_pdac_needs_authorized_access() -> None:
    with pytest.raises(NeedsAuthorizedAccess):
        PdacParser().parse(b"anything", "dmecs.csv")


def test_articles_read_their_lcds_and_covered_diagnoses() -> None:
    data = _zip(
        {
            "article.csv": "article_id,article_version,display_id,title,status,description\n"
            "52467,3,,PAP devices policy article,A,Billing guidance.\n",
            "article_x_hcpc_code.csv": "article_id,article_version,hcpc_code_id\n52467,3,E0601\n",
            "article_related_documents.csv": "article_id,article_version,r_lcd_id\n52467,3,33718\n",
            "article_x_icd10_covered.csv": "article_id,article_version,icd10_code_id\n"
            "52467,3,G4733\n52467,3,G47.33\n",
        }
    )
    (item,) = ArticleParser().parse(data, "articles.zip").items
    assert item.body["related_lcds"] == ["L33718"]
    assert item.body["icd10"] == ["G47.33"]


def test_dmepos_fee_schedule_reads_amounts_per_state() -> None:
    data = (
        b"HCPCS,Mod,Mod2,JURIS,CATG,Ceiling,Floor,AL (NR),AL (R),NY (NR),Short Description\n"
        b'E0601,NU,,D,IN,"$1,000.50",850.00,900.10,950.20,n/a,CPAP device (invented)\n'
        b"bad,,,,,,,,,,\n"
    )
    parsed = DmeposFeeParser().parse(data, "dmepos.csv")
    (item,) = parsed.items
    assert item.key == "E0601|NU" and item.hcpcs == ("E0601",)
    assert item.body["ceiling"] == "1000.50" and item.body["floor"] == "850.00"
    assert item.body["states"] == {"AL": {"nr": "900.10", "r": "950.20"}}
    with pytest.raises(ValueError):
        DmeposFeeParser().parse(b"HCPCS,Mod\nbad,\n", "x.csv")
