"""Project a local requirement record onto the current review inputs."""

from collections import Counter
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
from urllib.parse import quote


METHODS = {"model", "k6", "xiryu", "human"}


def load_contract():
    path = Path(__file__).resolve().parents[3] / "scripts/nfr.py"
    spec = spec_from_file_location("nfr", path)
    contract = module_from_spec(spec)
    spec.loader.exec_module(contract)
    return contract


def object_rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def artifact_link(record_dir, output, evidence, main):
    name = evidence.get("artifact")
    expected = evidence.get("artifact_sha256")
    if not isinstance(name, str) or not isinstance(expected, str):
        return None
    candidates = [record_dir / name]
    if evidence.get("method") == "model" and main and expected == main.sha256:
        candidates.insert(0, Path(main.path))
    for path in candidates:
        try:
            if not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
                continue
            relative = os.path.relpath(path.resolve(), Path(output).resolve().parent)
            return quote(Path(relative).as_posix(), safe="/")
        except (OSError, ValueError):
            continue
    return None


def check_model(contract, main, model_sha, evidence, expected_build):
    evaluation = evidence["model_evaluation"]
    if evaluation["model_sha256"] != model_sha:
        return "旧版", "モデルの SHA-256 が異なる"
    if not main or not main.data or main.model_sha() != model_sha:
        return "未確認", "同じ入力の check/explain が無い"
    execution = main.data.get("ledger", {}).get("execution", {})
    selection = execution.get("selection", {}).get("effective", {})
    for field in ("configuration", "scenario"):
        if evaluation[field] != selection.get(field, {}).get("value"):
            return "旧版", f"実効 {field} が異なる"
    if expected_build and evaluation["execution"]["build"] != expected_build:
        return "旧版", "実行ビルドが異なる"
    if evidence["artifact_sha256"] != main.sha256:
        return "未確認", "現在の check/explain と証拠レポートの SHA-256 が異なる"
    if main.exit != evaluation["exit"] or main.raw_verdict != evaluation["verdict"]:
        return "未確認", "現在の check/explain の verdict または exit が確認できない"
    if main.raw_verdict in {"invalid", "unsupported", "vacuous"}:
        return "未確認", "現在のレポートの最上位判定が " + main.raw_verdict
    try:
        observed = contract.select_report_row(main.data, evaluation["reference"])
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        return "未確認", f"現在のレポートで参照行を特定できない（{error}）"
    if observed != evaluation["reference_result"]:
        return "未確認", "現在のレポートと記録内の参照行が異なる"
    for field in ("bounds", "cut", "cut_context", "assumptions"):
        if main.data.get(field) != evaluation[field]:
            return "未確認", f"現在のレポートと記録内の {field} が異なる"
    return "モデル判定", None


def check_external(evidence, expected_inputs, artifact):
    expected = expected_inputs.get(evidence["id"])
    if not expected:
        return "未確認", "現行の試験条件・対象版の入力ハッシュを指定していない"
    if expected != evidence["input_sha256"]:
        return "旧版", "試験条件・対象版の入力ハッシュが異なる"
    if not artifact:
        return "未確認", "成果物を読めないか、成果物の SHA-256 が異なる"
    if evidence["result"]["reason"] == "k6_execution_failed":
        return "実行失敗", None
    labels = {"satisfied": "外部合格", "violated": "外部不合格",
              "invalid": "実行失敗", "unsupported": "実行失敗",
              "inconclusive": "判定保留", "vacuous": "判定保留"}
    return labels[evidence["result"]["verdict"]], None


def evidence_error(contract, base, evidence, duplicate):
    if duplicate:
        return "証拠IDが重複している"
    try:
        contract.validate(dict(base, evidence=[evidence]))
    except (KeyError, TypeError, ValueError) as error:
        return str(error)
    return None


def read_nfr(args, main, model_sha):
    contract = load_contract()
    source = Path(args.nfr)
    raw = contract.load_json(source)
    document = raw.get("document") if isinstance(raw, dict) and raw.get("schema") == "relca-nfr-export/v1" else raw
    if not isinstance(document, dict):
        raise ValueError("最上位は relca-nfr/v1 の object が必要")
    base = dict(document, candidates=[], evidence=[], decisions=[])
    contract.validate(base)
    alerts = []
    try:
        contract.validate(document)
    except (KeyError, TypeError, ValueError) as error:
        alerts.append(f"証拠または判断の記録が検査に通らない（{error}）")
    expected_inputs = dict(args.nfr_input)
    if len(expected_inputs) != len(args.nfr_input):
        raise ValueError("--nfr-input に同じ証拠 ID が複数ある")
    evidence_rows = object_rows(document.get("evidence"))
    candidates = object_rows(document.get("candidates"))
    decisions = object_rows(document.get("decisions"))
    id_counts = Counter(str(row.get("id")) for row in document["requirements"] + evidence_rows + candidates)
    view = []
    for requirement in document["requirements"]:
        rows = []
        requirement_id, revision = requirement["id"], requirement["revision"]
        matches = [entry for entry in evidence_rows if entry.get("requirement_id") == requirement_id]
        methods = list(dict.fromkeys(requirement["methods"] + [str(entry.get("method")) for entry in matches]))
        if not methods:
            rows.append({"method": None, "state": "未割当"})
        for method in methods:
            entries = [entry for entry in matches if entry.get("method") == method]
            if not entries:
                rows.append({"method": method, "state": "未実施" if method in METHODS else "未解釈"})
            for evidence in entries:
                result = evidence.get("result")
                verdict = result.get("verdict") if isinstance(result, dict) else None
                reason = result.get("reason") if isinstance(result, dict) else None
                link = artifact_link(source.parent, args.output, evidence, main)
                invalid = evidence_error(contract, base, evidence, id_counts[str(evidence.get("id"))] != 1)
                if method not in METHODS or not isinstance(verdict, str) or verdict not in contract.EXITS:
                    state, detail = "未解釈", "未知の方法または判定"
                elif evidence.get("revision") != revision:
                    state, detail = "旧版", "要求版が異なる"
                elif invalid:
                    state, detail = "未確認", invalid
                elif requirement.get("pending"):
                    state, detail = "判定保留", "要求の回答待ちがある"
                elif method == "model":
                    state, detail = check_model(contract, main, model_sha, evidence, args.nfr_build)
                elif method == "human":
                    state, detail = "人の確認記録", "参照先と記録者を照合する"
                else:
                    state, detail = check_external(evidence, expected_inputs, link)
                rows.append({"method": method, "state": state, "verdict": verdict,
                             "reason": reason, "detail": detail, "evidence": evidence, "href": link})
        judgments = []
        for candidate in candidates:
            if candidate.get("requirement_id") != requirement_id:
                continue
            history = [row for row in decisions if row.get("candidate_id") == candidate.get("id")]
            for index, decision in enumerate(history):
                current = (not alerts and index == len(history) - 1 and decision.get("target_revision") == revision
                           and decision.get("subject_sha256") == contract.decision_subject(requirement, candidate))
                judgments.append({"decision": decision, "current": current})
        view.append({"requirement": requirement, "rows": rows, "decisions": judgments})
    return view, alerts
