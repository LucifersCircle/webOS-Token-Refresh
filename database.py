"""Shared SQLite setup and connection helpers for the web app and task runner."""

import logging
import os
import sqlite3
from contextlib import closing


DB_FILE = os.getenv("DB_FILE", "/usr/src/app/db/keys.db")
logger = logging.getLogger(__name__)


def initialize_database(db_file=DB_FILE):
    """Create the schema if needed; propagate failures so callers fail startup."""
    logger.info("Initializing database at %s", db_file)
    try:
        with closing(sqlite3.connect(db_file, timeout=30)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS keys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    encrypted_key BLOB NOT NULL,
                    key_hash TEXT NOT NULL
                )
                """
            )
            conn.commit()
    except sqlite3.Error:
        logger.exception("Failed to initialize database at %s", db_file)
        raise


def connect_database(db_file=DB_FILE, *, timeout=30):
    """Open a fresh connection; callers own and must close the returned handle."""
    return sqlite3.connect(db_file, timeout=timeout)
