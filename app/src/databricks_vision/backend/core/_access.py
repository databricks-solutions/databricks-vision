"""Who is calling, and what they may see.

Every file and DB operation still runs as the app service principal (see `_defaults._get_user_ws`),
so privacy is enforced here, in the app. The caller's identity comes from the
`X-Forwarded-Email` header that the Databricks Apps proxy sets. Locally there is no proxy, so we
fall back to the identity the SDK authenticates as (the developer's CLI user).

Visibility rules (issue #15):
- An image is visible to its owner (`batch_runs.owner_email`) and to everyone once it is
  published to a Shared folder (`generated_images.shared_folder`).
- Legacy images (from before ownership existed) have `owner_email IS NULL`; a one-shot migration
  published them to Shared, so nothing visible before became invisible.
- Admins (`AppConfig.admin_emails`) may unpublish or delete anyone's shared items, delete shared
  folders and assign owners to legacy items. They do not see other users' private items.

Lookups that fail a visibility check raise 404 rather than 403, so batch ids can't be probed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated, TypeAlias

from fastapi import Depends, HTTPException, Request
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from ._config import logger

# The email becomes a directory name (vision_images/users/<email>/), so accept only a strict
# shape. Service principals have no email; their application id (a UUID) is accepted instead.
_EMAIL_RE = re.compile(r"^[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9-]+(\.[a-z0-9-]+)+$")
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def normalize_identity(value: str | None) -> str | None:
    """Lowercase *value* and return it if it is a safe email or UUID, else None."""
    if not value:
        return None
    ident = value.strip().lower()
    if len(ident) > 255 or ".." in ident:
        return None
    if _EMAIL_RE.match(ident) or _UUID_RE.match(ident):
        return ident
    return None


@dataclass(frozen=True)
class CurrentUser:
    email: str
    is_admin: bool = False


def _fallback_identity(request: Request) -> str | None:
    """Local dev / tests: the identity the SDK client authenticates as, cached on app.state."""
    cached = getattr(request.app.state, "fallback_user_email", None)
    if cached:
        return cached
    ws = request.app.state.workspace_client
    try:
        ident = normalize_identity(ws.current_user.me().user_name)
    except Exception as exc:  # noqa: BLE001 — SDK raises many types; any failure means "unknown"
        logger.warning("Could not resolve the current user: %s", exc)
        return None
    if ident:
        request.app.state.fallback_user_email = ident
    return ident


def get_current_user(request: Request) -> CurrentUser:
    header = request.headers.get("X-Forwarded-Email")
    email = normalize_identity(header) if header else _fallback_identity(request)
    if not email:
        raise HTTPException(401, "Could not identify the signed-in user")
    admins = request.app.state.config.admin_emails
    return CurrentUser(email=email, is_admin=email in admins)


CurrentUserDependency: TypeAlias = Annotated[CurrentUser, Depends(get_current_user)]


# --- SQL helpers ---

# Rows visible to the caller. Use in queries that join generated_images g + batch_runs br and pass
# the caller's email as the named parameter %(me)s.
VISIBLE_SQL = "(br.owner_email = %(me)s OR g.shared_folder IS NOT NULL)"


def _fetch_one(pool: ConnectionPool, sql: str, params: dict) -> dict | None:
    with pool.connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        conn.commit()
    return dict(row) if row else None


def image_access(pool: ConnectionPool, batch_id: str, image_id: int) -> dict | None:
    """Ownership facts for one image: owner_email, shared_folder, volume paths and batch mode."""
    return _fetch_one(
        pool,
        """SELECT g.volume_path, g.thumbnail_path, g.shared_folder, g.prompt,
                  br.owner_email, br.batch_mode, br.folder
           FROM generated_images g JOIN batch_runs br ON br.batch_id = g.batch_id
           WHERE g.batch_id = %(batch_id)s AND g.id = %(image_id)s""",
        {"batch_id": batch_id, "image_id": image_id},
    )


def require_visible_image(pool: ConnectionPool, user: CurrentUser, batch_id: str, image_id: int) -> dict:
    row = image_access(pool, batch_id, image_id)
    if row is None or not (row["owner_email"] == user.email or row["shared_folder"] is not None):
        raise HTTPException(404, "Image not found")
    return row


def require_image_owner(
    pool: ConnectionPool, user: CurrentUser, batch_id: str, image_id: int, *, allow_admin: bool = True,
) -> dict:
    """The caller must own the image (or be an admin, when allowed). 404 when they can't see it at
    all, 403 when they can see it (it's shared) but may not change it."""
    row = require_visible_image(pool, user, batch_id, image_id)
    if row["owner_email"] == user.email or (allow_admin and user.is_admin):
        return row
    raise HTTPException(403, "Only the image's owner or an admin can do that")


def _users_dir(request: Request) -> str:
    return f"{request.app.state.config.vision_volume.rstrip('/')}/users"


def path_owner(request: Request, path: str) -> str | None:
    """The user whose personal directory *path* is in (vision_images/users/<email>/...), or None
    when the path is anywhere else (legacy layout, brand kits, other volumes)."""
    prefix = _users_dir(request) + "/"
    if not path.startswith(prefix):
        return None
    return path[len(prefix):].split("/", 1)[0] or None


def guard_volume_path(request: Request, user: CurrentUser, path: str) -> None:
    """Stop user-supplied Volume paths (volume browser, Compose slots, batch inputs) from
    reaching another user's private files. A path inside someone else's personal directory is
    allowed only when it is the file or thumbnail of an image they published. Paths outside
    users/ are unchanged: the app SP's reach, as before."""
    if ".." in path.split("/"):
        raise HTTPException(400, "Path must not contain '..'")
    owner = path_owner(request, path.rstrip("/"))
    if owner is None or owner == user.email:
        return
    pool = getattr(request.app.state, "db_pool", None)
    if pool is not None and _fetch_one(
        pool,
        """SELECT 1 FROM generated_images
           WHERE shared_folder IS NOT NULL AND (volume_path = %(p)s OR thumbnail_path = %(p)s)""",
        {"p": path},
    ):
        return
    raise HTTPException(404, "Path not found")


def filter_browse_entries(request: Request, user: CurrentUser, directory: str, entries: list) -> list:
    """Listing vision_images/users/ shows only the caller's own directory."""
    if directory.rstrip("/") != _users_dir(request):
        return entries
    return [e for e in entries if (e.name or "").rstrip("/").lower() == user.email]


def batch_access(pool: ConnectionPool, batch_id: str) -> dict | None:
    return _fetch_one(
        pool,
        """SELECT br.batch_id, br.owner_email, br.batch_mode,
                  EXISTS (SELECT 1 FROM generated_images g
                          WHERE g.batch_id = br.batch_id AND g.shared_folder IS NOT NULL) AS has_shared
           FROM batch_runs br WHERE br.batch_id = %(batch_id)s""",
        {"batch_id": batch_id},
    )


def require_visible_batch(pool: ConnectionPool, user: CurrentUser, batch_id: str) -> dict:
    """Mine, a legacy batch (no owner), or a batch with at least one published image."""
    row = batch_access(pool, batch_id)
    if row is None or not (
        row["owner_email"] == user.email or row["owner_email"] is None or row["has_shared"]
    ):
        raise HTTPException(404, "Batch not found")
    return row


def require_batch_owner(pool: ConnectionPool, user: CurrentUser, batch_id: str) -> dict:
    """Change a batch: its owner, or an admin (legacy batches are admin-only)."""
    row = require_visible_batch(pool, user, batch_id)
    if row["owner_email"] == user.email or user.is_admin:
        return row
    raise HTTPException(403, "Only the batch's owner or an admin can do that")
