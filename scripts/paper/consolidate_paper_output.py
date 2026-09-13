"""Create validated, root-level bundles for the paper output collection."""

from __future__ import annotations

import csv
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "docs" / "paper" / "other" / "output"

CASES = (
    ("case_A", "2026-03-17"),
    ("case_B", "2026-03-22"),
    ("case_C", "2026-04-16"),
    ("case_D", "2026-05-06"),
)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv(path: Path) -> dict:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return {"columns": reader.fieldnames or [], "rows": list(reader)}


def write_json(path: Path, value) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_case_metadata() -> tuple[Path, list[Path]]:
    files = {
        "run_manifest": "run_manifest.json",
        "postprocessing_selection": "postprocessing_selection.json",
        "target_awei_metadata": "target_awei_metadata.json",
        "postprocessed_metadata": "postprocessed_metadata.json",
    }
    source_files: list[Path] = []
    cases = []
    for case_id, target_date in CASES:
        case = {"case_id": case_id, "target_date": target_date, "files": {}}
        for key, suffix in files.items():
            path = OUTPUT / f"{case_id}_{target_date}_{suffix}"
            source_files.append(path)
            case["files"][key] = read_json(path)
        cases.append(case)

    bundle = {
        "schema_version": "1.0",
        "purpose": "Combined per-case JSON metadata for paper reproducibility.",
        "cases": cases,
    }
    destination = OUTPUT / "case_metadata_2026.json"
    write_json(destination, bundle)
    return destination, source_files


def build_logs() -> tuple[Path, list[Path]]:
    source_files: list[Path] = []
    chunks = []
    for case_id, target_date in CASES:
        path = OUTPUT / f"{case_id}_{target_date}_run.log"
        source_files.append(path)
        chunks.append(
            f"===== {case_id} | target_date={target_date} =====\n"
            + path.read_text(encoding="utf-8")
            + "\n"
        )
    destination = OUTPUT / "all_cases_run.log"
    destination.write_text("\n".join(chunks), encoding="utf-8")
    return destination, source_files


def build_batch_reports() -> tuple[Path, list[Path]]:
    source_files = [
        OUTPUT / "batch_cases_2026.csv",
        OUTPUT / "batch_summary.json",
        OUTPUT / "batch_summary.csv",
        OUTPUT / "run_inventory_2026.csv",
    ]
    bundle = {
        "schema_version": "1.0",
        "manifest": read_csv(source_files[0]),
        "batch_summary_json": read_json(source_files[1]),
        "batch_summary_csv": read_csv(source_files[2]),
        "run_inventory_csv": read_csv(source_files[3]),
    }
    destination = OUTPUT / "batch_reports_2026.json"
    write_json(destination, bundle)
    return destination, source_files


def build_evidence() -> tuple[Path, list[Path]]:
    source_files = sorted(
        path
        for path in OUTPUT.glob("evidence_*")
        if path.suffix.lower() in {".csv", ".json"}
    )
    bundle = {
        "schema_version": "1.0",
        "purpose": "Combined source-code evidence and diagnostics.",
        "files": {},
    }
    for path in source_files:
        if path.suffix.lower() == ".csv":
            bundle["files"][path.name] = {"format": "csv", "data": read_csv(path)}
        else:
            bundle["files"][path.name] = {"format": "json", "data": read_json(path)}
    destination = OUTPUT / "evidence_bundle_2026.json"
    write_json(destination, bundle)
    return destination, source_files


def build_tables() -> tuple[Path, list[Path]]:
    source_files = sorted(OUTPUT.glob("paper_table*.md"))
    sections = ["# Paper tables 2026\n"]
    for path in source_files:
        sections.append(f"\n<!-- source: {path.name} -->\n")
        sections.append(path.read_text(encoding="utf-8").rstrip() + "\n")
    destination = OUTPUT / "paper_tables_2026.md"
    destination.write_text("\n".join(sections), encoding="utf-8")
    return destination, source_files


def validate_bundle_outputs(outputs: list[tuple[Path, list[Path]]]) -> None:
    metadata_path = OUTPUT / "case_metadata_2026.json"
    metadata = read_json(metadata_path)
    assert len(metadata["cases"]) == len(CASES)
    for case in metadata["cases"]:
        case_id = case["case_id"]
        target_date = case["target_date"]
        for key, suffix in {
            "run_manifest": "run_manifest.json",
            "postprocessing_selection": "postprocessing_selection.json",
            "target_awei_metadata": "target_awei_metadata.json",
            "postprocessed_metadata": "postprocessed_metadata.json",
        }.items():
            original = read_json(OUTPUT / f"{case_id}_{target_date}_{suffix}")
            assert case["files"][key] == original

    combined_log = (OUTPUT / "all_cases_run.log").read_text(encoding="utf-8")
    for case_id, target_date in CASES:
        original = (OUTPUT / f"{case_id}_{target_date}_run.log").read_text(encoding="utf-8")
        assert f"===== {case_id} | target_date={target_date} =====" in combined_log
        assert original in combined_log

    reports = read_json(OUTPUT / "batch_reports_2026.json")
    assert reports["manifest"] == read_csv(OUTPUT / "batch_cases_2026.csv")
    assert reports["batch_summary_json"] == read_json(OUTPUT / "batch_summary.json")
    assert reports["batch_summary_csv"] == read_csv(OUTPUT / "batch_summary.csv")
    assert reports["run_inventory_csv"] == read_csv(OUTPUT / "run_inventory_2026.csv")

    evidence = read_json(OUTPUT / "evidence_bundle_2026.json")
    for path_name, item in evidence["files"].items():
        source = OUTPUT / path_name
        if item["format"] == "csv":
            assert item["data"] == read_csv(source)
        else:
            assert item["data"] == read_json(source)

    tables = (OUTPUT / "paper_tables_2026.md").read_text(encoding="utf-8")
    for path in OUTPUT.glob("paper_table*.md"):
        assert path.read_text(encoding="utf-8").rstrip() in tables

    for destination, sources in outputs:
        assert destination.exists() and destination.stat().st_size > 0
        assert sources


def main() -> int:
    outputs = [
        build_case_metadata(),
        build_logs(),
        build_batch_reports(),
        build_evidence(),
        build_tables(),
    ]
    validate_bundle_outputs(outputs)
    print("BUNDLE_VALIDATION=PASS")
    for destination, sources in outputs:
        print(f"{destination.name}: merged={len(sources)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
