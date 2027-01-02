"""API routes against a real Postgres + pgvector database (the Lakebase stand-in)."""
from __future__ import annotations

import asyncio
import json
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from databricks_vision.backend.core._eval import DEFAULT_CRITERIA
from databricks_vision.backend.routers import gallery
from databricks_vision.backend.routers.generate import _save_and_analyze
from databricks_vision.backend.routers.style_guidelines import (
    COMPOSE_CHECKS,
    ScoringCriteria,
    batch_scoring_criteria,
    scoring_criteria,
)
from image_gen import ImageAnalysis, ImageMetrics
from tests.integration.conftest import execute, fetch

pytestmark = pytest.mark.integration


# The identity requests without an X-Forwarded-Email header resolve to (tests/fakes.py).
TESTER = "tester@example.com"


def _seed_batch(
    db, batch_id: str, *, mode: str = "single", folder: str = "default", images: int = 2,
    owner: str | None = TESTER,
) -> None:
    execute(
        db,
        "INSERT INTO batch_runs (batch_id, batch_name, batch_mode, input_volume_path, prompt_template, status, folder,"
        " owner_email) VALUES (%s, %s, %s, '', 'a prompt', 'succeeded', %s, %s)",
        (batch_id, f"batch {batch_id}", mode, folder, owner),
    )
    for i in range(1, images + 1):
        execute(
            db,
            "INSERT INTO generated_images (id, batch_id, image_name, prompt, status, volume_path, tags, metrics,"
            " thumbnail_path) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s)",
            (
                i, batch_id, f"img_{i}", f"prompt {i}", "success" if i % 2 else "failed",
                f"/Volumes/c/s/generated_images/{batch_id}/img_{i}.png",
                json.dumps(["fox", "snow"]), json.dumps({"quality": 4}),
                f"/Volumes/c/s/generated_images/{batch_id}/img_{i}_thumb.jpeg",
            ),
        )


def test_health_with_database(db_client):
    body = db_client.get("/api/health").json()
    assert body["status"] == "ok" and body["db"] is True


# --- eval criteria ----------------------------------------------------------------------


def test_list_eval_criteria(db_client):
    r = db_client.get("/api/eval-criteria")
    assert r.status_code == 200
    rows = r.json()
    assert [c["key"] for c in rows] == ["quality", "prompt", "text", "safe", "custom"]
    assert rows[-1]["is_custom"] and rows[-1]["enabled"] is False


def test_patch_rejects_instructions_without_trace(db_client, db):
    before = fetch(db, "SELECT instructions FROM eval_criteria WHERE key = 'quality'")[0]["instructions"]
    r = db_client.patch("/api/eval-criteria/quality", json={"instructions": "Rate it 0-5"})
    assert r.status_code == 400 and "{{ trace }}" in r.json()["detail"]
    assert fetch(db, "SELECT instructions FROM eval_criteria WHERE key = 'quality'")[0]["instructions"] == before


def test_patch_builtin_label_rejected(db_client):
    r = db_client.patch("/api/eval-criteria/quality", json={"label": "Looks"})
    assert r.status_code == 400


def test_patch_unknown_criterion_404(db_client):
    assert db_client.patch("/api/eval-criteria/nope", json={"enabled": True}).status_code == 404


def test_enable_and_relabel_custom_criterion(db_client):
    r = db_client.patch(
        "/api/eval-criteria/custom",
        json={"label": "  Brand fit ", "enabled": True, "instructions": "Does {{ trace }} fit the brand? 0-5"},
    )
    assert r.status_code == 200
    assert r.json() == {
        "key": "custom", "label": "Brand fit", "instructions": "Does {{ trace }} fit the brand? 0-5",
        "is_custom": True, "enabled": True,
    }


def test_reset_restores_default_instructions(db_client):
    db_client.patch("/api/eval-criteria/text", json={"instructions": "Custom text check for {{ trace }}"})
    r = db_client.post("/api/eval-criteria/text/reset")
    assert r.status_code == 200
    default = next(c for c in DEFAULT_CRITERIA if c["key"] == "text")
    assert r.json()["instructions"] == default["instructions"]


# --- style guidelines / brand kits ------------------------------------------------------


def test_style_guideline_crud(db_client):
    r = db_client.post(
        "/api/style-guidelines",
        json={"name": " Acme ", "body": "Friendly tone", "palette": ["#1a73e8", " #1A73E8 ", "#fff"]},
    )
    assert r.status_code == 200, r.text
    kit = r.json()
    assert kit["name"] == "Acme"
    assert kit["palette"] == ["#1A73E8", "#FFF"]  # trimmed, upper-cased, de-duplicated

    r = db_client.patch(f"/api/style-guidelines/{kit['id']}", json={"typography": "Inter", "is_default": True})
    assert r.status_code == 200 and r.json()["typography"] == "Inter" and r.json()["is_default"] is True

    assert [g["name"] for g in db_client.get("/api/style-guidelines").json()] == ["Acme"]

    assert db_client.delete(f"/api/style-guidelines/{kit['id']}").status_code == 200
    assert db_client.delete(f"/api/style-guidelines/{kit['id']}").status_code == 404


def test_style_guideline_rejects_bad_palette(db_client):
    r = db_client.post("/api/style-guidelines", json={"name": "Bad", "palette": ["blue"]})
    assert r.status_code == 400


def test_setting_a_new_default_clears_the_old_one(db_client):
    a = db_client.post("/api/style-guidelines", json={"name": "A", "is_default": True}).json()
    b = db_client.post("/api/style-guidelines", json={"name": "B", "is_default": True}).json()
    kits = {g["name"]: g for g in db_client.get("/api/style-guidelines").json()}
    assert kits["B"]["is_default"] and not kits["A"]["is_default"]
    db_client.patch(f"/api/style-guidelines/{a['id']}", json={"is_default": True})
    kits = {g["name"]: g for g in db_client.get("/api/style-guidelines").json()}
    assert kits["A"]["is_default"] and not kits["B"]["is_default"]
    assert b["id"] != a["id"]


def test_brand_kit_logo_roundtrip(db_client, fake_ws):
    kit = db_client.post("/api/style-guidelines", json={"name": "Logo kit"}).json()
    png = BytesIO()
    Image.new("RGBA", (8, 8), (255, 0, 0, 0)).save(png, format="PNG")

    r = db_client.post(
        f"/api/style-guidelines/{kit['id']}/logo",
        files={"logo": ("logo.png", png.getvalue(), "image/png")},
    )
    assert r.status_code == 200, r.text
    path = r.json()["logo_path"]
    assert path == f"/Volumes/test_catalog/test_schema/vision_images/brand-kits/{kit['id']}/logo.png"
    assert fake_ws.files.store[path] == png.getvalue()

    r = db_client.get(f"/api/style-guidelines/{kit['id']}/logo")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content == png.getvalue()

    assert db_client.delete(f"/api/style-guidelines/{kit['id']}/logo").json()["logo_path"] == ""


def test_logo_rejects_non_images(db_client):
    kit = db_client.post("/api/style-guidelines", json={"name": "Text kit"}).json()
    r = db_client.post(
        f"/api/style-guidelines/{kit['id']}/logo", files={"logo": ("x.txt", b"not an image", "text/plain")},
    )
    assert r.status_code == 400


# --- every image's brand kit reaches the judges, now and on re-analysis -----------------


def _kit_id(db_client, name: str, body: str) -> int:
    return db_client.post("/api/style-guidelines", json={"name": name, "body": body}).json()["id"]


def _set_batch_kit(db, batch_id: str, kit_id: int | None) -> None:
    execute(db, "UPDATE batch_runs SET style_guideline_id = %s WHERE batch_id = %s", (kit_id, batch_id))


def _png() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (4, 4)).save(buf, format="PNG")
    return buf.getvalue()


def _analysis(verdict: str | None, conflicts: list[str]) -> ImageAnalysis:
    return ImageAnalysis(
        description="fresh description", tags=[], evaluation="e",
        metrics=ImageMetrics(quality=5, prompt_adherence=5, purpose_fit=5, text_legibility=5, safe_content=5),
        brand_conflicts=conflicts, criteria_evaluation=verdict,
    )


@pytest.fixture
def vision_ws(app, monkeypatch):
    """A VisionWorkspace stand-in: no OpenAI client, no embeddings."""
    monkeypatch.setattr(
        app.state, "vision_workspace",
        SimpleNamespace(openai=None, openai_for_token=lambda _t: None, embed_image=lambda _b: None),
        raising=False,
    )


@pytest.fixture
def reanalyze(db_client, fake_ws, monkeypatch, vision_ws):
    """POST /api/gallery/{batch_id}/1/analyze with the judges faked. Returns (call, seen): `seen`
    collects the ScoringCriteria each re-analysis was given."""
    seen: list[ScoringCriteria] = []

    async def fake_score(request, analyzer, image_bytes, prompt, scoring=ScoringCriteria()):
        seen.append(scoring)
        return _analysis(f"checked: {scoring.criteria}", ["new conflict"])

    monkeypatch.setattr(gallery, "_score_or_analyze", fake_score)
    monkeypatch.setattr(gallery, "ImageAnalyzer", lambda **_: None)

    def call(batch_id: str) -> dict:
        path = fetch(db_client.app.state.db_pool, "SELECT volume_path FROM generated_images WHERE batch_id = %s",
                     (batch_id,))[0]["volume_path"]
        fake_ws.files.store[path] = _png()
        r = db_client.post(f"/api/gallery/{batch_id}/1/analyze")
        assert r.status_code == 200, r.text
        return r.json()

    return call, seen


def test_scoring_criteria():
    assert scoring_criteria("  Logo top-left  ", "single") == ScoringCriteria("Logo top-left", brand_rules=True)
    assert scoring_criteria("   ", "edit") == ScoringCriteria()
    assert scoring_criteria(None, "adapt") == ScoringCriteria()
    assert scoring_criteria("Logo top-left", "compose") == ScoringCriteria(
        f"Logo top-left\n\n{COMPOSE_CHECKS}", brand_rules=True,
    )
    # Compose's own checks alone are not brand rules: no brand-conflict judge.
    assert scoring_criteria(None, "compose") == ScoringCriteria(COMPOSE_CHECKS, brand_rules=False)


def test_batch_scoring_criteria(db_client, db):
    kit = _kit_id(db_client, "Acme", "  Logo top-left only  ")
    blank = _kit_id(db_client, "Blank", "   ")
    for batch_id, mode, kit_id in (
        ("withkit", "multi_image", kit), ("blankkit", "single", blank), ("nokit", "edit", None),
        ("compkit", "compose", kit), ("compnone", "compose", None),
    ):
        _seed_batch(db, batch_id, mode=mode, images=1)
        _set_batch_kit(db, batch_id, kit_id)

    assert batch_scoring_criteria(db, "withkit") == ScoringCriteria("Logo top-left only", brand_rules=True)
    assert batch_scoring_criteria(db, "blankkit") == ScoringCriteria()
    assert batch_scoring_criteria(db, "nokit") == ScoringCriteria()
    assert batch_scoring_criteria(db, "missing") == ScoringCriteria()
    assert batch_scoring_criteria(db, "compkit") == scoring_criteria("Logo top-left only", "compose")
    assert batch_scoring_criteria(db, "compnone") == ScoringCriteria(COMPOSE_CHECKS)

    assert db_client.delete(f"/api/style-guidelines/{kit}").status_code == 200
    assert batch_scoring_criteria(db, "withkit") == ScoringCriteria()  # a deleted kit drops the rules
    assert batch_scoring_criteria(db, "compkit") == ScoringCriteria(COMPOSE_CHECKS)


class _FakeAnalyzer:
    """The structured analyzer _save_and_analyze falls back to when MLflow eval is off."""

    def __init__(self) -> None:
        self.criteria: list[str | None] = []

    async def analyze(self, image_bytes, gen_prompt=None, criteria=None):
        self.criteria.append(criteria)
        return _analysis(f"checked: {criteria}", ["conflict"])


_TOOL_META = {"image_model": "m", "size": "1024x1024", "quality": "auto", "output_format": "png", "background": "auto"}


def _generate(app, db, mode: str, kit_id: int | None, kit_rules: str | None) -> str:
    """Save one generated image the way /generate, /edit, /compose and /adapt do (needs the
    vision_ws fixture); return its batch id."""
    before = {r["batch_id"] for r in fetch(db, "SELECT batch_id FROM batch_runs")}
    asyncio.run(_save_and_analyze(
        SimpleNamespace(app=app), app.state.workspace_client, _FakeAnalyzer(), _png(), ".png",
        f"a {mode} prompt", "default", mode, _TOOL_META,
        scoring=scoring_criteria(kit_rules, mode), brand_kit_id=kit_id, owner=TESTER,
    ))
    (batch_id,) = {r["batch_id"] for r in fetch(db, "SELECT batch_id FROM batch_runs")} - before
    return batch_id


@pytest.mark.parametrize("mode", ["single", "edit", "compose", "adapt"])
def test_every_mode_records_its_brand_kit(app, db_client, db, vision_ws, mode):
    kit = _kit_id(db_client, "Acme", "No competitor products")
    batch_id = _generate(app, db, mode, kit, "No competitor products")

    run = fetch(db, "SELECT batch_mode, style_guideline_id FROM batch_runs WHERE batch_id = %s", (batch_id,))[0]
    assert run == {"batch_mode": mode, "style_guideline_id": kit}
    image = fetch(db, "SELECT criteria_evaluation, brand_conflicts FROM generated_images WHERE batch_id = %s",
                  (batch_id,))[0]
    assert image["criteria_evaluation"].startswith("checked: No competitor products")
    assert image["brand_conflicts"] == ["conflict"]


def test_compose_without_a_kit_has_no_brand_conflicts(app, db_client, db, vision_ws):
    batch_id = _generate(app, db, "compose", None, None)
    image = fetch(db, "SELECT criteria_evaluation, brand_conflicts FROM generated_images WHERE batch_id = %s",
                  (batch_id,))[0]
    assert image == {"criteria_evaluation": f"checked: {COMPOSE_CHECKS}", "brand_conflicts": []}


def test_reanalyzing_a_single_image_keeps_its_kit_verdict(app, db_client, db, reanalyze):
    """Andreas' case on PR #20: Re-analyze on a Single image used to drop its brand kit verdict."""
    call, seen = reanalyze
    kit = _kit_id(db_client, "Acme", "No competitor products")
    batch_id = _generate(app, db, "single", kit, "No competitor products")

    body = call(batch_id)
    assert seen == [ScoringCriteria("No competitor products", brand_rules=True)]
    assert body["criteria_evaluation"] == "checked: No competitor products"
    assert body["brand_conflicts"] == ["new conflict"]
    assert (body["batch_mode"], body["brand_kit_id"], body["brand_kit_name"]) == ("single", kit, "Acme")


def test_reanalyze_scores_a_batch_image_against_its_kits_current_rules(db_client, db, reanalyze):
    call, seen = reanalyze
    kit = _kit_id(db_client, "Acme", "No competitor products")
    _seed_batch(db, "kitbatch", mode="multi_image", images=1)
    _set_batch_kit(db, "kitbatch", kit)
    db_client.patch(f"/api/style-guidelines/{kit}", json={"body": "Logo top-left only"})

    assert call("kitbatch")["criteria_evaluation"] == "checked: Logo top-left only"
    assert seen == [ScoringCriteria("Logo top-left only", brand_rules=True)]


def test_reanalyze_compose_runs_compose_checks_with_and_without_a_kit(db_client, db, reanalyze):
    call, seen = reanalyze
    kit = _kit_id(db_client, "Acme", "No competitor products")
    for batch_id, kit_id in (("compkit", kit), ("compnone", None)):
        _seed_batch(db, batch_id, mode="compose", images=1)
        _set_batch_kit(db, batch_id, kit_id)

    with_kit, without_kit = call("compkit"), call("compnone")
    assert seen == [scoring_criteria("No competitor products", "compose"), ScoringCriteria(COMPOSE_CHECKS)]
    assert with_kit["brand_conflicts"] == ["new conflict"]
    # No kit, no brand: conflicts are left alone, and a first analysis writes the Compose checks verdict.
    assert without_kit["brand_conflicts"] == []
    assert without_kit["criteria_evaluation"] == f"checked: {COMPOSE_CHECKS}"


@pytest.mark.parametrize("case", ["no kit recorded", "kit deleted", "compose, no kit recorded"])
def test_reanalysis_without_kit_rules_keeps_the_existing_verdict(db_client, db, reanalyze, case):
    """Older images (made before every mode recorded its kit) and images whose kit was deleted keep
    the verdict they were given; the rest of the analysis is refreshed."""
    call, seen = reanalyze
    _seed_batch(db, "old", mode="compose" if case.startswith("compose") else "single", images=1)
    execute(
        db,
        "UPDATE generated_images SET criteria_evaluation = 'old verdict', brand_conflicts = '[\"old conflict\"]'"
        " WHERE batch_id = 'old'",
    )
    if case == "kit deleted":
        kit = _kit_id(db_client, "Acme", "No competitor products")
        _set_batch_kit(db, "old", kit)
        db_client.delete(f"/api/style-guidelines/{kit}")

    body = call("old")
    assert seen[0].brand_rules is False
    assert body["description"] == "fresh description"
    assert body["criteria_evaluation"] == "old verdict"
    assert body["brand_conflicts"] == ["old conflict"]


def test_gallery_and_batch_detail_say_which_kit_scored_an_image(db_client, db):
    kit = _kit_id(db_client, "Acme", "No competitor products")
    _seed_batch(db, "withkit", mode="multi_image", images=1)
    _set_batch_kit(db, "withkit", kit)
    _seed_batch(db, "nokit", mode="compose", images=1)

    def gallery_kit(batch_id):
        (img,) = db_client.get("/api/gallery", params={"batch_id": batch_id}).json()
        return img["batch_mode"], img["brand_kit_id"], img["brand_kit_name"]

    def detail_kit(batch_id):
        (img,) = db_client.get(f"/api/batches/{batch_id}").json()["images"]
        return img["batch_mode"], img["brand_kit_id"], img["brand_kit_name"]

    for read in (gallery_kit, detail_kit):
        assert read("withkit") == ("multi_image", kit, "Acme")
        assert read("nokit") == ("compose", None, None)

    db_client.delete(f"/api/style-guidelines/{kit}")
    for read in (gallery_kit, detail_kit):
        assert read("withkit") == ("multi_image", kit, None)  # the UI shows "kit deleted"


def test_generate_rejects_a_bad_brand_kit_id(db_client):
    assert db_client.post("/api/generate", data={"prompt": "p", "brand_kit_id": "999"}).status_code == 404
    assert db_client.post("/api/generate", data={"prompt": "p", "brand_kit_id": "abc"}).status_code == 400


# --- folders + gallery ------------------------------------------------------------------


def test_folder_lifecycle(db_client, db, fake_ws):
    folders = db_client.get("/api/folders").json()
    assert [(f["name"], f["image_count"]) for f in folders if not f["shared"]] == [("default", 0)]

    r = db_client.post("/api/folders", json={"name": "Summer Campaign"})
    assert r.status_code == 200 and r.json()["name"] == "summer_campaign"
    # Idempotent: creating it again returns the same folder.
    assert db_client.post("/api/folders", json={"name": "summer campaign"}).json()["id"] == r.json()["id"]

    _seed_batch(db, "aaaa0001", folder="summer_campaign", images=3)
    counts = {f["name"]: f["image_count"] for f in db_client.get("/api/folders").json() if not f["shared"]}
    assert counts == {"default": 0, "summer_campaign": 2}  # only status='success' rows count

    assert db_client.delete("/api/folders/default").status_code == 400
    r = db_client.delete("/api/folders/summer_campaign")
    assert r.status_code == 200 and r.json()["rows_deleted"] == 3
    assert fetch(db, "SELECT COUNT(*) AS n FROM generated_images")[0]["n"] == 0  # FK cascade
    assert len(fake_ws.files.deleted) == 6  # every image + thumbnail path, best-effort


def test_gallery_lists_successful_images_with_decoded_json(db_client, db):
    _seed_batch(db, "bbbb0001", images=3)
    r = db_client.get("/api/gallery")
    assert r.status_code == 200
    images = r.json()
    assert sorted(i["image_name"] for i in images) == ["img_1", "img_3"]
    assert all(i["tags"] == ["fox", "snow"] and i["metrics"] == {"quality": 4} for i in images)
    assert all(i["folder"] == "default" for i in images)


def test_gallery_filters(db_client, db):
    _seed_batch(db, "cccc0001", mode="single", folder="default", images=1)
    _seed_batch(db, "cccc0002", mode="multi_image", folder="default", images=1)
    execute(db, "INSERT INTO folders (name) VALUES ('other')")
    _seed_batch(db, "cccc0003", mode="compose", folder="other", images=1)

    def ids(**params):
        return sorted(i["batch_id"] for i in db_client.get("/api/gallery", params=params).json())

    assert ids() == ["cccc0001", "cccc0002", "cccc0003"]
    assert ids(mode="single") == ["cccc0001", "cccc0003"]  # every single-image mode
    assert ids(mode="multi_image") == ["cccc0002"]
    assert ids(folder="other") == ["cccc0003"]
    assert ids(batch_id="cccc0002") == ["cccc0002"]
    assert len(db_client.get("/api/gallery", params={"limit": 1, "page": 2}).json()) == 1


# --- batches ----------------------------------------------------------------------------


def test_list_batches_counts_images(db_client, db):
    _seed_batch(db, "dddd0001", mode="multi_image", images=3)
    batches = db_client.get("/api/batches").json()
    assert len(batches) == 1
    assert batches[0]["total_images"] == 3 and batches[0]["successful_images"] == 2


def test_batch_detail_includes_version_counts(db_client, db):
    _seed_batch(db, "eeee0001", mode="multi_image", images=2)
    execute(
        db,
        "INSERT INTO image_versions (batch_id, image_id, version, prompt, status) VALUES"
        " ('eeee0001', 1, 1, 'v1', 'success'), ('eeee0001', 1, 2, 'v2', 'success')",
    )
    r = db_client.get("/api/batches/eeee0001")
    assert r.status_code == 200
    body = r.json()
    assert body["batch"]["batch_id"] == "eeee0001"
    versions = {i["image_name"]: i["version_count"] for i in body["images"]}
    assert versions == {"img_1": 2, "img_2": 0}


def test_unknown_batch_404(db_client):
    assert db_client.get("/api/batches/zzzz9999").status_code == 404
