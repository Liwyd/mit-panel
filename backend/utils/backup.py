import os
import sqlite3
import shutil
import tempfile
from pathlib import Path
from fastapi import UploadFile, HTTPException
from backend.utils.logger import logger


def create_consistent_sqlite_backup(db_path: str) -> str:
    """Create a private, standalone snapshot, including committed WAL data.

    The source is opened read-only and SQLite's online backup API produces a
    transactionally consistent database without copying live journal sidecars.
    The caller owns and must remove the returned temporary file.
    """
    if not os.path.isfile(db_path):
        raise FileNotFoundError("Database file not found")

    fd, backup_path = tempfile.mkstemp(prefix="mitpanel-backup-", suffix=".db")
    os.close(fd)
    os.chmod(backup_path, 0o600)
    source = destination = None
    try:
        source_uri = Path(db_path).resolve().as_uri() + "?mode=ro"
        source = sqlite3.connect(source_uri, uri=True, timeout=30)
        source.execute("PRAGMA query_only=ON")
        destination = sqlite3.connect(backup_path, timeout=30)
        source.backup(destination, pages=256, sleep=0.01)
        integrity = destination.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise sqlite3.DatabaseError("SQLite backup integrity check failed")
        destination.close()
        destination = None
        source.close()
        source = None
        os.chmod(backup_path, 0o600)
        return backup_path
    except Exception:
        if destination is not None:
            destination.close()
        if source is not None:
            source.close()
        try:
            os.unlink(backup_path)
        except FileNotFoundError:
            pass
        raise


def create_backup(db_path: str) -> str:
    """Create a backup of the database file"""
    if not os.path.exists(db_path):
        raise HTTPException(status_code=404, detail="Database file not found")

    backup_path = f"backup-{db_path}"
    shutil.copy2(db_path, backup_path)
    logger.info(f"Database backup created at {backup_path}")
    return backup_path


def restore_database(db_path: str, uploaded_file: UploadFile) -> None:
    """Restore database from uploaded file"""

    temp_path = f"{db_path}.temp"
    try:
        with open(temp_path, "wb") as buffer:
            shutil.copyfileobj(uploaded_file.file, buffer)

        with open(temp_path, "rb") as f:
            header = f.read(16)
            if not header.startswith(b"SQLite format 3\x00"):
                raise HTTPException(status_code=400, detail="Invalid database file")

        # Replace the current db
        shutil.move(temp_path, db_path)
        logger.info(f"Database restored from uploaded file")

    except Exception as e:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        logger.error(f"Failed to restore database: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Failed to restore database: {str(e)}"
        )
