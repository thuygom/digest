import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from digest import design, designmodel, dsnres


def model(**sections):
    return {"head": {"company": "테스트(주)", "period": "2026년 3분기", "asof": "2026-11-17", "logo": None},
            "sources": {"1": "공식 홈페이지", "2": "공식 홈페이지", "3": "감사보고서"},
            "sections": {"summary": {"lede": {"text": "테스트는 부품을 만듭니다.", "cite": ["1"]}, "points": ["첫째 줄입니다."],
                                      "kpi": [{"label": "매출액", "when": "2025년", "value": "10.0억원", "tag": "공시 원문"}]},
                         **sections}, "footer": "푸터"}


class RenderTest(unittest.TestCase):
    def test_empty_sections_are_not_drawn_and_sources_are_numbered_once(self):
        html = design.render(model(identity={"prose": [{"text": "개요 문단입니다.", "cite": ["1", "2"]}]}, business={}, scale={}))
        self.assertIn('id="identity"', html)
        self.assertNotIn('id="business"', html)
        self.assertNotIn('id="scale"', html)
        # sources 1 and 2 are the same document: one number, one list entry.
        self.assertEqual(html.count("<li>공식 홈페이지</li>"), 1)

    def test_product_name_is_used_on_cover_title_and_print_footer(self):
        html = design.render(model())
        self.assertIn(f"{design.PRODUCT}</p>", html)
        self.assertIn(f"<span>Digest {design.PRODUCT}</span>", html)
        self.assertIn(f"| {design.PRODUCT}</title>", html)
        self.assertEqual(design.PRODUCT, "기업 인사이트")
        self.assertNotIn("{PRODUCT}", html)

    def test_kpi_band_folds_from_four_columns_to_two(self):
        html = design.render(model())
        self.assertIn("grid-cols-2", html)
        self.assertIn("sm:grid-cols-4", html)

    def test_unknown_diagram_resource_falls_back_to_a_labelled_box(self):
        twin = {"kind": "twin", "title": "복제", "caption": "설명입니다.", "source": "현장 설비", "link": "데이터",
                "resource": "no-such-resource", "center": {"title": "디지털 복제본", "sub": "제품"}, "outputs": ["관제"]}
        html = design.render(model(business={"illus": [twin]}))
        self.assertIn("현장 설비", html)
        self.assertIn("디지털 복제본", html)

    def test_aps_figure_has_desktop_and_mobile_layouts(self):
        aps = {"kind": "aps", "title": "계획", "caption": "설명입니다.", "inputs": ["설비", "자재", "작업자"],
               "center": {"title": "생산계획", "sub": "APS"}}
        html = design.render(model(business={"illus": [aps]}))
        self.assertIn("hidden items-center justify-center sm:flex", html)
        self.assertIn("sm:hidden", html)

    def test_long_chip_labels_wrap_instead_of_forcing_width(self):
        chips = design.Page.chips(["짧은라벨", "긴 라벨이 들어오는 경우를 시험합니다"])
        self.assertIn("whitespace-nowrap", chips.split("</span>")[0])
        self.assertNotIn("whitespace-nowrap", chips.split("</span>")[1])


class FeedbackTest(unittest.TestCase):
    """2026-11-17 field feedback on the report."""

    def result(self, **extra):
        series = {"revenue": [3e11, 4e11], "operating_income": [1e10, 2e10], "net_income": [1e10, 1.5e10],
                  "liabilities": [1e11, 1.2e11], "equity": [2e11, 2.5e11], "assets": [3e11, 3.7e11]}
        return {"company": {"name": "테스트(주)", "ceo": "등록대표", "bizNo": "1234567890"}, "report_year": 2026, "report_quarter": 3,
                "collected_at": "2026-11-17T00:00:00", "report": {"sections": []}, "sources": [],
                "metrics": {"annual": {"series": series, "periods": ["2024년", "2025년"], "business_year": 2025, "source_id": "x", "basis": "CFS"}}, **extra}

    def test_outlook_sits_above_finance_and_carries_recent_changes(self):
        model = designmodel.deterministic(self.result(), None)
        sections = model["sections"]
        sections["recent"] = {"prose": [{"text": "최근 신제품을 출시했다.", "cite": []}]}
        sections["outlook"] = {"prose": [{"text": "해외 시장 확대를 추진한다.", "cite": []}]}
        sections["scale"] = sections.get("scale") or {"prose": [{"text": "매출이 늘었다.", "cite": []}]}
        html = design.render(model)
        self.assertNotIn('id="recent"', html)
        self.assertLess(html.index('id="outlook"'), html.index('id="scale"'))
        outlook = html[html.index('id="outlook"'):html.index('id="scale"')]
        self.assertLess(outlook.index("해외 시장 확대"), outlook.index("최근 신제품"))
        only_recent = designmodel.deterministic(self.result(), None)
        only_recent["sections"]["recent"] = {"prose": [{"text": "최근 신제품을 출시했다.", "cite": []}]}
        only_recent["sections"].pop("outlook", None)
        self.assertIn('id="outlook"', design.render(only_recent))

    def test_governance_is_the_last_section(self):
        self.assertEqual("governance", design.ORDER[-1])

    def test_the_heading_has_no_reason_and_the_pdf_button_is_gone(self):
        html = design.render(designmodel.deterministic(self.result(), None) | {})
        self.assertNotIn("최근 변화와 이유", html)
        self.assertNotIn("PDF", html)
        self.assertNotIn("data-print=", html)

    def test_the_wordmark_is_in_the_top_band_and_the_company_logo_stays_in_the_body(self):
        model = designmodel.deterministic(self.result(), "data:image/png;base64,AAAA")
        html = design.render(model)
        self.assertIn('aria-label="Digest"', html)
        self.assertLess(html.index('aria-label="Digest"'), html.index(design.PRODUCT + "</p>"))  # wordmark above the product name
        self.assertLess(html.index(design.PRODUCT + "</p>"), html.index("테스트(주) 로고"))       # company logo below, beside the name
        self.assertEqual(html.count("data:image/png;base64,AAAA"), 1)
        self.assertIn("대표 등록대표", html)
        self.assertIn("#00AAFF", html)

    def test_the_filing_names_the_representative_before_the_registered_value(self):
        governance = {"executives": [{"name": "이사갑", "position": "사내이사"}, {"name": "공시대표", "position": "대표이사\n사장"}]}
        self.assertEqual(designmodel.representative(self.result(dart_plus={"governance": governance})), "공시대표")
        self.assertEqual(designmodel.representative(self.result()), "등록대표")

    def test_size_finance_and_stability_are_one_section_under_one_title(self):
        model = designmodel.deterministic(self.result(), None)
        self.assertNotIn("stability", model["sections"])
        scale = model["sections"]["scale"]
        self.assertEqual([c["title"] for c in scale["charts"]][-1], "자산 구성 (부채·자본)")
        self.assertIn("ratio", scale)
        html = design.render(model)
        self.assertIn("재무 현황과 안정성", html)
        self.assertNotIn('id="stability"', html)
        self.assertNotIn("규모와 재무", html.split("<main")[-1].split("</h2>")[0])
        self.assertLess(html.index("자산 구성"), html.index("부채비율을 비례로"))
        # the figures share one auto-fit row instead of a two-column grid with a lonely third chart
        self.assertIn("repeat(auto-fit,minmax(220px,1fr))", html)

    def test_branches_from_the_workplace_list_are_shown_in_the_identity_table(self):
        branch = {"source_id": "connector-nps_branches-1", "provider": "nps_branches", "data": {"scope": "branch", "wkplRoadNmDtlAddr": "서울특별시 금천구 가산디지털2로", "jnngpCnt": "147", "dataCrtYm": "202609"}}
        model = designmodel.deterministic(self.result(sources=[branch]), None)
        rows = [r for r in model["sections"]["identity"]["kv"] if r[0] == "지점"]
        self.assertEqual(rows[0][1], "서울특별시 금천구 가산디지털2로")
        self.assertIn("가입자 147명 · 2026-09", rows[0][2])
        self.assertIn("가산디지털2로", design.render(model))


class ResourceTest(unittest.TestCase):
    def test_builtin_catalog_and_picking(self):
        self.assertIn("factory", dsnres.catalog())
        self.assertTrue(dsnres.pick("factory", "plain").startswith("<svg"))
        self.assertEqual(dsnres.pick("missing", "plain"), "")

    def test_folder_resources_are_added_and_unsafe_svg_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "pump.plain.svg").write_text('<svg viewBox="0 0 1 1"><rect width="1" height="1"/></svg>')
            Path(folder, "pump.label.txt").write_text("펌프")
            Path(folder, "evil.plain.svg").write_text('<svg onload="x()"><script>1</script></svg>')
            Path(folder, "remote.plain.svg").write_text('<svg><image href="https://example.com/a.png"/></svg>')
            with patch.dict(os.environ, {"DIGEST_DIAGRAM_RESOURCES": folder}):
                catalog = dsnres.catalog()
        self.assertEqual(catalog.get("pump"), "펌프")
        self.assertNotIn("evil", catalog)
        self.assertNotIn("remote", catalog)


class AcceptTest(unittest.TestCase):
    def item(self, **changes):
        base = {"section": "business", "kind": "band", "title": "구성", "caption": "설명입니다.",
                "steps": [{"t": "설계", "s": ""}, {"t": "생산", "s": ""}], "inputs": [], "outputs": [], "source": "", "link": "",
                "center_title": "", "center_sub": "", "resource": "none", "a": "", "a_sub": "", "b": "", "b_sub": "", "c": "", "c_sub": "",
                "evidence": [{"source_id": "s1", "quote": "설계에서 생산까지 이어지는 구성을 갖추고 있습니다."}]}
        return {**base, **changes}

    TEXTS = {"s1": "회사는 설계에서 생산까지 이어지는 구성을 갖추고 있습니다. 기타 내용."}

    def test_a_quote_that_is_not_in_the_source_drops_the_diagram(self):
        good, stats = designmodel.accept({"diagrams": [self.item()]}, self.TEXTS)
        self.assertEqual((len(good), stats["kept"]), (1, 1))
        bad = self.item(evidence=[{"source_id": "s1", "quote": "원문에 없는 문장을 지어서 넣었습니다."}])
        kept, stats = designmodel.accept({"diagrams": [bad]}, self.TEXTS)
        self.assertEqual((kept, stats["no_quote"]), ([], 1))

    def test_labels_over_the_limit_and_wrong_shapes_are_dropped(self):
        long_label = self.item(steps=[{"t": "가" * 17, "s": ""}, {"t": "생산", "s": ""}])
        shapeless = self.item(steps=[{"t": "설계", "s": ""}])
        kept, stats = designmodel.accept({"diagrams": [long_label, shapeless]}, self.TEXTS)
        self.assertEqual(kept, [])
        self.assertEqual((stats["too_long"], stats["bad_shape"]), (1, 1))

    def test_merge_places_each_kind_in_its_slot(self):
        base = model()
        venn = self.item(kind="venn", section="similar", a="가", b="나", c="다", steps=[])
        aps = self.item(kind="aps", section="business", inputs=["갑", "을"], center_title="결과", steps=[])
        designmodel.merge(base, [venn, aps, self.item()])
        self.assertIn("combine", base["sections"]["similar"])
        self.assertEqual(len(base["sections"]["business"]["illus"]), 1)
        self.assertEqual(len(base["sections"]["business"]["flows"]), 1)

    def test_names_not_written_in_the_sources_are_reported(self):
        corpus = designmodel._norm("회사는 설계·해석 제품을 공급하고 현장 실행을 지원합니다.")
        ok = self.item(steps=[{"t": "설계 해석", "s": ""}, {"t": "현장 실행", "s": ""}])
        made_up = self.item(steps=[{"t": "설계", "s": ""}, {"t": "직판·대리점 거래", "s": ""}])
        self.assertEqual(designmodel.missing_labels(ok, corpus), [])
        self.assertEqual(designmodel.missing_labels(made_up, corpus), ["직판·대리점 거래"])
        # the model's own summary (venn, centre title) is not checked, product names (centre sub) are
        venn = self.item(kind="venn", steps=[], a="가", b="나", c="전혀 다른 요약")
        self.assertEqual(designmodel.missing_labels(venn, corpus), [])
        aps = self.item(kind="aps", steps=[], inputs=["설계"], center_title="요약", center_sub="없는제품")
        self.assertEqual(designmodel.missing_labels(aps, corpus), ["없는제품"])

    def test_checked_generation_retries_once_then_drops_what_is_still_not_in_the_sources(self):
        result = {"sources": [{"source_id": "s1", "kind": "official_website", "title": "홈페이지"}],
                  "report": {"headline": {"text": "회사입니다."}, "sections": [], "business_lines": []}}
        texts = {"s1": "회사는 설계에서 생산까지 이어지는 구성을 갖추고 있습니다. 설계 생산 지원."}
        made_up = self.item(steps=[{"t": "설계", "s": ""}, {"t": "지어낸 단계", "s": ""}])
        fixed = self.item(steps=[{"t": "설계", "s": ""}, {"t": "생산", "s": ""}])
        still_bad = self.item(title="남는 도식", steps=[{"t": "설계", "s": ""}, {"t": "또 지어낸 단계", "s": ""}])
        usage = {"input_tokens": 100, "output_tokens": 10}
        call = AsyncMock(side_effect=[({"diagrams": [made_up]}, usage), ({"diagrams": [fixed, still_bad]}, usage)])
        with patch.object(designmodel, "_call", call):
            kept, stats = asyncio.run(designmodel.diagrams_checked(result, texts, model="m", key="k"))
        self.assertEqual(call.await_count, 2)
        self.assertEqual([k["steps"][1]["t"] for k in kept], ["생산"])
        self.assertEqual((stats["calls"], stats["dropped_after_retry"]), (2, 1))
        self.assertIn("지어낸 단계", str(call.await_args_list[1].args[0]["수정_요청"]))

        clean_call = AsyncMock(side_effect=[({"diagrams": [fixed]}, usage)])
        with patch.object(designmodel, "_call", clean_call):
            kept, stats = asyncio.run(designmodel.diagrams_checked(result, texts, model="m", key="k"))
        self.assertEqual((clean_call.await_count, stats["calls"], len(kept)), (1, 1, 1))

    def test_a_failed_diagram_call_does_not_fail_the_page(self):
        result = {"sources": [{"source_id": "s1", "kind": "official_website", "title": "홈페이지"}], "report": {"sections": [], "business_lines": []}}
        texts = {"s1": "회사 소개 원문입니다."}
        # unreadable twice (first answer, then the low-effort retry): no diagrams, no exception
        broken = AsyncMock(side_effect=ValueError("Expecting value"))
        with patch.object(designmodel, "_call", broken):
            kept, stats = asyncio.run(designmodel.diagrams_checked(result, texts, model="m", key="k"))
        self.assertEqual((kept, stats["kept"], broken.await_count), ([], 0, 2))
        self.assertIn("ValueError", stats["error"])
        # a cut-off first answer is retried once with low reasoning and then used
        item = self.item(steps=[{"t": "설계", "s": ""}, {"t": "생산", "s": ""}])
        usage = {"input_tokens": 10, "output_tokens": 1}
        flaky = AsyncMock(side_effect=[ValueError("incomplete response: max_output_tokens"), ({"diagrams": []}, usage)])
        with patch.object(designmodel, "_call", flaky):
            kept, stats = asyncio.run(designmodel.diagrams_checked(result, texts, model="m", key="k"))
        self.assertEqual((flaky.await_count, stats.get("error")), (2, None))
        self.assertEqual(flaky.await_args_list[1].kwargs["effort"], "low")

    def test_schema_lets_the_model_pick_only_catalogued_resources(self):
        enum = designmodel.diagram_schema()["properties"]["diagrams"]["items"]["properties"]["resource"]["enum"]
        self.assertEqual(enum[0], "none")
        self.assertIn("factory", enum)


if __name__ == "__main__":
    unittest.main()
