import contextlib
import csv
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.collect_nps_cohort import HEADERS, collect


class NpsStreamTest(unittest.TestCase):
    def test_corporate_exact_address_only_and_incomplete_identity_stays_pending(self):
        csv_text = io.StringIO()
        writer = csv.DictWriter(csv_text, fieldnames=list(HEADERS.values()))
        writer.writeheader()
        base = {"DATA_CRT_YM": "202609", "WKPL_NM": "합성법인", "BZOWR_RGST_NO": "123456",
                "WKPL_ROAD_NM_DTL_ADDR": "서울시 합성로 1", "WKPL_STYL_DVCD": "1", "JNNGP_CNT": "100"}
        for changes in ({}, {"WKPL_STYL_DVCD": "2"}, {"WKPL_ROAD_NM_DTL_ADDR": "서울시 다른로 2"}):
            row = {**base, **changes}
            writer.writerow({header: row.get(key, "") for key, header in HEADERS.items()})
        content = csv_text.getvalue().encode("cp949")
        response = SimpleNamespace(headers={"content-length": str(len(content))}, raise_for_status=lambda: None,
                                   iter_bytes=lambda: iter((content,)))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cohort = root / "cohort.json"
            cohort.write_text(json.dumps([{"name": "합성법인", "bizNo": "1234567890", "address": "서울시 합성로 1"}]))
            args = SimpleNamespace(url="https://www.data.go.kr/cmm/cmm/fileDownload.do?atchFileId=public-test",
                                   cohort=cohort, dart_bundles=None, output_dir=root)
            with patch("scripts.collect_nps_cohort.httpx.stream", return_value=contextlib.nullcontext(response)), contextlib.redirect_stdout(io.StringIO()):
                collect(args)
            rows = json.loads((root / "nps-exact-matches.json").read_text())
            pending = json.loads((root / "nps-pending-candidates.json").read_text())
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["record"]["data"]["bizr_no"], "1234567890")
            self.assertEqual(len(pending), 1)
            self.assertNotIn("bizr_no", pending[0]["public_workplace_fields"])


if __name__ == "__main__":
    unittest.main()
