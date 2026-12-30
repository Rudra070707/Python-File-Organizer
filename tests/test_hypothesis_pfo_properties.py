"""Isolated, read-only/tmp-dir Hypothesis property tests for Python File Organizer.

Placed in a separate file so no existing test modules are modified.
Uses disposable temporary directories (``tmp_path``) and synthetic inputs only.
"""

from __future__ import annotations

import string
import tempfile
from pathlib import Path

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from src.core.models import DuplicateStrategy  # noqa: E402
from src.core.planner import build_unique_destination, create_organization_plan  # noqa: E402
from src.core.rules import (  # noqa: E402
    _WINDOWS_INVALID_NAME_CHARS,
    _WINDOWS_RESERVED_NAMES,
    get_category,
    get_extension_with_compound,
    is_single_name_component,
    normalize_extension,
    validate_custom_category_name,
)
from src.services.export_service import sanitize_csv_cell  # noqa: E402

_UNICODE_SAFE_CHARS = st.characters(
    blacklist_categories=("Cs", "Cc"),
    blacklist_characters='<>:"/\\|?*\x00',
)

_SAFE_NAMES = st.text(alphabet=_UNICODE_SAFE_CHARS, min_size=1, max_size=40).filter(
    lambda s: (
        s.strip() != ""
        and s not in (".", "..")
        and not s.endswith((".", " "))
        and not s.startswith(" ")
        and s.split(".", 1)[0].upper() not in _WINDOWS_RESERVED_NAMES
    )
)


@settings(max_examples=80, deadline=None)
@given(raw=st.text(min_size=0, max_size=60))
def test_hypothesis_is_single_name_component_rejects_separators_and_nul(raw: str) -> None:
    if "\x00" in raw or "/" in raw or "\\" in raw or raw in (".", "..") or not raw.strip():
        assert is_single_name_component(raw) is False


@settings(max_examples=80, deadline=None)
@given(name=st.text(min_size=0, max_size=130))
def test_hypothesis_validate_custom_category_name_guards_windows_rules(name: str) -> None:
    err = validate_custom_category_name(name)
    if err is None:
        assert is_single_name_component(name) is True
        assert name == name.strip()
        assert len(name) <= 100
        assert not name.endswith((".", " "))
        assert not any(ch in _WINDOWS_INVALID_NAME_CHARS or ord(ch) < 0x20 for ch in name)
        assert name.split(".", 1)[0].upper() not in _WINDOWS_RESERVED_NAMES


@settings(max_examples=60, deadline=None)
@given(
    reserved=st.sampled_from(sorted(_WINDOWS_RESERVED_NAMES)),
    suffix=st.sampled_from(["", ".txt", ".tar.gz"]),
)
def test_hypothesis_reserved_windows_names_rejected_as_categories(
    reserved: str, suffix: str
) -> None:
    assert validate_custom_category_name(f"{reserved}{suffix}") is not None


@settings(max_examples=80, deadline=None)
@given(raw=st.text(min_size=0, max_size=50))
def test_hypothesis_normalize_extension_invariants(raw: str) -> None:
    try:
        result = normalize_extension(raw)
    except ValueError:
        return
    assert result.startswith(".")
    assert result != "."
    assert len(result) <= 32
    assert ".." not in result
    assert not result.endswith(".")
    assert "\x00" not in result and "/" not in result and "\\" not in result


@settings(max_examples=60, deadline=None)
@given(stem=_SAFE_NAMES, ext=st.sampled_from([".txt", ".tar.gz", ".pdf", ".jpg", ".unknownext"]))
def test_hypothesis_extension_and_category_consistency(stem: str, ext: str) -> None:
    filename = f"{stem}{ext}"
    detected = get_extension_with_compound(filename)
    assert detected == ext.casefold()
    category = get_category(filename)
    assert isinstance(category, str) and len(category) > 0


@settings(max_examples=80, deadline=None)
@given(
    leading=st.text(alphabet=" \t\r\n", max_size=4),
    trigger=st.sampled_from(["=", "+", "-", "@"]),
    payload=st.text(min_size=0, max_size=40),
)
def test_hypothesis_sanitize_csv_cell_prefixes_formula_triggers(
    leading: str, trigger: str, payload: str
) -> None:
    raw = f"{leading}{trigger}{payload}"
    sanitized = sanitize_csv_cell(raw)
    assert sanitized.startswith("'")
    assert sanitized == f"'{raw}"


@settings(max_examples=60, deadline=None)
@given(
    safe_prefix=st.text(alphabet=string.ascii_letters + string.digits, min_size=1, max_size=10),
    rest=st.text(min_size=0, max_size=30),
)
def test_hypothesis_sanitize_csv_cell_preserves_safe_prefixes(safe_prefix: str, rest: str) -> None:
    raw = f"{safe_prefix}{rest}"
    assert sanitize_csv_cell(raw) == raw


@settings(max_examples=40, deadline=None)
@given(
    base=st.text(alphabet=string.ascii_lowercase + string.digits, min_size=1, max_size=12),
    ext=st.sampled_from([".txt", ".pdf", ".tar.gz"]),
    collisions=st.integers(min_value=0, max_value=8),
)
def test_hypothesis_build_unique_destination_never_collides(
    base: str, ext: str, collisions: int
) -> None:
    filename = f"{base}{ext}"
    reserved: set[str] = set()
    dest_dir = Path("C:/synthetic_disposable_dir")
    for _ in range(collisions + 1):
        candidate = build_unique_destination(dest_dir, filename, reserved)
        key = str(candidate).casefold()
        assert key not in reserved
        reserved.add(key)


@settings(
    max_examples=20,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    filenames=st.lists(
        st.text(alphabet=string.ascii_lowercase + string.digits + "_-", min_size=1, max_size=10),
        min_size=1,
        max_size=6,
        unique=True,
    ),
    strategy=st.sampled_from([DuplicateStrategy.RENAME, DuplicateStrategy.SKIP]),
)
def test_hypothesis_plan_on_synthetic_temp_folder_is_read_only(
    filenames: list[str], strategy: DuplicateStrategy
) -> None:
    with tempfile.TemporaryDirectory(prefix="pfo_hyp_") as tmp:
        root = Path(tmp)
        created = []
        for idx, stem in enumerate(filenames):
            file_path = root / f"{stem}.txt"
            file_path.write_bytes(b"" if idx == 0 else f"payload-{idx}".encode())
            created.append(file_path.name)

        before = sorted(p.name for p in root.iterdir())
        plan = create_organization_plan(root, duplicate_strategy=strategy)
        after = sorted(p.name for p in root.iterdir())

        assert before == after
        assert len(plan.entries) == len(created)
        planned_dests = [
            str(e.destination).casefold() for e in plan.entries if e.destination is not None
        ]
        assert len(planned_dests) == len(set(planned_dests))
