#!/usr/bin/env python3
"""Exercise the public recovery and deletion models against hand calculations."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from local_tmp import local_tmp
from nfr import EXITS, validate

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples/invoice/operational"
SAFETY = "safety no_resource_overcommit"
RESTORE_RESPONSE = "contract Exercise #1 response"
DELETE_AUTH = "contract Exercise #1 invariant"
DELETE_VERSION = "contract Exercise #2 same_version"
DELETE_RESPONSE = "contract Exercise #3 response"
DEADLOCK = "diagnostic:W-DEADLOCK-0"


def equal(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}: expected {expected!r}, observed {actual!r}")


def substitute(source, old, new):
    equal(source.count(old), 1, old)
    return source.replace(old, new)


def execute(output, label, source, relca, verdict):
    path = output / f"{label}.relca"
    path.write_text(source, encoding="utf-8")
    cmd = [str(relca), "explain", str(path)]
    result = subprocess.run(cmd, capture_output=True, cwd=ROOT)
    (output / f"{label}.stdout").write_bytes(result.stdout)
    (output / f"{label}.stderr").write_bytes(result.stderr)
    (output / f"{label}.run.json").write_text(json.dumps({
        "command": cmd, "exit": result.returncode,
        "sha256": sha256(path.read_bytes()).hexdigest(),
    }, indent=2) + "\n")
    equal(result.returncode, EXITS[verdict], f"{label} exit")
    report = json.loads(result.stdout)
    equal(report["verdict"], verdict, f"{label} verdict")
    equal(report["model"]["sha256"], sha256(path.read_bytes()).hexdigest(), f"{label} model hash")
    return report


def verify(report, properties, terminals, truncated, deadlock=False):
    got = {row["id"]: row["verdict"] for row in report["properties"]}
    equal(len(got), len(report["properties"]), "one row per property")
    equal(got, properties, "property verdicts")
    got = {row["end"]: (row["elapsed"]["min"], row["elapsed"]["max"])
           for row in report["terminals"]}
    equal(got, {end: (minute, minute) for end, minute in terminals.items()}, "terminal times")
    equal(report["bounds"]["truncated"], truncated, "cut")
    equal(any(row["code"] == "W-DEADLOCK-0" for row in report["diagnostics"]), deadlock, "deadlock")


def witness(report, property_id):
    matches = [row for row in report["explanation"]["counterexamples"] if row["id"] == property_id]
    equal(len(matches), 1, property_id)
    example = matches[0]
    case_id = None if property_id == DEADLOCK else 1
    equal((example["status"], example["replay"]["status"], example["case_id"]),
          ("verified", "verified", case_id), f"{property_id} replay")
    return example


def events(example, keys):
    actual = []
    for step in example["steps"]:
        for event in step["events"]:
            if "kind" not in event:
                continue
            key = ".".join((event["actor"], event["capability"], event["kind"])) if event["actor"] else event["kind"]
            if key in keys:
                actual.append((key, event["case_id"], step["time"], event["result"]))
    return actual


def expect_events(example, expected):
    equal(events(example, {row[0] for row in expected}), [(key, 1, at, result) for key, at, result in expected],
          f"{example['id']} witness events")


def failure_step(example, kind, time, deadline):
    matches = [step for step in example["steps"] if step["violation"]]
    equal(len(matches), 1, "one violation event")
    step = matches[0]
    equal((step["kind"], step["time"], step["violation"]["deadline"]),
          (kind, time, deadline), "violation stage")
    return step


def recovery_checks(output, relca):
    base = (EXAMPLES / "recovery.relca").read_text(encoding="utf-8")
    within = {SAFETY: "satisfied", "reachable end.resumed": "satisfied",
              "recoverable end": "satisfied", "terminating end": "satisfied",
              RESTORE_RESPONSE: "satisfied"}
    report = execute(output, "recovery-at-limit", base, relca, "satisfied")
    verify(report, within, {"resumed": 60}, False)

    late = substitute(base, "duration fixed 10min", "duration fixed 11min")
    report = execute(output, "recovery-late", late, relca, "violated")
    verify(report, {**within, RESTORE_RESPONSE: "violated"}, {"resumed": 61}, False)
    example = witness(report, RESTORE_RESPONSE)
    expect_events(example, [
        ("Monitor.detect.start", 0, None), ("Monitor.detect.finish", 5, "ok"),
        ("OnCall.contact.finish", 10, "ok"), ("Restore.restore.finish", 50, "ok"),
        ("Check.reconcile.start", 50, None),
    ])
    failure_step(example, "advance", 61, 60)

    cut = substitute(base, "clock 70min", "clock 59min")
    report = execute(output, "recovery-cut", cut, relca, "inconclusive")
    verify(report, dict.fromkeys(within, "inconclusive"), {}, True)

    mixed = substitute(base, "duration fixed 5min; result nondet { ok } } }\n  actor Restore",
                       "duration fixed 5min; result nondet { ok, unavailable } } }\n  actor Restore")
    report = execute(output, "recovery-dead-end", mixed, relca, "violated")
    verify(report, {**within, "terminating end": "violated", "recoverable end": "violated",
                    RESTORE_RESPONSE: "violated"}, {"resumed": 60}, False, deadlock=True)
    example = witness(report, RESTORE_RESPONSE)
    failure_step(example, "deadlock", 11, 60)
    expect_events(witness(report, DEADLOCK), [
        ("OnCall.contact.finish", 10, "unavailable"), ("BackupOnCall.escalate.finish", 11, "ok"),
        ("Blocked.resume.queue", 11, None),
    ])

    clear = substitute(base, "incident: bool = true", "incident: bool = false")
    clear = substitute(clear, "verify reachable end.resumed", "verify reachable end.normal")
    report = execute(output, "recovery-no-incident", clear, relca, "vacuous")
    del within["reachable end.resumed"]
    verify(report, {**within, "reachable end.normal": "satisfied", RESTORE_RESPONSE: "vacuous"},
           {"normal": 0}, False)
    return {
        "exercise": [
            {"case": "at_limit", "resumed_minute": 60, "deadlock": False, "cut": False,
             "response": "satisfied"},
            {"case": "late", "resumed_minute": 61, "deadlock": False, "cut": False,
             "response": "violated"},
            {"case": "cut", "resumed_minute": None, "deadlock": False, "cut": True,
             "response": "inconclusive"},
            {"case": "dead_end", "resumed_minute": 60, "deadlock_minute": 11, "cut": False,
             "response": "violated"},
            {"case": "no_incident", "resumed_minute": None, "deadlock": False, "cut": False,
             "response": "vacuous"},
        ],
        "operations": {
            "rto": "pending", "incident_owner": "pending", "resume_approver": "pending",
            "availability": "pending", "alternate_team": "pending", "retry_limit": "pending",
            "unknown_result": "pending",
            "recovery_exercise": "not_run", "backup_exists": "unverified",
            "restore_possible": "unverified", "recovery_loss_tolerance": "pending",
        },
    }


def request_time(output, label, source, relca, expected_minute):
    probe = substitute(source, "  contract Exercise {",
                       "  contract Exercise {\n    invariant Cleanup.request.commit -> approval == denied && approval == ok")
    report = execute(output, f"{label}-commit-observation", probe, relca, "violated")
    example = witness(report, DELETE_AUTH)
    expect_events(example, [("Cleanup.request.commit", expected_minute, "ok")])
    minutes = [step["time"] for step in example["steps"] if step["violation"]]
    equal(minutes, [expected_minute], "commit event time")
    return minutes[0]


def retention_case(output, label, source, relca, request, confirmed, expected, properties,
                   terminal="confirmed"):
    verdict = "violated" if "violated" in properties.values() else "satisfied"
    report = execute(output, label, source, relca, verdict)
    verify(report, properties, {terminal: request if confirmed is None else confirmed}, False)
    requested_at = request_time(output, label, source, relca, request)
    confirmed_at = next((row["elapsed"]["min"] for row in report["terminals"]
                         if row["end"] == "confirmed"), None)
    reported_properties = {row["id"]: row["verdict"] for row in report["properties"]}
    observed = {
        "early_removal": "violated" if requested_at < 10 else "satisfied",
        "completion_by_deadline": "satisfied" if confirmed_at is not None and confirmed_at <= 15 else "violated",
        "same_version_authority": (
            "satisfied" if all(reported_properties[key] == "satisfied" for key in (DELETE_AUTH, DELETE_VERSION))
            else "violated"
        ),
    }
    equal(observed["completion_by_deadline"], reported_properties[DELETE_RESPONSE],
          f"{label} confirmation agrees with response contract")
    equal(tuple(observed.values()), expected, f"{label} independent event rules")
    return report, {"case": label, "request_minute": requested_at, "confirmed_minute": confirmed_at,
                    "checks": observed}


def deletion_checks(output, relca):
    base = (EXAMPLES / "deletion.relca").read_text(encoding="utf-8")
    allowed = {SAFETY: "satisfied", DELETE_AUTH: "satisfied",
               DELETE_VERSION: "satisfied", DELETE_RESPONSE: "satisfied"}
    records = []
    for minute, early, response in [
        (9, "violated", "satisfied"), (10, "satisfied", "satisfied"),
        (15, "satisfied", "satisfied"), (16, "satisfied", "violated"),
    ]:
        source = substitute(base, "wait 7min", f"wait {minute - 3}min")
        report, row = retention_case(output, f"delete-at-{minute}", source, relca, minute, minute,
                                     (early, response, "satisfied"), {**allowed, DELETE_RESPONSE: response})
        records.append(row)
        if response == "violated":
            failure_step(witness(report, DELETE_RESPONSE), "advance", 16, 15)

    denied = substitute(base, "result nondet { ok } } }\n  actor Cleanup",
                        "result nondet { denied } } }\n  actor Cleanup")
    report, row = retention_case(output, "delete-unapproved", denied, relca, 10, 10,
                                 ("satisfied", "satisfied", "violated"), {**allowed, DELETE_AUTH: "violated"})
    expect_events(witness(report, DELETE_AUTH), [("Review.approve.finish", 2, "denied"),
                                                ("Cleanup.request.commit", 10, "ok")])
    records.append(row)

    other = substitute(base, "approval = Review.approve(record)",
                       "other = Source.issue()\n    approval = Review.approve(other)")
    other = substitute(other, "wait 7min", "wait 6min")
    report, row = retention_case(output, "delete-other-record", other, relca, 10, 10,
                                 ("satisfied", "satisfied", "violated"), {**allowed, DELETE_VERSION: "violated"})
    example = witness(report, DELETE_VERSION)
    expect_events(example, [("Source.issue.finish", 1, "invoice"), ("Source.issue.finish", 2, "invoice"),
                            ("Review.approve.finish", 3, "ok"), ("Cleanup.request.commit", 10, "ok")])
    records.append(row)

    request_only = substitute(base, "    end confirmed",
                              "    if requested == denied { end confirmed } else { end requested_only }")
    report, row = retention_case(output, "delete-request-only", request_only, relca, 10, None,
                                 ("satisfied", "violated", "satisfied"), {**allowed, DELETE_RESPONSE: "violated"},
                                 "requested_only")
    failure_step(witness(report, DELETE_RESPONSE), "end", 10, 15)
    records.append(row)

    delayed = substitute(base, "wait 7min", "wait 11min")
    delayed = substitute(delayed, "  process DeleteOne {",
                         "  actor Check { capacity 1; capability confirm() -> Ack { duration fixed 2min; result nondet { ok } } }\n"
                         "  process DeleteOne {")
    delayed = substitute(delayed, "include [Source, Review, Cleanup]", "include [Source, Review, Cleanup, Check]")
    delayed = substitute(delayed, "    end confirmed", "    checked = Check.confirm()\n    end confirmed")
    report, row = retention_case(output, "delete-delayed-confirmation", delayed, relca, 14, 16,
                                 ("satisfied", "violated", "satisfied"), {**allowed, DELETE_RESPONSE: "violated"})
    failure_step(witness(report, DELETE_RESPONSE), "advance", 16, 15)
    records.append(row)

    cut = substitute(substitute(base, "wait 7min", "wait 12min"), "clock 20min", "clock 14min")
    report = execute(output, "delete-cut", cut, relca, "inconclusive")
    verify(report, dict.fromkeys(allowed, "inconclusive"), {}, True)
    records.append({"case": "delete-cut", "request_minute": None, "confirmed_minute": None,
                    "checks": dict.fromkeys(("early_removal", "same_version_authority",
                                             "completion_by_deadline"), "inconclusive")})
    return {
        "synthetic_rules": {"clock_origin": 0, "earliest_request_minute": 10,
                            "confirmation_deadline_minute": 15},
        "exercise": records,
        "operations": {
            "retention_owner": "pending", "calendar": "unverified", "legal_hold_reason": "pending",
            "release_condition": "pending", "hold_exemption": "unconfirmed",
            "specialist_approval": "pending", "physical_erasure": "unverified",
            "copies_backups_external_storage": "outside_model_cut",
        },
    }


def verify_examples(output, relca):
    requirement_path = EXAMPLES / "pending-requirements.json"
    record = json.loads(requirement_path.read_text(encoding="utf-8"))
    requirements = validate(record)
    for key in ("EX-RECOVERY", "EX-DELETION"):
        row = requirements[key]
        equal((row["origin"], row["methods"], bool(row["pending"])), ("placeholder", [], True),
              "operational evidence remains pending")
    equal([row["requirement_id"] for row in record["evidence"]], ["EX-DELETION-RULE"],
          "only the synthetic approval has evidence")
    summary = {
        "relca_binary_sha256": sha256(relca.read_bytes()).hexdigest(),
        "recovery": recovery_checks(output, relca),
        "deletion": deletion_checks(output, relca),
    }
    (output / "reports.json").write_text(json.dumps(summary, indent=2) + "\n")
    verify_review_page(output, requirement_path)


def verify_review_page(output, requirements):
    html = output / "requirements.html"
    command = [sys.executable, "-B", ROOT / "skills/relca-model/scripts/review_page.py",
               "--model", EXAMPLES / "recovery.relca", "--check", output / "recovery-at-limit.stdout",
               "--check-exit", "0", "--nfr", requirements, "--no-mermaid", "-o", html]
    rendered = subprocess.run(command, capture_output=True, text=True, cwd=ROOT)
    (output / "review-page.stdout").write_text(rendered.stdout, encoding="utf-8")
    (output / "review-page.stderr").write_text(rendered.stderr, encoding="utf-8")
    (output / "review-page.run.json").write_text(json.dumps({
        "command": list(map(str, command)), "exit": rendered.returncode,
    }, indent=2) + "\n")
    equal(rendered.returncode, 0, rendered.stderr)
    text = html.read_text(encoding="utf-8")
    html_section = text.split('<section id="nfr">', 1)[1].split("</section>", 1)[0]
    payload = text.split('<script type="application/json" id="review-data">', 1)[1].split("</script>", 1)[0]
    entries = {entry["requirement"]["id"]: entry for entry in json.loads(payload)["nfr"]}
    for name, state, verdict in (
        ("EX-RECOVERY-DRILL", "未実施", None),
        ("EX-DELETION-RULE", "人の確認記録", "satisfied"),
        ("EX-DELETION-ERASURE", "未実施", None),
    ):
        rows = entries[name]["rows"]
        equal([(row["method"], row["state"], row.get("verdict")) for row in rows],
              [("human", state, verdict)], f"{name} review evidence")
        visible = html_section.split(f"<h3>{name} v1</h3>", 1)[1].split("<h3>", 1)[0]
        equal(state in visible, True, f"{name} visible status")
        if name == "EX-DELETION-RULE":
            equal(bool(rows[0].get("href")), True, "specialist approval artifact link")
        else:
            equal(any(row.get("evidence") for row in rows), False, f"{name} still unverified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--relca", type=Path, default=ROOT / "target/debug/relca")
    parser.add_argument("--output", type=Path, help="new directory to retain synthetic fixtures and reports")
    args = parser.parse_args()
    try:
        relca = args.relca.resolve(strict=True)
        if args.output:
            output = args.output.resolve()
            output.mkdir()
            verify_examples(output, relca)
        else:
            directory = local_tmp(ROOT)
            directory.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix="operational-checks-", dir=directory) as temp:
                verify_examples(Path(temp), relca)
        print("Operational examples: recovery and deletion matched the finite expectations.")
        return 0
    except (IndexError, KeyError, OSError, TypeError, ValueError) as error:
        print(f"Operational examples: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
