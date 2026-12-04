#!/usr/bin/env python3
"""Build, inspect and compare PCB-IR artifacts without modifying EDA projects."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from pcb_ir import canonical_json_bytes, decode_ir_artifact, to_jsonable, validate_ir
from pcb_ir_adapters import (
    AdapterError,
    Epro2Adapter,
    JlcProNetlistAdapter,
    compare_board_to_jlc_netlist,
    compare_schematic_to_pcb,
    summarize_ir,
)
from pcb_rules import RuleError, RulePack, evaluate_rule_pack, summarize_results


ROOT = Path(__file__).resolve().parents[1]


def _resolve_archive(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = ROOT / path
    path = path.absolute()
    if any(part.is_symlink() or bool(getattr(part, "is_junction", lambda: False)())
           for part in [path, *path.parents] if part.exists()):
        raise ValueError("Linked input paths are not accepted.")
    path = path.resolve(strict=True)
    if not path.is_relative_to(ROOT) or path.suffix.lower() != ".epro2" or not path.is_file():
        raise ValueError("Input must be an existing .epro2 file inside this repository.")
    return path


def _resolve_native_netlist(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = ROOT / path
    path = path.absolute()
    if any(part.is_symlink() or bool(getattr(part, "is_junction", lambda: False)())
           for part in [path, *path.parents] if part.exists()):
        raise ValueError("Linked netlist paths are not accepted.")
    path = path.resolve(strict=True)
    expected_dir = (ROOT / "local" / "eda-snapshots").resolve()
    if not path.is_relative_to(expected_dir) or path.suffix != ".netlist" or not path.is_file():
        raise ValueError("Native netlist must be a .netlist artifact inside local/eda-snapshots/.")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if path.stem != digest:
        raise ValueError("Native netlist filename must match its content SHA-256.")
    return path


def _write_ir(project: Any, relative_path: str) -> dict[str, Any]:
    path = Path(relative_path)
    if path.is_absolute() or path.parts[:2] != ("local", "pcb-ir") or path.suffix.lower() != ".json":
        raise ValueError("IR output must be a repository-relative JSON path under local/pcb-ir/.")
    candidate = (ROOT / path).absolute()
    for parent in [candidate, *candidate.parents]:
        if parent.is_symlink() or bool(getattr(parent, "is_junction", lambda: False)()):
            raise ValueError("Linked IR output paths are not accepted.")
    target = candidate.resolve()
    local_root = (ROOT / "local" / "pcb-ir").resolve()
    if not target.is_relative_to(local_root):
        raise ValueError("IR output escapes local/pcb-ir/.")
    target.parent.mkdir(parents=True, exist_ok=True)
    ir_payload = canonical_json_bytes(project)
    ir_digest = hashlib.sha256(ir_payload).hexdigest()
    envelope = {"artifact_format": "pcb-ir", "artifact_version": 1, "ir_sha256": ir_digest,
                "ir": to_jsonable(project)}
    payload = canonical_json_bytes(envelope)
    digest = hashlib.sha256(payload).hexdigest()
    if target.exists():
        existing = hashlib.sha256(target.read_bytes()).hexdigest()
        if existing != digest:
            raise FileExistsError("IR output already exists with different contents.")
        return {"path": target.relative_to(ROOT).as_posix(), "bytes": len(payload), "sha256": digest,
                "ir_sha256": ir_digest, "reused": True}
    handle, temp_name = tempfile.mkstemp(prefix=".pcb-ir-", suffix=".tmp", dir=target.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp_path, target)
        except FileExistsError:
            existing = hashlib.sha256(target.read_bytes()).hexdigest()
            if existing != digest:
                raise FileExistsError("IR output was concurrently created with different contents.")
        temp_path.unlink(missing_ok=True)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    return {"path": target.relative_to(ROOT).as_posix(), "bytes": len(payload), "sha256": digest,
            "ir_sha256": ir_digest, "reused": False}


def _read_ir(path_value: str) -> tuple[Path, Any]:
    candidate = Path(path_value)
    if not candidate.is_absolute():
        candidate = ROOT / candidate
    candidate = candidate.absolute()
    for parent in [candidate, *candidate.parents]:
        if parent.is_symlink() or bool(getattr(parent, "is_junction", lambda: False)()):
            raise ValueError("Linked IR paths are not accepted.")
    path = candidate.resolve(strict=True)
    local_root = (ROOT / "local" / "pcb-ir").resolve()
    if not path.is_relative_to(local_root) or path.suffix.lower() != ".json" or not path.is_file():
        raise ValueError("IR artifact must be a JSON file under local/pcb-ir/.")
    raw = path.read_bytes()
    return path, decode_ir_artifact(raw)


def build_report(archive: Path, board_uuid: str | None, native_netlist: Path | None) -> dict[str, Any]:
    project = Epro2Adapter().read(archive)
    report: dict[str, Any] = {
        "summary": summarize_ir(project, board_uuid),
        "integrity_errors": [item for item in validate_ir(project) if item.level.value == "error"],
    }
    selected = [board for board in project.boards if board_uuid is None or board.uuid == board_uuid]
    report["schematic_to_pcb"] = [compare_schematic_to_pcb(project, board.uuid) for board in selected
                                  if board.schematic_uuid is not None]
    if native_netlist is not None:
        native = JlcProNetlistAdapter().read(native_netlist)
        report["native_netlist_comparisons"] = [
            compare_board_to_jlc_netlist(board, project.source_sha256, native)
            for board in selected
        ]
    return to_jsonable(report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    inspect_parser = subparsers.add_parser("inspect", help="Build and summarize a read-only PCB-IR")
    inspect_parser.add_argument("archive")
    inspect_parser.add_argument("--board-uuid")
    inspect_parser.add_argument("--write-ir", metavar="LOCAL_JSON_PATH")
    compare_parser = subparsers.add_parser("compare-native", help="Compare an archive Board to a saved JLCEDA netlist")
    compare_parser.add_argument("archive")
    compare_parser.add_argument("board_uuid")
    compare_parser.add_argument("native_netlist")
    rules_parser = subparsers.add_parser("validate-rules", help="Evaluate a sourced rule pack against supplied facts")
    rules_parser.add_argument("rule_pack", type=Path)
    rules_parser.add_argument("facts", type=Path)
    ir_parser = subparsers.add_parser("validate-ir", help="Verify and reload an integrity-checked local PCB-IR artifact")
    ir_parser.add_argument("artifact")
    args = parser.parse_args(argv)
    try:
        if args.command in {"inspect", "compare-native"}:
            archive = _resolve_archive(args.archive)
            native = _resolve_native_netlist(args.native_netlist) if args.command == "compare-native" else None
            report = build_report(archive, args.board_uuid if args.command == "inspect" else args.board_uuid, native)
            if args.command == "inspect" and args.write_ir:
                project = Epro2Adapter().read(archive)
                report["ir_artifact"] = _write_ir(project, args.write_ir)
        elif args.command == "validate-rules":
            pack_data = json.loads(args.rule_pack.read_text(encoding="utf-8"))
            facts = json.loads(args.facts.read_text(encoding="utf-8"))
            if not isinstance(pack_data, dict) or not isinstance(facts, dict):
                raise RuleError("Rule pack and facts must be JSON objects.")
            pack = RulePack.from_dict(pack_data)
            report = to_jsonable(summarize_results(evaluate_rule_pack(pack, facts)))
        else:
            path, project = _read_ir(args.artifact)
            findings = validate_ir(project)
            payload = path.read_bytes()
            report = {
                "status": "pass" if not any(item.level.value == "error" for item in findings) else "fail",
                "path": path.relative_to(ROOT).as_posix(),
                "artifact_sha256": hashlib.sha256(payload).hexdigest(),
                "source_sha256": project.source_sha256,
                "schema_version": project.schema_version,
                "preserved_records": project.audit.preserved_record_count,
                "record_reference_only_count": project.audit.record_reference_only_count,
                "native_payload_sha256": project.native_payload_sha256,
                "verification_result_count": len(project.verification_results),
                "boards": len(project.boards),
                "schematics": len(project.schematics),
                "diagnostics": [{"level": item.level.value, "code": item.code,
                                 "entity_type": item.entity_type, "entity_id": item.entity_id}
                                for item in findings],
            }
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (AdapterError, RuleError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
