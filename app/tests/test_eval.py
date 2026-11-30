"""MLflow judge construction (offline — make_judge only validates the template, no model call)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import mlflow
import pytest

from databricks_vision.backend.core import _eval
from databricks_vision.backend.core._eval import (
    DEFAULT_CRITERIA,
    ImageEvaluator,
    build_judges,
    load_criteria,
    validate_criterion_instructions,
)
from image_gen import DEFAULT_LANGUAGE_MODEL, ImageAnalysis, ImageMetrics

MODEL = f"databricks:/{DEFAULT_LANGUAGE_MODEL}"
VALID = "Score the image in {{ trace }} from 0-5 with a one-sentence rationale."


@pytest.mark.parametrize("bad", [None, "", "   \n "])
def test_empty_instructions_rejected(bad):
    with pytest.raises(ValueError, match="cannot be empty"):
        validate_criterion_instructions(bad, MODEL, "none")


def test_instructions_without_trace_placeholder_rejected():
    # make_judge would accept {{ inputs }} alone, but then the judge scores the image blind.
    with pytest.raises(ValueError, match=r"\{\{ trace \}\}"):
        validate_criterion_instructions("Rate {{ inputs }} from 0-5", MODEL, "none")


@pytest.mark.parametrize("instructions", [VALID, "Score {{trace}} 0-5"])
def test_valid_instructions_accepted(instructions):
    validate_criterion_instructions(instructions, MODEL, "none")


def test_default_criteria_shape():
    assert [c["key"] for c in DEFAULT_CRITERIA] == ["quality", "prompt", "text", "safe", "custom"]
    for c in DEFAULT_CRITERIA:
        validate_criterion_instructions(c["instructions"], MODEL, "none")
    assert DEFAULT_CRITERIA[-1]["is_custom"] and DEFAULT_CRITERIA[-1]["enabled"] is False


def test_load_criteria_without_pool_falls_back_to_defaults():
    rows = load_criteria(None)
    assert [r["key"] for r in rows] == [c["key"] for c in DEFAULT_CRITERIA]
    assert {r["key"]: r["enabled"] for r in rows}["custom"] is False
    assert all("enabled" in r for r in rows)


def test_build_judges_skips_disabled_criteria():
    criteria = [{**c, "enabled": c.get("enabled", True)} for c in DEFAULT_CRITERIA]
    judges = build_judges(MODEL, "none", criteria)
    assert set(judges) == {"quality", "prompt", "text", "safe", "brand_conflict", "criteria_adherence"}


def test_one_bad_criterion_drops_only_its_own_judge(monkeypatch):
    """Regression: a single bad criterion used to take down the whole judge set."""
    real_make_judge = _eval._make_judge

    def flaky_make_judge(name, instructions, value_type, model, reasoning_effort):
        if name == "text":
            raise ValueError("broken template")
        return real_make_judge(name, instructions, value_type, model, reasoning_effort)

    monkeypatch.setattr(_eval, "_make_judge", flaky_make_judge)
    criteria = [{**c, "enabled": True} for c in DEFAULT_CRITERIA]
    judges = build_judges(MODEL, "none", criteria)
    assert "text" not in judges
    assert {"quality", "prompt", "safe", "custom", "brand_conflict", "criteria_adherence"} <= set(judges)


@pytest.mark.parametrize("brand_rules", [True, False])
def test_score_image_runs_the_brand_conflict_judge_only_for_brand_rules(monkeypatch, brand_rules):
    """Compose's own checks are criteria but not brand rules: without a kit there's no brand to
    conflict with, so the brand-conflict judge is skipped and any analyzer conflicts are dropped."""
    for name in ("flush_trace_async_logging", "flush_artifact_async_logging", "log_feedback"):
        monkeypatch.setattr(mlflow, name, lambda *a, **k: None)
    monkeypatch.setattr(mlflow, "get_trace", lambda *a, **k: "trace")

    evaluator = object.__new__(ImageEvaluator)  # skip __init__: no config, pool or real judges
    evaluator._criteria = []
    evaluator._judges = {"brand_conflict": "brand_conflict", "criteria_adherence": "criteria_adherence"}
    evaluator._reload_if_changed = lambda: None
    evaluator._downscale = lambda b: b
    analysis = ImageAnalysis(
        description="d", tags=[], evaluation="e",
        metrics=ImageMetrics(quality=5, prompt_adherence=5, purpose_fit=5, text_legibility=5, safe_content=5),
        brand_conflicts=["analyzer conflict"],
    )

    async def traced_analyze(*_args):
        return analysis, "trace-id"

    ran: list[str] = []

    async def run_judge(judge, trace, judge_inputs):
        ran.append(judge)
        return SimpleNamespace(value="conflict" if judge == "brand_conflict" else "yes", rationale=f"{judge} says")

    evaluator._traced_analyze = traced_analyze
    evaluator._run_judge = run_judge

    merged = asyncio.run(evaluator.score_image(None, b"img", "a prompt", "the criteria", brand_rules=brand_rules))
    if brand_rules:
        assert ran == ["brand_conflict", "criteria_adherence"]
        assert merged.brand_conflicts == ["analyzer conflict"]
    else:
        assert ran == ["criteria_adherence"]
        assert merged.brand_conflicts == []
    assert merged.criteria_evaluation == "criteria_adherence says"
