import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server
from agent import GUARD_MODEL, guard_sie, process


def passing_guard(message):
    return {"status": "passed", "model": "test-double"}


class PayFollowTests(unittest.TestCase):
    def run_sample(self, name, guard=passing_guard):
        fmt, filename = server.SAMPLES[name]
        source = (server.ROOT / "samples" / filename).read_bytes()
        return process(fmt, server.decode(fmt, source), guard)

    def test_demonstration_cases(self):
        expected = {
            "payment": ("reconcile_payment", "INV-1041", "en"),
            "clarify": ("ask_for_reference", None, "hi"),
            "promise": ("hold_promise", "INV-1042", "hi"),
            "invoice": ("draft_reminder", "INV-1041", "en"),
            "dispute": ("hold_dispute", "INV-1043", "en"),
        }
        for name, expectation in expected.items():
            with self.subTest(name=name):
                result = self.run_sample(name)
                self.assertEqual((result["action"], result["match"]["invoice_id"],
                                  result["extracted"]["language"]), expectation)
                self.assertEqual(result["ready_for_approval"], not expectation[0].startswith("hold_"))
        self.assertIn("कृपया", self.run_sample("clarify")["draft_message"])

    def test_document_conflict_and_malformed_payment(self):
        result = process("pdf", "Invoice: INV-1041\nAmount: 1", passing_guard)
        self.assertEqual(result["action"], "hold_mismatch")
        with self.assertRaises(ValueError):
            process("csv", "date,payer,amount_inr,utr,reference\n2026-12-08,A,18400,wrong,1041", passing_guard)

    def test_sie_adapter_passes_only_a_safe_verdict(self):
        with patch.dict("os.environ", {"SIE_BASE_URL": "http://sie.test"}), patch("sie_sdk.SIEClient") as client:
            extract = client.return_value.extract
            extract.return_value = {"classifications": [{"label": "safe", "score": .94}]}
            self.assertEqual(guard_sie("Please share your invoice number.")["status"], "passed")
            extract.assert_called_once_with(GUARD_MODEL, {"text": "Please share your invoice number."},
                                            labels=["safe", "unsafe"])
            extract.return_value = {"classifications": [{"label": "unsafe", "score": .97}]}
            self.assertEqual(guard_sie("example")["status"], "blocked")
            extract.side_effect = TimeoutError
            self.assertEqual(guard_sie("example")["status"], "unavailable")

    def test_guard_hold_and_approval(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server, "DATABASE", Path(tmp) / "test.sqlite3"):
            blocked = self.run_sample("invoice", lambda message: {"status": "unavailable"})
            payment = self.run_sample("payment")
            with server.database() as conn:
                conn.executemany("INSERT INTO decisions(id,payload) VALUES(?,?)",
                                 [(key, json.dumps(decision)) for key, decision in
                                  [("blocked", blocked), ("pay", payment), ("replay", payment)]])
            with self.assertRaisesRegex(ValueError, "passing guard"):
                server.approve("blocked")
            approved = server.approve("pay")
            self.assertEqual(approved["ledger_update"]["balance_paise"], 0)
            self.assertEqual(approved, server.approve("pay"))
            with self.assertRaisesRegex(ValueError, "already"):
                server.approve("replay")


if __name__ == "__main__":
    unittest.main()
