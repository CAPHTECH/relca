#!/usr/bin/env python3
"""Validate, record model evidence, and export local requirement records."""

import argparse
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
import json
import operator
from pathlib import Path
import re
import sys


SCHEMA_PATH = Path(__file__).resolve().parents[1] / "docs/guide/relca-nfr-v1.schema.json"
EXITS = {
    "satisfied": 0,
    "violated": 1,
    "inconclusive": 2,
    "invalid": 3,
    "unsupported": 4,
    "vacuous": 5,
}
OPERATORS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt}
JSON_TYPES = {
    "object": dict, "array": list, "string": str,
    "integer": int, "boolean": bool, "null": type(None),
}


class Invalid(ValueError):
    pass


def require(condition, path, message):
    if not condition:
        raise Invalid(f"{path}: {message}")


def load_json(path, data=None):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, path, f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    def constant(value):
        raise Invalid(f"{path}: non-JSON value {value}")

    try:
        if data is None:
            data = path.read_bytes()
        return json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (json.JSONDecodeError, UnicodeError) as error:
        raise Invalid(f"{path}: {error}") from error


def check_shape(value, rules, defs, path):
    """Apply the small set of JSON Schema keywords used by the bundled schema."""
    if "$ref" in rules:
        check_shape(value, defs[rules["$ref"].removeprefix("#/$defs/")], defs, path)
        return
    if "const" in rules:
        require(value == rules["const"], path, f"expected {rules['const']!r}")
    if "enum" in rules:
        require(value in rules["enum"], path, f"expected one of {rules['enum']}")
    if "type" in rules:
        allowed = rules["type"]
        allowed = [allowed] if isinstance(allowed, str) else allowed
        require(type(value) in [JSON_TYPES[name] for name in allowed], path,
                f"expected {' or '.join(allowed)}")
    if isinstance(value, dict):
        fields = rules.get("properties", {})
        for key in rules.get("required", []):
            require(key in value, f"{path}.{key}", "missing required field")
        for key, item in value.items():
            field = f"{path}.{key}"
            if key in fields:
                check_shape(item, fields[key], defs, field)
            elif rules.get("additionalProperties") is False:
                raise Invalid(f"{field}: unknown field")
    elif isinstance(value, list) and "items" in rules:
        require(len(value) >= rules.get("minItems", 0), path, "too few items")
        for index, item in enumerate(value):
            item_path = f"{path}[{index}]"
            check_shape(item, rules["items"], defs, item_path)
            if rules.get("uniqueItems"):
                require(item not in value[:index], item_path, "duplicate item")
    elif isinstance(value, str):
        require(len(value) >= rules.get("minLength", 0), path, "empty string")
        if "pattern" in rules:
            require(re.fullmatch(rules["pattern"], value) is not None, path, "invalid format")
    elif type(value) is int:
        require(value >= rules.get("minimum", value), path, "below minimum")
        require(value <= rules.get("maximum", value), path, "above maximum")


def named_rows(rows, key, field, path):
    require(isinstance(rows, list), path, "expected array")
    found = [row for row in rows if isinstance(row, dict) and row.get(field) == key]
    require(len(found) == 1, path, f"expected one row with {field} {key!r}")
    return found[0]


def number(value, path):
    require(isinstance(value, str), path, "expected a rational number encoded as a string")
    try:
        rational = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise Invalid(f"{path}: invalid rational number") from error
    require(str(rational) == value, path, "expected a reduced fraction")
    return rational


def result(verdict, reason=None):
    return {"verdict": verdict, "reason": reason}


def compare_interval(lo, hi, op, limit):
    # Each supported comparison is monotone, so checking the two ends suffices.
    test = OPERATORS[op]
    if test(lo, limit) and test(hi, limit):
        return result("satisfied")
    if not test(lo, limit) and not test(hi, limit):
        return result("violated")
    return result("inconclusive", "interval_crosses_threshold")


def metric_result(kind, row, definition, goal, path):
    require(isinstance(definition, dict), path, "missing quality property definition")
    compatible = (not goal["exclusions"] and goal["start"] == "case.received"
                  and definition.get("condition") == goal["end"]
                  and goal["end"].startswith("end."))
    threshold = number(goal["threshold"], path)
    if kind == "cohort":
        denominator = row.get("denominator")
        require(isinstance(denominator, dict), path, "missing cohort denominator")
        compatible = (compatible and definition.get("within") == goal["deadline"]
                      and row.get("form") == "ratio_of_expected_counts"
                      and denominator.get("kind") == "arrivals")
        count = denominator.get("count")
        if type(count) is not int or count <= 0:
            return result("inconclusive", "no_finite_positive_arrival_count")
        comparison, limit = goal["operator"], threshold
    else:
        compatible = (compatible and definition.get("within") is None
                      and row.get("form") == "all_arrivals"
                      and goal["operator"] == ">="
                      and number(row.get("p"), path) == threshold)
        comparison, limit = "<=", goal["deadline"]

    if not compatible:
        return result("inconclusive", "goal_and_report_reference_do_not_match")
    value = row.get("value")
    require(isinstance(value, dict), path, "missing metric value")
    reason = value.get("reason")
    if reason is not None:
        require(isinstance(reason, str), path, "invalid metric reason")
        if kind == "quantile" and reason == "beyond_reached_mass" and row.get("lower_bound") is None:
            return result("violated", reason)
        return result("inconclusive", reason)
    lo = number(value.get("lower"), f"{path}.value.lower")
    hi = number(value.get("upper"), f"{path}.value.upper")
    maximum = 1 if kind == "cohort" else hi
    require(0 <= lo <= hi <= maximum, path, "invalid metric interval")
    if kind == "quantile":
        require(lo.denominator == hi.denominator == 1, path, "expected integer minutes")
    return compare_interval(lo, hi, comparison, limit)


def assess_reference(evaluation, goal, path):
    ref = evaluation["reference"]
    snapshot = evaluation["reference_result"]
    row = snapshot.get("row")
    require(isinstance(row, dict), path, "missing referenced report row")
    kind = ref["kind"]
    if kind == "property":
        require(row.get("id") == ref["id"], path, "property ID does not match reference")
        verdict = row.get("verdict")
        require(isinstance(verdict, str) and verdict in EXITS, path, "unknown property verdict")
        if goal is not None:
            return result("inconclusive", "numeric_goal_requires_metric_reference")
        return result(verdict)
    require(row.get("name") == ref["id"], path, "metric ID does not match reference")
    definition = snapshot.get("property")
    name = row.get("numerator" if kind == "cohort" else "property")
    require(isinstance(definition, dict) and isinstance(name, str) and definition.get("name") == name,
            path, "metric property ID does not match definition")
    if goal is None:
        return result("inconclusive", "metric_reference_requires_numeric_goal")
    return metric_result(kind, row, definition, goal, path)


def index_by_id(rows, group, seen):
    index = {}
    for i, row in enumerate(rows):
        key = row["id"]
        path = f"$.{group}[{i}].id"
        require(key not in seen, path, f"duplicate ID {key!r}; first used at {seen.get(key)}")
        seen[key] = path
        index[key] = row
    return index


def requirement_for(row, requirements, path):
    requirement = requirements.get(row["requirement_id"])
    require(requirement is not None, f"{path}.requirement_id", "unknown requirement ID")
    require(row["revision"] == requirement["revision"], f"{path}.revision",
            f"unknown revision of {requirement['id']!r}")
    return requirement


def validate(document):
    schema = load_json(SCHEMA_PATH)
    check_shape(document, schema, schema["$defs"], "$")
    seen = {}
    requirements = index_by_id(document["requirements"], "requirements", seen)
    candidates = index_by_id(document["candidates"], "candidates", seen)
    evidence = index_by_id(document["evidence"], "evidence", seen)
    for i, row in enumerate(document["requirements"]):
        if "goal" in row:
            path = f"$.requirements[{i}].goal.threshold"
            require(0 <= number(row["goal"]["threshold"], path) <= 1, path,
                    "proportion must be between 0 and 1")
    for i, row in enumerate(document["evidence"]):
        path = f"$.evidence[{i}]"
        requirement = requirement_for(row, requirements, path)
        require(row["method"] in requirement["methods"], f"{path}.method",
                "method is not assigned to the requirement")
        evaluation = row.get("model_evaluation")
        require((row["method"] == "model") == (evaluation is not None),
                f"{path}.model_evaluation", "required for model evidence only")
        if evaluation is None:
            continue
        field = f"{path}.model_evaluation"
        require("artifact_sha256" in row, f"{path}.artifact_sha256", "missing report SHA-256")
        require(evaluation["model_sha256"] == row["input_sha256"], f"{field}.model_sha256",
                "does not match input_sha256")
        require(evaluation["exit"] == EXITS[evaluation["verdict"]], f"{field}.exit",
                f"exit contradicts report verdict {evaluation['verdict']!r}")
        cut = evaluation["cut"]
        require(isinstance(cut, dict) or cut in ("undeclared", "unresolved"), f"{field}.cut",
                "unknown Cut state")
        require((evaluation["location"] is None) == (evaluation["location_unknown_reason"] is not None),
                f"{field}.location_unknown_reason", "supply either a location or a reason it is unknown")
        require(row["result"] == assess_reference(
            evaluation, requirement.get("goal"), f"{field}.reference_result"),
            f"{path}.result", "does not match the referenced report result")
    for i, row in enumerate(document["candidates"]):
        path = f"$.candidates[{i}]"
        requirement_for(row, requirements, path)
        for j, key in enumerate(row["evidence_ids"]):
            field = f"{path}.evidence_ids[{j}]"
            match = evidence.get(key)
            require(match is not None, field, f"unknown evidence ID {key!r}")
            require((match["requirement_id"], match["revision"]) == (row["requirement_id"], row["revision"]),
                    field, "evidence refers to a different requirement or revision")
    last = {}
    for i, row in enumerate(document["decisions"]):
        path = f"$.decisions[{i}]"
        key = row["candidate_id"]
        require(key in candidates, f"{path}.candidate_id", f"unknown candidate ID {key!r}")
        require(row["target_revision"] == candidates[key]["revision"], f"{path}.target_revision",
                "does not match candidate requirement revision")
        try:
            at = datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
        except ValueError as error:
            raise Invalid(f"{path}.at: invalid timestamp") from error
        require(key not in last or at > last[key], f"{path}.at", "decision history must be chronological")
        last[key] = at
    return requirements


def select_report_row(report, reference):
    kind, key = reference["kind"], reference["id"]
    if kind == "property":
        return {"row": named_rows(report.get("properties"), key, "id", "report.properties")}
    quality = report.get("quality")
    require(isinstance(quality, dict), "report.quality", "missing quality result")
    group = "cohort" if kind == "cohort" else "quantiles"
    row = named_rows(quality.get(group), key, "name", f"report.quality.{group}")
    name = row.get("numerator" if kind == "cohort" else "property")
    require(isinstance(name, str), f"report.quality.{group}", "missing metric property ID")
    definition = named_rows(quality.get("properties"), name, "name", "report.quality.properties")
    return {"row": row, "property": {key: definition[key] for key in ("name", "condition", "within")}}


def record_model(args, document, requirements):
    requirement = requirements.get(args.requirement)
    require(requirement is not None, "--requirement", f"unknown requirement ID {args.requirement!r}")
    data = args.report.read_bytes()
    report = load_json(args.report, data)
    model_hash = sha256(args.model.read_bytes()).hexdigest()
    require(isinstance(report, dict) and report.get("mode") == "exhaustive",
            "report.mode", "expected exhaustive check or explain output")
    require(report.get("unit") == "min", "report.unit", "expected integer minutes")
    verdict = report.get("verdict")
    require(isinstance(verdict, str) and verdict in EXITS, "report.verdict", "unknown verdict")
    require(args.exit == EXITS[verdict], "--exit", f"exit contradicts report verdict {verdict!r}")
    require(report["model"]["sha256"] == model_hash, "report.model.sha256", "does not match model bytes")
    ledger = report["ledger"]
    require(ledger.get("schema") == "relca-conclusion-ledger/v1", "report.ledger.schema", "unsupported ledger")
    selection = ledger["execution"]["selection"]["effective"]
    command = "explain" if "explanation" in report else "check"
    reference = {"kind": args.kind, "id": args.reference}
    location = None
    if command == "explain" and args.kind == "property":
        locations = [row.get("property_location") for row in report["explanation"]["counterexamples"]
                     if row.get("id") == args.reference and row.get("property_location") is not None]
        if locations and all(item == locations[0] for item in locations):
            location = locations[0]
    evaluation = {
        "model_sha256": model_hash,
        "configuration": selection["configuration"]["value"],
        "scenario": selection["scenario"]["value"],
        "bounds": report["bounds"],
        "cut": report["cut"],
        "cut_context": report["cut_context"],
        "assumptions": report["assumptions"],
        "unchecked": {
            "report": report.get("unchecked", []),
            "quality": report.get("quality", {}).get("unchecked", []),
            "explanation": report.get("explanation", {}).get("unchecked", []),
        },
        "reference": reference,
        "reference_result": select_report_row(report, reference),
        "location": location,
        "location_unknown_reason": None if location else "report_has_no_unique_reference_location",
        "execution": {"version": ledger["producer"]["version"], "build": args.build, "command": command},
        "verdict": verdict,
        "exit": args.exit,
    }
    document["evidence"].append({
        "id": args.id,
        "requirement_id": args.requirement,
        "revision": requirement["revision"],
        "method": "model",
        "input_sha256": model_hash,
        "artifact": args.artifact,
        "artifact_sha256": sha256(data).hexdigest(),
        "result": assess_reference(evaluation, requirement.get("goal"), "report reference"),
        "model_evaluation": evaluation,
    })
    validate(document)
    return document


def decision_subject(requirement, candidate):
    subject = {"requirement": requirement, "candidate_id": candidate["id"],
               "conditions": candidate["conditions"]}
    encoded = json.dumps(subject, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def export(document, requirements, args):
    model_hash = sha256(args.model.read_bytes()).hexdigest() if args.model else None
    model_evidence = []
    for row in document["evidence"]:
        evaluation = row.get("model_evaluation")
        if evaluation is None:
            continue
        current = (evaluation["model_sha256"] == model_hash
                   and evaluation["configuration"] == args.configuration
                   and evaluation["scenario"] == args.scenario)
        applicability = "current" if current else ("historical" if model_hash else "unmatched")
        entry = {"evidence_id": row["id"], "applicability": applicability}
        if current:
            entry["result"] = row["result"]
        model_evidence.append(entry)

    decisions = {row["candidate_id"]: row for row in document["decisions"]}
    adopted = []
    for candidate in document["candidates"]:
        decision = decisions.get(candidate["id"])
        requirement = requirements[candidate["requirement_id"]]
        if (decision and decision["status"] == "adopted"
                and decision["subject_sha256"] == decision_subject(requirement, candidate)
                and "goal" in requirement and "pending" not in requirement
                and requirement["origin"] != "placeholder"
                and all(row["origin"] != "placeholder" for row in candidate["conditions"])):
            adopted.append({
                "candidate_id": candidate["id"],
                "requirement_id": requirement["id"],
                "revision": requirement["revision"],
                "conditions": candidate["conditions"],
            })
    return {
        "schema": "relca-nfr-export/v1",
        "document": document,
        "current_model": {
            "model_sha256": model_hash, "configuration": args.configuration, "scenario": args.scenario,
        },
        "model_evidence": model_evidence,
        "adopted_conditions": adopted,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("validate", help="validate and write the record to stdout")
    check.add_argument("file", type=Path)

    digest = commands.add_parser("digest", help="write the SHA-256 of a candidate's decision subject")
    digest.add_argument("file", type=Path)
    digest.add_argument("--candidate", required=True)

    record = commands.add_parser("record-model", help="append evidence from a check or explain JSON report")
    record.add_argument("file", type=Path)
    record.add_argument("--model", type=Path, required=True)
    record.add_argument("--report", type=Path, required=True)
    record.add_argument("--exit", type=int, required=True)
    record.add_argument("--build", required=True, help="commit, release ID or binary digest for the actual run")
    record.add_argument("--requirement", required=True)
    record.add_argument("--id", required=True, help="new evidence ID")
    record.add_argument("--artifact", required=True, help="durable reference to the report bytes")
    record.add_argument("--kind", choices=("property", "cohort", "quantile"), required=True)
    record.add_argument("--reference", required=True, help="exact property ID or metric name in the report")

    emit = commands.add_parser("export", help="write the record and a view of applicable evidence and decisions")
    emit.add_argument("file", type=Path)
    emit.add_argument("--model", type=Path)
    emit.add_argument("--configuration")
    emit.add_argument("--scenario")
    args = parser.parse_args()

    try:
        document = load_json(args.file)
        requirements = validate(document)
        if args.command == "digest":
            candidate = next((row for row in document["candidates"] if row["id"] == args.candidate), None)
            require(candidate is not None, "--candidate", f"unknown candidate ID {args.candidate!r}")
            print(decision_subject(requirements[candidate["requirement_id"]], candidate))
            return 0
        if args.command == "record-model":
            document = record_model(args, document, requirements)
        elif args.command == "export":
            require(args.model or (args.configuration is None and args.scenario is None),
                    "--model", "required when selecting a configuration or scenario")
            document = export(document, requirements, args)
        output = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False)
    except (AttributeError, KeyError, TypeError) as error:
        print(f"nfr: missing or malformed report field {error}", file=sys.stderr)
        return 3
    except (ValueError, OSError) as error:
        print(f"nfr: {error}", file=sys.stderr)
        return 3
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
