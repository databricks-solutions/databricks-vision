"""Folder rows (issue #15). A personal folder is a `folders` row with the owner's email; a shared
folder has `owner_email IS NULL`. Names are unique per owner and among shared folders. Folders are
database metadata only: files live under vision_images/users/<email>/<batch_id>/ wherever the
image is filed, so moving or publishing an image never touches the Volume."""
from __future__ import annotations

from fastapi import HTTPException
from psycopg_pool import ConnectionPool

DEFAULT_FOLDER = "default"
_MAX_NAME = 100


def normalize_folder_name(name: str | None) -> str:
    """Same rule the folder dialog has always applied: trimmed, lowercase, spaces → underscores."""
    cleaned = (name or "").strip().lower().replace(" ", "_")
    if not cleaned:
        return DEFAULT_FOLDER
    if len(cleaned) > _MAX_NAME:
        raise HTTPException(400, f"Folder names are at most {_MAX_NAME} characters")
    return cleaned


def ensure_folder(pool: ConnectionPool, name: str, *, owner: str | None, created_by: str) -> None:
    """Create the folder if it doesn't exist. owner=None makes a shared folder."""
    with pool.connection() as conn:
        conn.execute(
            """INSERT INTO folders (name, owner_email, created_by) VALUES (%s, %s, %s)
               ON CONFLICT DO NOTHING""",
            (name, owner, created_by),
        )
        conn.commit()
