"""Identity validation and path rules for per-user galleries (core/_access.py)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from databricks_vision.backend.core._access import filter_browse_entries, normalize_identity, path_owner
from databricks_vision.backend.core._database import _split_sql_statements
from image_gen import _SCHEMA_SQL


@pytest.mark.parametrize("raw, expected", [
    ("Jane.Doe@Acme.com", "jane.doe@acme.com"),
    ("  bob+art@example.co.uk ", "bob+art@example.co.uk"),
    ("0A1B2C3D-1111-2222-3333-444455556666", "0a1b2c3d-1111-2222-3333-444455556666"),
    ("../etc/passwd", None),
    ("a/b@example.com", None),
    ("x@y..com", None),
    ("no-at-sign", None),
    ("", None),
    (None, None),
])
def test_normalize_identity(raw, expected):
    assert normalize_identity(raw) == expected


def _request(vision_volume="/Volumes/c/s/vision_images"):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(vision_volume=vision_volume))))


def test_path_owner():
    req = _request()
    assert path_owner(req, "/Volumes/c/s/vision_images/users/a@x.com/b1/img.png") == "a@x.com"
    assert path_owner(req, "/Volumes/c/s/vision_images/users/a@x.com") == "a@x.com"
    assert path_owner(req, "/Volumes/c/s/vision_images/users") is None
    assert path_owner(req, "/Volumes/c/s/vision_images/default/b1/img.png") is None  # legacy layout
    assert path_owner(req, "/Volumes/c/s/generated_images/b1/img.png") is None


def test_browsing_users_shows_only_my_directory():
    req = _request()
    me = SimpleNamespace(email="a@x.com")
    entries = [SimpleNamespace(name="a@x.com"), SimpleNamespace(name="b@x.com")]
    assert [e.name for e in filter_browse_entries(req, me, "/Volumes/c/s/vision_images/users/", entries)] == ["a@x.com"]
    assert filter_browse_entries(req, me, "/Volumes/c/s/vision_images", entries) == entries


def test_legacy_migration_is_one_statement():
    """The per-statement bootstrap must keep the one-shot CTE together (it has no inner `;`)."""
    stmts = [s for s in _split_sql_statements(_SCHEMA_SQL) if "legacy_shared_v1" in s]
    assert len(stmts) == 1
    assert stmts[0].startswith("WITH m AS") and stmts[0].rstrip().endswith("'vector')")
