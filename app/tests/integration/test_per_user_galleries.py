"""Per-user galleries + Shared gallery (issue #15) against a real Postgres."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from databricks_vision.backend.routers.generate import _save_and_analyze
from databricks_vision.backend.routers.style_guidelines import scoring_criteria
from tests.integration.conftest import SCHEMA_STATEMENTS, execute, fetch
from tests.integration.test_routes_db import _TOOL_META, TESTER, _FakeAnalyzer, _png, _seed_batch
from tests.integration.test_routes_db import vision_ws  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

ALICE, BOB, ADMIN = "alice@example.com", "bob@example.com", "admin@example.com"
_ROOT = "/Volumes/test_catalog/test_schema/vision_images"
_MIGRATION = next(s for s in SCHEMA_STATEMENTS if "legacy_shared_v1" in s and s.startswith("WITH"))


def as_(email: str) -> dict:
    return {"X-Forwarded-Email": email}


@pytest.fixture(autouse=True)
def _admins(app):
    app.state.config.admin_emails = [ADMIN]


def _gallery(client, user: str, **params) -> list[str]:
    r = client.get("/api/gallery", params=params, headers=as_(user))
    assert r.status_code == 200, r.text
    return sorted(f"{i['batch_id']}/{i['id']}" for i in r.json())


def _publish(client, user: str, ref: str, folder: str = "team"):
    return client.post(f"/api/gallery/{ref}/publish", json={"folder": folder}, headers=as_(user))


# --- identity -----------------------------------------------------------------------------


def test_me_reports_the_proxy_user_and_admin_flag(db_client):
    assert db_client.get("/api/me", headers=as_("Alice@Example.com")).json() == {"email": ALICE, "is_admin": False}
    assert db_client.get("/api/me", headers=as_(ADMIN)).json() == {"email": ADMIN, "is_admin": True}
    # No proxy header (local dev): the SDK client's own identity.
    assert db_client.get("/api/me").json() == {"email": TESTER, "is_admin": False}
    assert db_client.get("/api/me", headers=as_("../../etc")).status_code == 401


# --- legacy migration ---------------------------------------------------------------------


def test_legacy_images_are_published_once(db):
    _seed_batch(db, "lega0001", folder="campaign", images=1, owner=None)
    _seed_batch(db, "lega0002", mode="multi_image", images=1, owner=None)
    _seed_batch(db, "mine0001", images=1, owner=ALICE)
    execute(db, "DELETE FROM app_migrations")
    execute(db, _MIGRATION)

    shared = {r["batch_id"]: r["shared_folder"] for r in fetch(db, "SELECT batch_id, shared_folder FROM generated_images")}
    # Single-image legacy rows land in the Shared folder of the same name; batch images and
    # owned images are untouched.
    assert shared == {"lega0001": "campaign", "lega0002": None, "mine0001": None}

    execute(db, "UPDATE generated_images SET shared_folder = NULL WHERE batch_id = 'lega0001'")
    execute(db, _MIGRATION)  # every restart re-runs the schema; the migration must not
    assert fetch(db, "SELECT shared_folder FROM generated_images WHERE batch_id = 'lega0001'")[0]["shared_folder"] is None


# --- visibility ---------------------------------------------------------------------------


def test_images_are_private_until_published(db_client, db, fake_ws):
    _seed_batch(db, "alic0001", images=1, owner=ALICE)
    ref = "alic0001/1"
    fake_ws.files.store[f"/Volumes/c/s/generated_images/alic0001/img_1.png"] = b"png"

    assert _gallery(db_client, ALICE) == [ref]
    assert _gallery(db_client, BOB) == [] and _gallery(db_client, BOB, scope="shared") == []
    assert db_client.get(f"/api/gallery/{ref}/file", headers=as_(BOB)).status_code == 404
    assert db_client.get(f"/api/gallery/{ref}/thumbnail", headers=as_(BOB)).status_code == 404
    fts = {"q": "prompt", "mode": "fts"}
    assert db_client.get("/api/search", params=fts, headers=as_(BOB)).json()["results"] == []
    assert len(db_client.get("/api/search", params=fts, headers=as_(ALICE)).json()["results"]) == 1

    # Only the owner can publish; a new Shared folder is created on the way.
    assert _publish(db_client, BOB, ref).status_code == 404
    r = _publish(db_client, ALICE, ref, "Team Assets")
    assert r.status_code == 200 and r.json()["shared_folder"] == "team_assets"
    assert r.json()["published_by"] == ALICE

    assert _gallery(db_client, BOB, scope="shared") == [ref]
    assert _gallery(db_client, BOB, scope="shared", folder="team_assets") == [ref]
    assert _gallery(db_client, BOB) == []  # still Alice's, not Bob's
    assert db_client.get(f"/api/gallery/{ref}/file", headers=as_(BOB)).status_code == 200
    assert len(db_client.get("/api/search", params=fts, headers=as_(BOB)).json()["results"]) == 1
    shared = {f["name"]: f["image_count"] for f in db_client.get("/api/folders", headers=as_(BOB)).json() if f["shared"]}
    assert shared["team_assets"] == 1

    # Bob can see it but not change it; an admin can take it out of Shared.
    assert db_client.delete(f"/api/gallery/{ref}/publish", headers=as_(BOB)).status_code == 403
    assert db_client.delete(f"/api/gallery/{ref}", headers=as_(BOB)).status_code == 403
    r = db_client.delete(f"/api/gallery/{ref}/publish", headers=as_(ADMIN))
    assert r.status_code == 200 and r.json()["shared_folder"] is None
    assert _gallery(db_client, BOB, scope="shared") == []
    assert _gallery(db_client, ALICE) == [ref]


def test_legacy_images_need_an_owner_before_unpublishing(db_client, db):
    _seed_batch(db, "lega0003", images=1, owner=None)
    execute(db, "UPDATE generated_images SET shared_folder = 'default' WHERE batch_id = 'lega0003'")
    ref = "lega0003/1"

    assert db_client.delete(f"/api/gallery/{ref}/publish", headers=as_(ADMIN)).status_code == 409
    assert db_client.patch("/api/gallery/lega0003/owner", json={"email": BOB}, headers=as_(ALICE)).status_code == 403
    assert db_client.patch("/api/gallery/lega0003/owner", json={"email": "nope"}, headers=as_(ADMIN)).status_code == 400

    r = db_client.patch("/api/gallery/lega0003/owner", json={"email": "Bob@Example.com"}, headers=as_(ADMIN))
    assert r.status_code == 200 and r.json()["owner_email"] == BOB
    assert _gallery(db_client, BOB) == [ref]  # now in Bob's gallery, and still in Shared
    assert _gallery(db_client, ALICE, scope="shared") == [ref]
    assert db_client.patch("/api/gallery/lega0003/owner", json={"email": ALICE}, headers=as_(ADMIN)).status_code == 409
    assert db_client.delete(f"/api/gallery/{ref}/publish", headers=as_(BOB)).status_code == 200


# --- folders ------------------------------------------------------------------------------


def test_folders_are_per_user(db_client):
    a = db_client.post("/api/folders", json={"name": "Campaign"}, headers=as_(ALICE)).json()
    b = db_client.post("/api/folders", json={"name": "Campaign"}, headers=as_(BOB)).json()
    assert a["id"] != b["id"] and not a["shared"]

    def personal(user):
        return [f["name"] for f in db_client.get("/api/folders", headers=as_(user)).json() if not f["shared"]]

    assert personal(ALICE) == ["default", "campaign"]
    assert personal(BOB) == ["default", "campaign"]
    db_client.delete("/api/folders/campaign", headers=as_(ALICE))
    assert personal(ALICE) == ["default"] and personal(BOB) == ["default", "campaign"]


def test_personal_folder_with_published_images_cannot_be_deleted(db_client, db):
    _seed_batch(db, "alic0002", folder="campaign", images=1, owner=ALICE)
    _publish(db_client, ALICE, "alic0002/1")
    assert db_client.delete("/api/folders/campaign", headers=as_(ALICE)).status_code == 409


def test_deleting_a_shared_folder(db_client, db, fake_ws):
    _seed_batch(db, "alic0003", images=1, owner=ALICE)
    _seed_batch(db, "lega0004", images=1, owner=None)
    _publish(db_client, ALICE, "alic0003/1", "event")
    execute(db, "UPDATE generated_images SET shared_folder = 'event' WHERE batch_id = 'lega0004'")

    # Its creator may only delete it while empty; admins always.
    assert db_client.delete("/api/folders/event", params={"shared": True}, headers=as_(ALICE)).status_code == 403
    r = db_client.delete("/api/folders/event", params={"shared": True}, headers=as_(ADMIN))
    assert r.status_code == 200 and r.json()["unpublished"] == 1 and r.json()["rows_deleted"] == 1

    assert _gallery(db_client, ALICE) == ["alic0003/1"]  # unpublished, still Alice's
    assert fetch(db, "SELECT COUNT(*) AS n FROM batch_runs WHERE batch_id = 'lega0004'")[0]["n"] == 0
    assert "/Volumes/c/s/generated_images/lega0004/img_1.png" in fake_ws.files.deleted
    assert all(not (f["shared"] and f["name"] == "event") for f in db_client.get("/api/folders").json())


# --- storage paths ------------------------------------------------------------------------


def test_new_images_are_written_under_the_owners_directory(app, db_client, db, vision_ws):
    asyncio.run(_save_and_analyze(
        SimpleNamespace(app=app), app.state.workspace_client, _FakeAnalyzer(), _png(), ".png",
        "a red fox", "Campaign", "single", _TOOL_META, scoring=scoring_criteria(None, "single"), owner=ALICE,
    ))
    row = fetch(
        db,
        "SELECT g.volume_path, g.thumbnail_path, br.owner_email, br.created_by, br.folder, br.output_volume_path"
        " FROM generated_images g JOIN batch_runs br ON br.batch_id = g.batch_id",
    )[0]
    batch_dir = row["output_volume_path"]
    assert batch_dir.startswith(f"{_ROOT}/users/{ALICE}/")
    assert row["volume_path"].startswith(batch_dir + "/") and row["thumbnail_path"] == f"{batch_dir}/thumb.webp"
    assert (row["owner_email"], row["created_by"], row["folder"]) == (ALICE, ALICE, "Campaign")
    assert fetch(db, "SELECT 1 FROM folders WHERE owner_email = %s AND name = 'Campaign'", (ALICE,))


def test_other_users_private_paths_are_off_limits(db_client, db, fake_ws):
    private = f"{_ROOT}/users/{ALICE}/abcd0001/img.png"
    fake_ws.files.store[private] = b"png"
    src = "/api/batch-images/source"
    assert db_client.get(src, params={"path": private}, headers=as_(ALICE)).status_code == 200
    assert db_client.get(src, params={"path": private}, headers=as_(BOB)).status_code == 404
    assert db_client.get("/api/volumes/file", params={"path": private}, headers=as_(BOB)).status_code == 404
    assert db_client.get(src, params={"path": f"{_ROOT}/users/{BOB}/../{ALICE}/abcd0001/img.png"},
                         headers=as_(BOB)).status_code == 400

    # Once Alice publishes the image, its file is reachable by path too (e.g. as a Compose slot).
    _seed_batch(db, "abcd0001", images=1, owner=ALICE)
    execute(db, "UPDATE generated_images SET volume_path = %s, shared_folder = 'team'", (private,))
    assert db_client.get(src, params={"path": private}, headers=as_(BOB)).status_code == 200


# --- batches ------------------------------------------------------------------------------


def test_batches_are_scoped_to_their_owner(db_client, db):
    _seed_batch(db, "alic0010", mode="multi_image", images=2, owner=ALICE)
    _seed_batch(db, "lega0010", mode="multi_image", images=1, owner=None)

    def listed(user):
        return sorted(b["batch_id"] for b in db_client.get("/api/batches", headers=as_(user)).json())

    assert listed(ALICE) == ["alic0010", "lega0010"]
    assert listed(BOB) == ["lega0010"]  # legacy batches stay visible to everyone
    assert db_client.get("/api/batches/alic0010", headers=as_(BOB)).status_code == 404
    assert db_client.delete("/api/batches/alic0010", headers=as_(BOB)).status_code == 404
    assert db_client.delete("/api/batches/lega0010", headers=as_(BOB)).status_code == 403

    # Publishing one image from a batch shows Bob that image only.
    execute(db, "UPDATE generated_images SET shared_folder = 'team' WHERE batch_id = 'alic0010' AND id = 1")
    detail = db_client.get("/api/batches/alic0010", headers=as_(BOB)).json()
    assert [i["id"] for i in detail["images"]] == [1]
    assert len(db_client.get("/api/batches/alic0010", headers=as_(ALICE)).json()["images"]) == 2
    assert db_client.get("/api/batch-images/alic0010/img_2", headers=as_(BOB)).status_code == 404


def test_create_batch_stamps_the_user_and_their_output_dir(app, db_client, db, fake_ws):
    app.state.config.batch_gen_job_id = 42
    runs = []
    fake_ws.jobs = SimpleNamespace(
        run_now=lambda job_id, job_parameters: runs.append(job_parameters) or SimpleNamespace(run_id=7),
    )
    body = {"input_volume_path": f"{_ROOT}/users/{BOB}/inputs", "prompt_template": "{image}"}
    r = db_client.post("/api/batches", json=body, headers=as_(BOB))
    assert r.status_code == 200, r.text
    batch_id = r.json()["batch_id"]
    expected = f"{_ROOT}/users/{BOB}/batches/{batch_id}"
    assert runs[0]["created_by"] == BOB and runs[0]["output_volume_path"] == expected
    row = fetch(db, "SELECT owner_email, created_by, output_volume_path FROM batch_runs WHERE batch_id = %s", (batch_id,))[0]
    assert row == {"owner_email": BOB, "created_by": BOB, "output_volume_path": expected}

    # A batch can't read another user's private inputs.
    body = {"input_volume_path": f"{_ROOT}/users/{ALICE}/inputs", "prompt_template": "{image}"}
    assert db_client.post("/api/batches", json=body, headers=as_(BOB)).status_code == 404


def test_batch_runs_sit_under_my_gallery_and_shared(db_client, db):
    _seed_batch(db, "alic0020", mode="multi_image", images=3, owner=ALICE)  # images 1, 3 succeed
    _seed_batch(db, "bob00020", mode="multi_image", images=1, owner=BOB)
    _seed_batch(db, "lega0020", mode="multi_image", images=1, owner=None)

    def runs(user, scope):
        r = db_client.get("/api/batches", params={"scope": scope}, headers=as_(user))
        assert r.status_code == 200, r.text
        return {b["batch_id"]: (b["successful_images"], b["shared_images"]) for b in r.json()}

    assert runs(ALICE, "mine") == {"alic0020": (2, 0)}
    assert runs(ALICE, "shared") == {"lega0020": (1, 0)}
    assert runs(BOB, "shared") == {"lega0020": (1, 0)}
    assert db_client.get("/api/batches", params={"scope": "nope"}, headers=as_(ALICE)).status_code == 400

    # Publish all: only the owner; failed images stay private; already-shared ones keep their folder.
    execute(db, "UPDATE generated_images SET shared_folder = 'hero' WHERE batch_id = 'alic0020' AND id = 3")
    assert db_client.post("/api/batches/alic0020/publish", json={"folder": "x"}, headers=as_(BOB)).status_code == 403
    r = db_client.post("/api/batches/alic0020/publish", json={"folder": "City Tour"}, headers=as_(ALICE))
    assert r.status_code == 200 and r.json() == {"batch_id": "alic0020", "folder": "city_tour", "published": 1}
    shared = {r["id"]: r["shared_folder"] for r in fetch(db, "SELECT id, shared_folder FROM generated_images WHERE batch_id = 'alic0020'")}
    assert shared == {1: "city_tour", 2: None, 3: "hero"}

    # Bob now sees Alice's run under Shared, counting only its published images.
    assert runs(BOB, "shared") == {"alic0020": (2, 2), "lega0020": (1, 0)}
    assert runs(ALICE, "mine") == {"alic0020": (2, 2)}
    assert _gallery(db_client, BOB, scope="shared", folder="city_tour") == ["alic0020/1"]
