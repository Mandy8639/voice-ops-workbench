"""Tests for the frozen reliability dataset: group counts match the
build plan section 5 exactly, the sha256 lock matches the dataset
bytes, the expected-results files are internally consistent, and a
one-byte tamper aborts the runner's dataset load."""

import hashlib
import importlib.util
import json
import pathlib
import shutil

import pytest

EVAL = pathlib.Path(__file__).parent.parent / "eval"


def load_runner():
    spec = importlib.util.spec_from_file_location(
        "run_reliability_eval", EVAL / "run_reliability_eval.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_group_counts_match_plan_section_5():
    dataset = json.loads((EVAL / "reliability_dataset.json").read_text())
    assert dataset["group_counts"] == {"A": 17, "B": 12, "C": 12,
                                       "D": 8, "E": 2, "F": 4}
    assert dataset["case_count"] == len(dataset["cases"]) == 55
    ids = [c["id"] for c in dataset["cases"]]
    assert len(ids) == len(set(ids))


def test_sha256_lock_matches_dataset_bytes():
    raw = (EVAL / "reliability_dataset.json").read_bytes()
    locked = (EVAL / "reliability_dataset.sha256").read_text().strip()
    assert hashlib.sha256(raw).hexdigest() == locked


def test_dataset_carries_scenario_and_ddl():
    dataset = json.loads((EVAL / "reliability_dataset.json").read_text())
    assert dataset["scenario"]["customer"].startswith("Meridian Mutual")
    assert len(dataset["scenario"]["defects"]) == 5
    assert "CREATE TABLE traces" in dataset["trace_store_ddl"]
    assert "attempt_no <= 2" in dataset["trace_store_ddl"]


def test_expected_d_internal_consistency():
    exp = json.loads((EVAL / "reliability_expected_d.json").read_text())
    total_rows = sum(r[1] for r in exp["D1"])
    total_passed = sum(r[2] for r in exp["D1"])
    total_fails_by_mode = sum(r[1] for r in exp["D6"])
    assert total_rows == 272
    assert total_rows - total_passed == total_fails_by_mode == 28
    assert exp["D3"] == [[12]]
    # D8 covers the full A-C workflow store: 92 traces (68 A + 12 B
    # + 12 C), while D1 remains a group-A measurement (272 rows).
    assert sum(r[2] for r in exp["D8"]) == 92
    assert exp["D4"] == [["repaired", 18], ["still_failing", 6]]
    assert ["pre", "pii_ssn", 2] in exp["D2"]


def test_dataset_v2_supersession_is_documented():
    dataset = json.loads((EVAL / "reliability_dataset.json").read_text())
    assert dataset["version"] == 2
    v1_raw = (EVAL / "reliability_dataset_v1.json").read_bytes()
    v1_lock = (EVAL / "reliability_dataset_v1.sha256").read_text().strip()
    assert hashlib.sha256(v1_raw).hexdigest() == v1_lock
    assert dataset["supersedes"]["sha256"] == v1_lock
    assert "scoring_decisions" in dataset
    for case in dataset["cases"]:
        if case["group"] in ("B", "C"):
            assert case["agent_config"] == "cg_v2"


def test_tamper_aborts_dataset_load(tmp_path, monkeypatch):
    tampered = tmp_path / "eval"
    tampered.mkdir()
    for name in ("reliability_dataset.json", "reliability_dataset.sha256",
                 "reliability_expected_d.json",
                 "reliability_expected_f.json"):
        shutil.copy(EVAL / name, tampered / name)
    raw = bytearray((tampered / "reliability_dataset.json").read_bytes())
    raw[100] ^= 0x01  # flip one byte
    (tampered / "reliability_dataset.json").write_bytes(bytes(raw))
    runner = load_runner()
    monkeypatch.setattr(runner, "HERE", tampered)
    with pytest.raises(SystemExit) as exc:
        runner.load_dataset()
    assert exc.value.code == 2
