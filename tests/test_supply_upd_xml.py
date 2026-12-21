"""UPD XML import: marking codes, duplicate refusal, CHZ list, GTD lookup safety."""

from __future__ import annotations

import os
import unittest

from review_processor import supply_gtd as gtd
from review_processor.repository import ReviewRepository
from review_processor.supply_gtd_chz import list_gtd_kiz_for_chz

# Valid GTIN-14 values used only in these fixtures.
_GTIN_A = "04670172422564"
_GTIN_B = "04601234567893"
_KIZ_A = f"01{_GTIN_A}215MpGb)qC19x29"
_KIZ_B = f"01{_GTIN_B}21SERIAL01"
_GTD = "10323010/250826/5101277"


def _upd_xml(
    *,
    number: str = "451",
    date: str = "21.12.2026",
    kiz_nodes: str,
    version_501: bool = False,
    customs: str = "",
) -> bytes:
    if version_501:
        invoice = f'<СвСчФакт НомерСчФ="{number}" ДатаСчФ="{date}">'
        invoice_end = "</СвСчФакт>"
        vers = "5.01"
    else:
        invoice = f'<СвСчФакт НомерДок="{number}" ДатаДок="{date}">'
        invoice_end = "</СвСчФакт>"
        vers = "5.03"
    customs_xml = f'<СвТД НомерТД="{customs}" КодПроисх="156"/>' if customs else ""
    body = f"""<?xml version="1.0" encoding="windows-1251"?>
<Файл ИдФайл="ON_NSCHFDOPPR_test" ВерсФорм="{vers}">
  <Документ КНД="1115131" Функция="СЧФДОП">
    {invoice}{invoice_end}
    <ТаблСчФакт>
      <СведТов НомСтр="1" НаимТов="Товар">
        <ДопСведТов>
          <НомСредИдентТов>
            {kiz_nodes}
          </НомСредИдентТов>
          {customs_xml}
        </ДопСведТов>
      </СведТов>
    </ТаблСчФакт>
  </Документ>
</Файл>
"""
    return body.encode("cp1251")


class SupplyUpdXmlParseTests(unittest.TestCase):
    def test_parse_503_unit_kiz_and_crypto_tail(self) -> None:
        raw = _upd_xml(
            kiz_nodes=(
                f"<КИЗ>{_KIZ_A}</КИЗ>"
                f"<КИЗ>{_KIZ_B}\x1d91EE06\x1d92abcd</КИЗ>"
            )
        )
        parsed = gtd.parse_upd_xml(raw, filename="upd.xml")
        self.assertEqual(parsed["stored_number"], "УПД 451 от 21.12.2026")
        self.assertEqual(parsed["kiz_parsed"], 2)
        self.assertEqual(parsed["kiz_list"], sorted([_KIZ_A, _KIZ_B]))

    def test_parse_501_number_and_date(self) -> None:
        raw = _upd_xml(
            number="12/А",
            date="01.02.2026",
            version_501=True,
            kiz_nodes=f"<КИЗ>{_KIZ_A}</КИЗ>",
        )
        parsed = gtd.parse_upd_xml(raw, filename="old.xml")
        self.assertEqual(parsed["stored_number"], "УПД 12/А от 01.02.2026")
        self.assertEqual(parsed["kiz_parsed"], 1)

    def test_package_only_xml_is_refused(self) -> None:
        raw = _upd_xml(kiz_nodes="<НомУпак>146012345678901234</НомУпак>")
        with self.assertRaises(ValueError) as ctx:
            gtd.parse_upd_xml(raw, filename="pack.xml")
        self.assertIn("упаковк", str(ctx.exception).lower())

    def test_customs_number_stays_on_the_code(self) -> None:
        raw = _upd_xml(kiz_nodes=f"<КИЗ>{_KIZ_A}</КИЗ>", customs=_GTD)
        parsed = gtd.parse_upd_xml(raw, filename="upd.xml")
        self.assertEqual(parsed["customs_by_kiz"][_KIZ_A], _GTD)

    def test_utf8_xml_is_accepted(self) -> None:
        raw = _upd_xml(kiz_nodes=f"<КИЗ>{_KIZ_A}</КИЗ>").decode("cp1251")
        raw = raw.replace("windows-1251", "utf-8").encode("utf-8")
        parsed = gtd.parse_upd_xml(raw, filename="utf.xml")
        self.assertEqual(parsed["kiz_parsed"], 1)


@unittest.skipUnless(os.environ.get("APP_DB_URL") or True, "db")
class SupplyUpdXmlImportTests(unittest.TestCase):
    user_id = 910021

    @classmethod
    def setUpClass(cls) -> None:
        url = os.environ.get("APP_DB_URL") or "postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot"
        cls.repo = ReviewRepository(url)
        gtd.ensure_supply_gtd_tables(cls.repo)

    def setUp(self) -> None:
        self._cleanup()

    def tearDown(self) -> None:
        self._cleanup()

    def _cleanup(self) -> None:
        with self.repo._connect() as conn:
            conn.execute(
                self.repo._sql("DELETE FROM supply_gtd_documents WHERE user_id = ?"),
                (self.user_id,),
            )

    def test_import_shows_counts_and_chz_list_sees_codes(self) -> None:
        raw = _upd_xml(
            kiz_nodes=f"<КИЗ>{_KIZ_A}</КИЗ><КИЗ>{_KIZ_B}</КИЗ>",
            customs=_GTD,
        )
        out = gtd.import_upd_xmls(
            self.repo,
            user_id=self.user_id,
            files=[("ON_NSCHFDOPPR.xml", raw)],
            note="поставщик",
        )
        self.assertEqual(out["doc_kind"], "upd")
        self.assertEqual(out["kiz_parsed"], 2)
        self.assertEqual(out["kiz_inserted"], 2)
        self.assertIn("Кодов маркировки: 2", out["message"])

        listed = gtd.list_gtd_documents(self.repo, user_id=self.user_id)
        self.assertEqual(listed["total"], 1)
        item = listed["items"][0]
        self.assertEqual(item["doc_kind"], "upd")
        self.assertEqual(item["gtd_number"], "УПД 451 от 21.12.2026")
        self.assertEqual(item["kiz_count"], 2)
        self.assertEqual(item["release_date"], "2026-12-21")

        chz = list_gtd_kiz_for_chz(
            self.repo, user_id=self.user_id, gtd_id=int(out["gtd_id"])
        )
        self.assertEqual(int(chz.get("total") or 0), 2)

        found = gtd.lookup_gtd_by_kiz(self.repo, user_id=self.user_id, kiz_scan=_KIZ_A)
        self.assertTrue(found["found"])
        # Customs number from the UPD line may be offered to packing.
        self.assertEqual(found["item"]["gtd_number"], _GTD)
        self.assertEqual(found["item"]["doc_number"], "УПД 451 от 21.12.2026")

        with self.assertRaises(ValueError):
            gtd.import_upd_xmls(
                self.repo,
                user_id=self.user_id,
                files=[("again.xml", raw)],
            )

    def test_lookup_does_not_treat_upd_number_as_customs_gtd(self) -> None:
        raw = _upd_xml(number="777", kiz_nodes=f"<КИЗ>{_KIZ_A}</КИЗ>")
        gtd.import_upd_xmls(
            self.repo,
            user_id=self.user_id,
            files=[("no-gtd.xml", raw)],
        )
        found = gtd.lookup_gtd_by_kiz(self.repo, user_id=self.user_id, kiz_scan=_KIZ_A)
        self.assertTrue(found["found"])
        self.assertEqual(found["item"]["gtd_number"], "")
        self.assertIn("вручную", found["message"])

    def test_gtd_pdf_number_rule_is_unchanged(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            gtd.import_gtd_pdfs(
                self.repo,
                user_id=self.user_id,
                files=[("a.pdf", b"%PDF")],
                gtd_number="451",
            )
        self.assertIn("формате", str(ctx.exception).lower())
