"""Search endpoints — semantic (SigLIP cosine) and FTS, plus by-image / similar-to-row.

Every search covers only images the caller can see (core/_access.py): `scope=all` (default) is
their own images plus everything in Shared; `mine` and `shared` narrow it to one side."""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request, UploadFile
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from ..core import Dependencies
from ..core._access import VISIBLE_SQL, CurrentUser, require_visible_image
from ..models import SearchResponse, SearchResultItem

router = APIRouter(tags=["search"])


def _pg_fetch(pool: ConnectionPool, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
    with pool.connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
        conn.commit()
    return [dict(r) for r in rows]


_SCOPES = {
    "all": VISIBLE_SQL,
    "mine": "br.owner_email = %(me)s",
    "shared": "g.shared_folder IS NOT NULL",
}


def _scope_sql(scope: str) -> str:
    if scope not in _SCOPES:
        raise HTTPException(400, "scope must be 'all', 'mine' or 'shared'")
    return _SCOPES[scope]


# --- FTS (legacy / opt-in via mode=fts) ---

_DOC_EXPR = """to_tsvector('english',
    coalesce(g.prompt, '') || ' ' ||
    coalesce(g.image_name, '') || ' ' ||
    coalesce(g.variation_label, '') || ' ' ||
    coalesce(g.description, '') || ' ' ||
    coalesce(br.batch_name, '')
)"""

_FTS_SQL = f"""
    SELECT
        g.batch_id,
        g.id AS image_id,
        g.image_name,
        g.prompt,
        g.volume_path,
        g.variation_label,
        g.description,
        g.tags,
        g.thumbnail_path,
        br.batch_name,
        br.batch_mode,
        br.owner_email,
        g.shared_folder,
        ts_rank({_DOC_EXPR}, to_tsquery('english', %(q)s)) AS score
    FROM generated_images g
    JOIN batch_runs br ON br.batch_id = g.batch_id
    WHERE
        g.status = 'success'
        AND {_DOC_EXPR} @@ to_tsquery('english', %(q)s)
        AND {{scope}}
    ORDER BY score DESC
    LIMIT %(limit)s
"""


def _build_prefix_query(user_input: str) -> str:
    words = re.findall(r"[a-zA-Z0-9]+", user_input)
    if not words:
        return ""
    return " & ".join(f"{w}:*" for w in words)


# --- Semantic (cosine over SigLIP embeddings) ---

# Cosine similarity floor — drop matches that are essentially unrelated. The SigLIP
# distribution typically clusters relevant matches > 0.05 and noise close to 0.
_SIM_FLOOR = 0.05

_SEMANTIC_SQL = """
    SELECT
        g.batch_id,
        g.id AS image_id,
        g.image_name,
        g.prompt,
        g.volume_path,
        g.variation_label,
        g.description,
        g.tags,
        g.thumbnail_path,
        br.batch_name,
        br.batch_mode,
        br.owner_email,
        g.shared_folder,
        1 - (g.embedding <=> %(emb)s::vector) AS score
    FROM generated_images g
    JOIN batch_runs br ON br.batch_id = g.batch_id
    WHERE g.status = 'success'
      AND g.embedding IS NOT NULL
      AND {scope}
      {extra_where}
    ORDER BY g.embedding <=> %(emb)s::vector
    LIMIT %(limit)s
"""


def _semantic_query(
    pool: ConnectionPool,
    embedding: list[float],
    limit: int,
    user: CurrentUser,
    scope: str = "all",
    exclude: tuple[str, int] | None = None,
) -> list[dict[str, Any]]:
    extra_where = ""
    params: dict[str, Any] = {"emb": embedding, "limit": limit, "me": user.email}
    if exclude:
        extra_where = "AND NOT (g.batch_id = %(ex_batch)s AND g.id = %(ex_id)s)"
        params.update(ex_batch=exclude[0], ex_id=exclude[1])
    sql = _SEMANTIC_SQL.format(scope=_scope_sql(scope), extra_where=extra_where)
    rows = _pg_fetch(pool, sql, params)
    return [r for r in rows if (r.get("score") or 0) >= _SIM_FLOOR]


def _row_to_item(row: dict) -> SearchResultItem:
    tags = row.get("tags") or []
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except Exception:
            tags = []
    row = {**row, "tags": tags}
    return SearchResultItem(**row)


# --- Routes ---


@router.get("/search", response_model=SearchResponse, operation_id="searchImages")
async def search_images(
    request: Request,
    q: str,
    db: Dependencies.DB,
    user: Dependencies.User,
    mode: str = "semantic",
    scope: str = "all",
    limit: int = 40,
):
    """Text → image search. `mode=semantic` (default) runs SigLIP cosine over the
    embedding column; `mode=fts` falls back to Postgres full-text on prompt+description.
    """
    if not q.strip():
        return SearchResponse(results=[], query=q)

    if mode == "fts":
        tsquery = _build_prefix_query(q)
        if not tsquery:
            return SearchResponse(results=[], query=q)
        sql = _FTS_SQL.format(scope=_scope_sql(scope))
        rows = _pg_fetch(db, sql, {"q": tsquery, "limit": limit, "me": user.email})
        return SearchResponse(results=[_row_to_item(r) for r in rows], query=q)

    # Semantic path: embed the query text, run cosine over generated_images.embedding.
    vw = request.app.state.vision_workspace
    try:
        embedding = await asyncio.to_thread(vw.embed_text, q.strip())
    except Exception as exc:
        raise HTTPException(503, f"Embedding endpoint unavailable: {exc}")
    rows = _semantic_query(db, embedding, limit, user, scope)
    return SearchResponse(results=[_row_to_item(r) for r in rows], query=q)


@router.post("/search/by-image", response_model=SearchResponse, operation_id="searchByImage")
async def search_by_image(
    request: Request,
    db: Dependencies.DB,
    user: Dependencies.User,
    image: UploadFile,
    scope: str = "all",
    limit: int = 40,
):
    """Image → image similarity search. Embed the uploaded image with SigLIP, run cosine."""
    data = await image.read()
    if not data:
        raise HTTPException(400, "Empty image upload")

    vw = request.app.state.vision_workspace
    try:
        embedding = await asyncio.to_thread(vw.embed_image, data)
    except Exception as exc:
        raise HTTPException(503, f"Embedding endpoint unavailable: {exc}")

    rows = _semantic_query(db, embedding, limit, user, scope)
    label = image.filename or "uploaded image"
    return SearchResponse(results=[_row_to_item(r) for r in rows], query=label)


@router.get("/search/similar/{batch_id}/{image_id}", response_model=SearchResponse, operation_id="searchSimilar")
async def search_similar(
    request: Request,
    batch_id: str,
    image_id: int,
    db: Dependencies.DB,
    user: Dependencies.User,
    scope: str = "all",
    limit: int = 40,
):
    """Find images similar to an existing gallery row using its stored embedding.
    Falls back to embedding the image bytes on demand if the row's embedding is null."""
    require_visible_image(db, user, batch_id, image_id)
    rows = _pg_fetch(
        db,
        "SELECT image_name, volume_path, embedding FROM generated_images WHERE batch_id = %s AND id = %s",
        (batch_id, image_id),
    )
    if not rows:
        raise HTTPException(404, "Source image not found")
    src = rows[0]
    embedding = src.get("embedding")

    if embedding is None:
        # Older rows may lack an embedding — compute one on the fly so Find similar still works.
        vol = src.get("volume_path")
        if not vol:
            raise HTTPException(409, "Source row has no volume_path; cannot embed on demand")
        ws = request.app.state.workspace_client
        try:
            data = ws.files.download(vol).contents.read()
            vw = request.app.state.vision_workspace
            embedding = await asyncio.to_thread(vw.embed_image, data)
        except Exception as exc:
            raise HTTPException(503, f"Could not compute embedding for source: {exc}")

    matches = _semantic_query(db, embedding, limit, user, scope, exclude=(batch_id, image_id))
    label = src.get("image_name") or f"{batch_id}/{image_id}"
    return SearchResponse(results=[_row_to_item(r) for r in matches], query=label)
