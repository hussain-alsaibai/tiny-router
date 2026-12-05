"""Regression tests for 0.9.6: a static root must not leak a sibling directory.

The fix pins the containment to the separator:
    resolved == directory or resolved.startswith(directory + os.sep)
"""

import os
import pytest
import tiny_router as tr

def _request(path: str) -> tr.Request:
    return tr.Request("GET", path, {}, {}, b"")

@pytest.fixture
def static_root(tmp_path):
    root = tmp_path / "public"
    root.mkdir()
    (root / "index.txt").write_text("PUBLIC")
    sibling = tmp_path / "public-private"
    sibling.mkdir()
    (sibling / "keys.txt").write_text("SIBLING-SECRET")
    return root

def test_sibling_directory_with_shared_name_prefix_is_not_served(static_root):
    app = tr.Router()
    app.static("/static", str(static_root))
    resp = app._handle(_request("/static/../public-private/keys.txt"))
    assert resp.status == 403
    assert b"SIBLING-SECRET" not in resp.body

def test_files_inside_the_root_are_still_served(static_root):
    app = tr.Router()
    app.static("/static", str(static_root))
    resp = app._handle(_request("/static/index.txt"))
    assert resp.status == 200
    assert b"PUBLIC" in resp.body
