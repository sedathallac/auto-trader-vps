"""Ratchet mantık testleri (2026-12-11 talimatı §2).

Saf birim testler: flake8 koşusu GEREKTİRMEZ (CI test job'ında flake8
kurulu değil; ratchet ayrı lint job'ında koşar). scripts/lint_ratchet.py
modülü dosya yolundan yüklenir.
"""
import importlib.util
import json
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    "lint_ratchet", os.path.join(REPO, "scripts", "lint_ratchet.py"))
lr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lr)


def _baseline(counts):
    return {"schema": 1, "tool_versions": {"flake8": "0"}, "counts": counts}


def test_equal_counts_pass():
    cur = {"a.py::E501": 3, "b.py::F401": 1}
    errors, shrinks = lr.compare(cur, _baseline(dict(cur)))
    assert errors == [] and shrinks == []


def test_new_violation_key_fails():
    base = _baseline({"a.py::E501": 3})
    errors, shrinks = lr.compare({"a.py::E501": 3, "c.py::F841": 1}, base)
    assert errors == [("c.py::F841", 0, 1)]
    assert shrinks == []


def test_count_increase_fails():
    base = _baseline({"a.py::E501": 3})
    errors, _ = lr.compare({"a.py::E501": 4}, base)
    assert errors == [("a.py::E501", 3, 4)]


def test_debt_paydown_requires_shrink():
    base = _baseline({"a.py::E501": 3, "b.py::F401": 1})
    errors, shrinks = lr.compare({"a.py::E501": 2, "b.py::F401": 1}, base)
    assert errors == []
    assert shrinks == [("a.py::E501", 3, 2)]


def test_file_move_shows_as_new_plus_shrink():
    # Taşıma: eski yol silinir, yeni yol eklenir → çift FAIL; --update
    # bilinçli onay adımıdır (diff'te görünür).
    base = _baseline({"old/path.py::E501": 2})
    errors, shrinks = lr.compare({"new/path.py::E501": 2}, base)
    assert errors == [("new/path.py::E501", 0, 2)]
    assert shrinks == [("old/path.py::E501", 2, 0)]


def test_deleted_file_violation_shrinks():
    base = _baseline({"gone.py::F401": 5})
    errors, shrinks = lr.compare({}, base)
    assert errors == [] and shrinks == [("gone.py::F401", 5, 0)]


def test_total_count_is_not_the_key():
    # Toplam sabit kalsa bile anahtar kayması regresyondur.
    base = _baseline({"a.py::E501": 2, "b.py::F401": 2})
    errors, _ = lr.compare({"a.py::E501": 1, "b.py::F401": 2, "c.py::W605": 1}, base)
    assert ("c.py::W605", 0, 1) in errors
    # aynı toplam: bir borç kapandıysa shrink de istenir
    errors2, shrinks2 = lr.compare({"a.py::E501": 1, "b.py::F401": 2,
                                    "c.py::W605": 1}, base)
    assert errors2 == [("c.py::W605", 0, 1)]
    assert shrinks2 == [("a.py::E501", 2, 1)]


def test_build_baseline_schema_and_pin():
    counts = {"z.py::E1": 2, "a.py::E2": 1}
    versions = {"flake8": "7.5.0", "pycodestyle": "2.15.0",
                "pyflakes": "4.1.0", "mccabe": "0.7.0"}
    b = lr.build_baseline(counts, versions)
    assert b["schema"] == 1
    assert b["tool_versions"] == versions
    assert b["counts"] == {"a.py::E2": 1, "z.py::E1": 2}  # sıralı
    json.dumps(b)  # serileştirilebilir


def test_committed_baseline_matches_current_and_ci():
    """Depodaki baseline: şema + CI ile aynı yapılandırma + G1 hedefleri."""
    path = os.path.join(REPO, "scripts", "lint_baseline.json")
    with open(path) as f:
        b = json.load(f)
    assert b["schema"] == 1
    assert b["config"]["max_line_length"] == lr.MAX_LINE_LENGTH
    assert b["config"]["targets"] == lr.TARGETS
    assert b["tool_versions"]["flake8"] == "7.5.0"
    # sayılar pozitif tam ve anahtar biçimi path::CODE
    for key, n in b["counts"].items():
        assert isinstance(n, int) and n > 0
        p, _, code = key.partition("::")
        assert p.endswith(".py") and len(code) == 4 and code[0] in "EFCW"
