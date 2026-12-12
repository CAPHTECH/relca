#!/usr/bin/env python3
"""Exercise the record tool against the current build and hand-calculated cases."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from local_tmp import local_tmp


ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "examples/invoice/nfr"
MODEL = SAMPLES / "model.relca"
REQUIREMENTS = SAMPLES / "requirements.json"
BIN = ROOT / "target/debug/relca"


class Requirements(unittest.TestCase):
    def setUp(self):
        directory = local_tmp(ROOT)
        directory.mkdir(parents=True, exist_ok=True)
        temporary = TemporaryDirectory(prefix="nfr-", dir=directory)
        self.addCleanup(temporary.cleanup)
        self.temp = Path(temporary.name)
        self.document = json.loads(REQUIREMENTS.read_bytes())

    def write(self, name, data):
        path = self.temp / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def run_nfr(self, *args, error=None, decode=True):
        run = subprocess.run([sys.executable, "-B", ROOT / "scripts/nfr.py", *args],
                             capture_output=True, text=True, cwd=ROOT)
        if error is None:
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout) if decode else run.stdout.strip()
        self.assertEqual(run.returncode, 3, run.stderr)
        self.assertEqual(run.stdout, "")
        self.assertIn(error, run.stderr)

    def variant(self, name, before, after):
        source = MODEL.read_text(encoding="utf-8")
        self.assertIn(before, source)
        model = self.temp / f"{name}.relca"
        model.write_text(source.replace(before, after, 1), encoding="utf-8")
        return model

    def run_model(self, model, command="check", *options):
        report = self.temp / f"{model.stem}.{command}.json"
        run = subprocess.run([BIN, command, model, *options], capture_output=True, cwd=ROOT)
        report.write_bytes(run.stdout)
        return report, run

    def record(self, model, report, exit_code, kind, reference, *,
               file=REQUIREMENTS, req="INV-01", evidence_id="MODEL-1", error=None):
        model_before, report_before = model.read_bytes(), report.read_bytes()
        out = self.run_nfr("record-model", file, "--model", model, "--report", report,
                           "--exit", str(exit_code), "--build", "test-build",
                           "--requirement", req, "--id", evidence_id,
                           "--artifact", report.name, "--kind", kind,
                           "--reference", reference, error=error)
        self.assertEqual(model.read_bytes(), model_before)
        self.assertEqual(report.read_bytes(), report_before)
        return out

    def test_round_trip_adoption_and_external_attachment(self):
        self.assertEqual(self.run_nfr("validate", REQUIREMENTS), self.document)
        model_report, run = self.run_model(MODEL)
        observed = self.record(MODEL, model_report, run.returncode, "cohort", "OnTime")
        condition = {"operation": "Ledger.post", "operator": "<=", "value": 2,
                     "unit": "min", "origin": "derived", "source": "合成モデルと手計算"}
        observed["candidates"] = [
            {"id": "OPT-A", "requirement_id": "INV-01", "revision": 1,
             "conditions": [condition], "evidence_ids": ["MODEL-1"]},
            {"id": "OPT-B", "requirement_id": "INV-01", "revision": 1,
             "conditions": [dict(condition, value=3)], "evidence_ids": []},
            {"id": "OPT-C", "requirement_id": "INV-01", "revision": 1,
             "conditions": [dict(condition, origin="placeholder")], "evidence_ids": []},
        ]
        options = self.write("candidates.json", observed)
        self.assertEqual(self.run_nfr("export", options)["adopted_conditions"], [])
        adoption = {"candidate_id": "OPT-A", "status": "adopted", "actor": "請求責任者",
                    "at": "2026-01-02T10:00:00+09:00", "reason": "合成例の選択", "target_revision": 1}
        adoption["subject_sha256"] = self.run_nfr("digest", options, "--candidate", "OPT-A", decode=False)
        draft_subject = self.run_nfr("digest", options, "--candidate", "OPT-C", decode=False)
        observed["decisions"] = [adoption, dict(adoption, candidate_id="OPT-C", subject_sha256=draft_subject)]
        adopted = self.write("adopted.json", observed)
        out = self.run_nfr("export", adopted, "--model", MODEL)
        self.assertEqual(out["adopted_conditions"], [{
            "candidate_id": "OPT-A", "requirement_id": "INV-01", "revision": 1, "conditions": [condition],
        }])
        for edited, key, value in (
            (observed["candidates"][0]["conditions"][0], "value", 3),
            (observed["requirements"][0], "text", "更新した原要求"),
            (observed["requirements"][0]["goal"], "window", "変更した測定窓"),
        ):
            with self.subTest(changed=key):
                original = edited[key]
                edited[key] = value
                changed = self.write("modified.json", observed)
                view = self.run_nfr("export", changed)
                self.assertEqual(view["adopted_conditions"], [])
                self.assertEqual(view["document"]["decisions"][0], adoption)
                edited[key] = original
        test_input = self.write("synthetic-input.json", {"operation": "Ledger.post"})
        artifact = self.write("synthetic-report.json", {"example_only": True, "checks": 1})
        observed["evidence"].append({
            "id": "OPERATION-EXAMPLE", "requirement_id": "INV-01", "revision": 1, "method": "k6",
            "input_sha256": sha256(test_input.read_bytes()).hexdigest(), "artifact": artifact.name,
            "artifact_sha256": sha256(artifact.read_bytes()).hexdigest(),
            "result": {"verdict": "satisfied", "reason": "synthetic example only"},
        })
        observed["candidates"][0]["evidence_ids"].append("OPERATION-EXAMPLE")
        with_external = self.write("with-external.json", observed)
        self.assertEqual(self.run_nfr("export", with_external)["adopted_conditions"], out["adopted_conditions"])
        withdrawn = dict(adoption, status="withdrawn", at="2026-01-03T10:00:00+09:00")
        observed["decisions"].append(withdrawn)
        after = self.write("after-trial.json", observed)
        self.assertEqual(self.run_nfr("validate", after), observed)
        past_model = self.variant("new-model", "InvoiceDeadline", "InvoiceDeadlineNew")
        out = self.run_nfr("export", after, "--model", past_model)
        self.assertEqual(out["document"], observed)
        self.assertEqual(out["model_evidence"], [{"evidence_id": "MODEL-1", "applicability": "historical"}])
        self.assertEqual(out["document"]["requirements"][-1], self.document["requirements"][-1])
        self.assertEqual(out["document"]["decisions"][-1], withdrawn)
        self.assertEqual(out["adopted_conditions"], [])

    def test_exact_boundary_and_failures(self):
        variant = self.variant("miss", "0.95: pass; 0.05: fail", "0.94: pass; 0.06: fail")
        truncated = self.variant("cutoff", "clock 65min", "clock 64min")
        withdrawn = self.variant("defer", "Payment timing and errors\"",
                                 "Payment timing and errors\"\n    defer Resubmission reason \"out of scope\" loses \"rework\"")
        for model, exit_code, verdict, value in (
            (MODEL, 0, "satisfied", "19/20"),
            (variant, 0, "violated", "47/50"),
            (truncated, 2, "inconclusive", None),
            (withdrawn, 0, "inconclusive", None),
        ):
            with self.subTest(model=model.name):
                report, run = self.run_model(model)
                self.assertEqual(run.returncode, exit_code, run.stderr)
                record = self.record(model, report, exit_code, "cohort", "OnTime")["evidence"][0]
                evaluation = record["model_evaluation"]
                self.assertEqual(record["result"]["verdict"], verdict)
                self.assertEqual(evaluation["exit"], exit_code)
                self.assertEqual(record["artifact_sha256"], sha256(run.stdout).hexdigest())
                self.assertEqual(evaluation["bounds"], json.loads(run.stdout)["bounds"])
                self.assertEqual(evaluation["assumptions"], json.loads(run.stdout)["assumptions"])
                self.assertEqual(evaluation["cut"]["exclude"][0]["loses"], "Payment timing and errors")
                self.assertEqual(evaluation["reference_result"]["row"]["value"]["lower"], value)
                if model == withdrawn:
                    self.assertEqual(record["result"]["reason"], "not_configured")
                    self.assertTrue(evaluation["cut"]["defer_effects"]["process"])
                quantile = self.record(model, report, exit_code, "quantile", "PostedP95")["evidence"][0]
                self.assertEqual(quantile["result"]["verdict"], verdict)

    def test_property_location_and_undeclared_cut(self):
        model = ROOT / "fixtures/contract-invariant.broken-cut-guard/model.relca"
        report, run = self.run_model(model, "explain")
        self.assertEqual(run.returncode, 1, run.stderr)
        captured = self.record(model, report, 1, "property", "contract Controls #1 invariant",
                               req="INV-02")["evidence"][0]
        evaluation = captured["model_evaluation"]
        self.assertIn(b"W-CUT-0", run.stderr)
        self.assertEqual(evaluation["cut"], "undeclared")
        self.assertEqual(captured["result"]["verdict"], "violated")
        self.assertEqual(evaluation["location"],
                         json.loads(run.stdout)["explanation"]["counterexamples"][0]["property_location"])
        self.assertIsNone(evaluation["location_unknown_reason"])

    def test_rejects_bad_record_and_report(self):
        self.run_nfr("validate", SAMPLES / "broken-missing-population.json",
                     error="$.requirements[0].goal.population")
        report, run = self.run_model(MODEL)
        captured = self.record(MODEL, report, 0, "quantile", "PostedP95")
        for container, key, invalid, location in (
            (["requirements", 1], "id", "INV-01", "$.requirements[1].id"),
            (["requirements", 0, "goal"], "threshold", "38/40", "$.requirements[0].goal.threshold"),
            (["requirements", 0, "goal"], "unit", "sec", "$.requirements[0].goal.unit"),
            (["evidence", 0, "model_evaluation"], "exit", 1, "$.evidence[0].model_evaluation.exit"),
            (["evidence", 0], "requirement_id", "INV-05", "$.evidence[0].requirement_id"),
            (["evidence", 0], "revision", 2, "$.evidence[0].revision"),
            ([], "schema", "relca-nfr/v2", "$.schema"),
        ):
            with self.subTest(field=location):
                document = deepcopy(captured)
                row = document
                for part in container:
                    row = row[part]
                row[key] = invalid
                self.run_nfr("validate", self.write("broken.json", document), error=location)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.record(MODEL, report, 1, "quantile", "PostedP95", error="--exit")
        self.record(MODEL, report, 0, "quantile", "Missing", error="report.quality.quantiles")
        other = self.variant("other", "InvoiceDeadline", "OtherModel")
        self.record(other, report, 0, "quantile", "PostedP95", error="report.model.sha256")
        self.document["requirements"][0]["goal"]["exclusions"] = ["exclude returned"]
        different = self.write("different.json", self.document)
        incompatible = self.record(MODEL, report, 0, "quantile", "PostedP95", file=different)
        self.assertEqual(incompatible["evidence"][0]["result"], {
            "verdict": "inconclusive", "reason": "goal_and_report_reference_do_not_match",
        })


if __name__ == "__main__":
    unittest.main()
