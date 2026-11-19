"""Public evidence identity, date, permission and append-only persistence contracts."""
import os
os.environ.setdefault("DIGEST_ISOLATE", "0")  # server tests patch functions in this process
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from connector import store


COMPANY = {"name": "테스트 법인", "bizNo": "123-45-67890"}
CONFIG = {"connectors": {"official": {"authority": "primary", "tier": 1},
                          "secondary": {"authority": "secondary", "tier": 2}}}
POLICIES = {"official": {"allow_persist": True, "reference": "https://official.example/catalog",
    "source_hosts": ["official.example"], "public_data_fields": ["bizNo", "scope", "value"],
    "industry_key": "industry:kr:macro"}}


def row(**changes):
    value = {"provider": "official", "source_id": "connector-official-abc", "page_url": "https://official.example/source",
             "title": "공식 사업 현황", "text": "공식 원문 수치", "as_of": "2026-09-30", "identity": "verified",
             "content_quality": "structured", "kind": "company_data", "data": {"bizNo": "1234567890", "value": 12},
             "collected_at": "2026-10-28T00:00:00Z", "tier": 1, "tier_reason": "untrusted"}
    value.update(changes)
    return value


def bundle(*records):
    return {"results": [{"provider": "official", "status": "ok", "records": list(records)}]}


class ConnectorStoreTest(unittest.TestCase):
    def prepare(self, *records, policies=None, company=None, config=None):
        return store.prepare_records(company or COMPANY, bundle(*records), policies or POLICIES,
                                     "2026-10-29", config=config or CONFIG)

    def test_source_number_verifies_company_and_input_tier_is_not_trusted(self):
        accepted, summary = self.prepare(row(tier=3))
        self.assertEqual(summary["accepted_count"], 1)
        self.assertEqual(accepted[0]["subject_key"], "bizno:1234567890")
        self.assertEqual(accepted[0]["tier"], 1)
        self.assertEqual(accepted[0]["payload_json"]["identity_evidence"]["bizno"], "1234567890")
        accepted, _ = self.prepare(row(as_of="2024-08-01", tier=1))
        self.assertEqual(accepted[0]["tier"], 2)
        accepted, summary = self.prepare(row(as_of="2020-01-01", tier=1))
        self.assertEqual(accepted, [])
        self.assertEqual(summary["reasons"], {"older_than_three_calendar_years": 1})

    def test_mismatch_missing_identifier_or_candidate_never_becomes_company_evidence(self):
        for record in (row(data={"bizNo": "9999999999"}), row(data={"value": 1}), row(identity="candidate")):
            with self.subTest(record=record):
                accepted, summary = self.prepare(record)
                self.assertEqual(accepted, [])
                self.assertEqual(summary["rejected_count"], 1)
        accepted, _ = self.prepare(row(), company={"name": COMPANY["name"]})
        self.assertEqual(accepted, [])

    def test_industry_scope_never_attaches_to_requested_company(self):
        record = row(identity="industry", kind="industry_statistics", data={"scope": "industry", "value": 10})
        accepted, _ = self.prepare(record)
        self.assertEqual(accepted[0]["subject_key"], "industry:kr:macro")
        self.assertIsNone(accepted[0]["company_name"])
        self.assertEqual(accepted[0]["payload_json"]["identity_evidence"], {})
        policy = deepcopy(POLICIES)
        del policy["official"]["industry_key"]
        self.assertEqual(self.prepare(record, policies=policy)[0], [])
        self.assertEqual(self.prepare(row(identity="industry"))[0], [])
        self.assertEqual(self.prepare(row(kind="industry_statistics"))[0], [])

    def test_persistence_requires_explicit_policy_and_public_source_host(self):
        for policy in ({"official": {}}, {"official": {**POLICIES["official"], "allow_persist": False}}):
            self.assertEqual(self.prepare(row(), policies=policy)[0], [])
        for url in ("https://other.example/a", "https://official.example/a?apiKey=hidden",
                    "http://127.0.0.1/a", "https://user:pass@official.example/a", "https://official.example:bad/a"):
            self.assertEqual(self.prepare(row(page_url=url))[0], [], url)

    def test_private_fields_and_secret_text_are_rejected_without_echo(self):
        records = [row(accountId="private-account"), row(data={"bizNo": "1234567890", "memo": "private memo"}),
                   row(text="Bearer private-token-value"), row(text='{"account_id":"private-account"}')]
        accepted, summary = self.prepare(*records)
        self.assertEqual(accepted, [])
        self.assertEqual(summary["rejected_count"], 4)
        serialized = json.dumps(summary)
        self.assertNotIn("private-account", serialized)
        self.assertNotIn("private-token-value", serialized)

    def test_unknown_fields_and_nonfinite_structured_data_are_not_persisted(self):
        self.assertEqual(self.prepare(row(unreviewed="extra"))[0], [])
        self.assertEqual(self.prepare(row(data={"bizNo": "1234567890", "unreviewed": 3}))[0], [])
        self.assertEqual(self.prepare(row(data={"bizNo": "1234567890", "value": float("nan")}))[0], [])

    def test_malformed_future_and_undated_sources_are_rejected(self):
        for value in (None, "2026-02-30", "2026-09-30junk", "2099-01-01", "2026Q4"):
            with self.subTest(value=value):
                self.assertEqual(self.prepare(row(as_of=value))[0], [])
        for collected in (None, "junk", "2099-01-01T00:00:00Z", "2026-10-28T00:00:00"):
            self.assertEqual(self.prepare(row(collected_at=collected))[0], [])

    def test_original_period_precision_and_separate_collection_timestamp_are_kept(self):
        for raw, precision, parsed in (("2026", "year", "2026-01-01"), ("202609", "month", "2026-09-01"),
                                       ("2026Q3", "quarter", "2026-09-30")):
            accepted, _ = self.prepare(row(as_of=raw))
            self.assertEqual((accepted[0]["as_of_raw"], accepted[0]["as_of_precision"], accepted[0]["as_of"]),
                             (raw, precision, parsed))
            self.assertTrue(accepted[0]["collected_at"].startswith("2026-10-28"))

    def test_repeat_collection_has_stable_key_but_changed_evidence_is_new(self):
        accepted, summary = self.prepare(row(), row(collected_at="2026-10-28T01:00:00Z"), row(text="수정된 공식 수치"))
        self.assertEqual(len(accepted), 2)
        self.assertEqual(summary["duplicate_count"], 1)
        repeated, _ = self.prepare(row(collected_at="2026-10-28T02:00:00Z"))
        self.assertEqual(accepted[0]["record_key"], repeated[0]["record_key"])

    def test_parameterized_insert_is_append_only_and_counts_conflicts(self):
        accepted, _ = self.prepare(row(title="회사 '); DROP TABLE x; --"), row(text="두 번째 공식 수치"))
        conn = Mock()
        conn.execute.return_value.fetchone.side_effect = [(accepted[0]["record_key"],), None]
        result = store.insert_records(conn, accepted)
        self.assertEqual(result, {"attempted": 2, "inserted": 1, "duplicates": 1})
        sql, params = conn.execute.call_args_list[0].args
        self.assertIn("ON CONFLICT (record_key) DO NOTHING", sql)
        self.assertNotIn("DROP TABLE", sql)
        self.assertIn("DROP TABLE", str(params))
        self.assertNotIn("UPDATE", sql)
        conn.commit.assert_not_called()

    def test_mutated_reviewed_payload_is_rejected_before_any_insert(self):
        accepted, _ = self.prepare(row())
        accepted[0]["payload_json"]["accountId"] = "private-account"
        conn = Mock()
        with self.assertRaises(ValueError):
            store.insert_records(conn, accepted)
        conn.execute.assert_not_called()

    def test_cli_defaults_to_dry_run_without_loading_database_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = {}
            for name, data in (("company", COMPANY), ("bundle", bundle(row())), ("policies", POLICIES)):
                path = Path(temp) / (name + ".json")
                path.write_text(json.dumps(data))
                paths[name] = str(path)
            args = ["store", "--cutoff", "2026-10-29"]
            for name, path in paths.items():
                args += ["--" + name, path]
            stream = io.StringIO()
            with patch("sys.argv", args), patch.object(store, "load_config", return_value=CONFIG), \
                    patch.object(store, "secret_for_env") as secret, redirect_stdout(stream):
                store.main()
            secret.assert_not_called()
            output = json.loads(stream.getvalue())
            self.assertEqual(output["mode"], "dry_run")
            self.assertEqual(output["accepted_count"], 1)

    def test_audited_adapter_preserves_public_xbrl_concepts_but_blocks_account_ids(self):
        from connector.reviewed_import import prepare_collection
        policies = {"dart_financial": {**POLICIES["official"],
                    "public_data_fields": ["bizNo", "account_id", "value"]}}
        config = {"connectors": {"dart_financial": {"authority": "primary", "tier": 1}}}
        public = row(provider="dart_financial", data={"bizNo": "1234567890", "account_id": "ifrs-full_Assets"},
                     text="account_id: ifrs-full_Assets\nvalue: 10")
        private = row(provider="dart_financial", data={"bizNo": "1234567890", "account_id": "private-account"})
        accepted, review = prepare_collection([{"company": COMPANY, "records": [public, private]}], [],
                                             policies, "2026-10-29", config=config)
        self.assertEqual(review["accepted_count"], 1)
        self.assertEqual(review["rejected_count"], 1)
        self.assertEqual(accepted[0]["payload_json"]["data"]["financial_concept_id"], "ifrs-full_Assets")
        self.assertNotIn("account_id", accepted[0]["payload_json"]["data"])


if __name__ == "__main__":
    unittest.main()
