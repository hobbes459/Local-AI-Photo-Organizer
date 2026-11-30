"""Persistent SQLite media inventory."""

import sqlite3
from pathlib import Path


# Database schema for Alpha v0.1.
SCHEMA = """
CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY,
    root_directory TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    settings TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS media_files (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL,
    path TEXT NOT NULL,
    filename TEXT NOT NULL,
    extension TEXT NOT NULL,
    media_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    modified_timestamp REAL NOT NULL,
    attributes INTEGER NOT NULL,
    hidden INTEGER NOT NULL,
    system INTEGER NOT NULL,
    FOREIGN KEY (scan_id) REFERENCES scan_runs(id),
    UNIQUE (scan_id, path)
);

CREATE TABLE IF NOT EXISTS scan_issues (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL,
    path TEXT NOT NULL,
    issue_type TEXT NOT NULL,
    reason TEXT NOT NULL,
    FOREIGN KEY (scan_id) REFERENCES scan_runs(id)
);

CREATE INDEX IF NOT EXISTS idx_media_scan
ON media_files(scan_id);

CREATE INDEX IF NOT EXISTS idx_media_type
ON media_files(media_type);

CREATE INDEX IF NOT EXISTS idx_media_extension
ON media_files(extension);

CREATE TABLE IF NOT EXISTS discovered_directories (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL,
    path TEXT NOT NULL,
    attributes INTEGER NOT NULL,
    hidden INTEGER NOT NULL,
    system INTEGER NOT NULL,
    dot_named INTEGER NOT NULL,
    FOREIGN KEY (scan_id) REFERENCES scan_runs(id),
    UNIQUE (scan_id, path)
);

CREATE INDEX IF NOT EXISTS idx_issues_scan
ON scan_issues(scan_id);
"""


def open_database(database_path):
    """Open or create the local inventory database."""

    path = Path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA)

    return connection


def start_scan(connection, root_directory, settings="{}"):
    """Create a persistent record for a new scan."""

    cursor = connection.execute(
        """
        INSERT INTO scan_runs (root_directory, settings)
        VALUES (?, ?)
        """,
        (str(root_directory), settings),
    )

    connection.commit()
    return cursor.lastrowid


def record_media(connection, scan_id, media):
    """Insert a discovered media file into the inventory."""

    connection.execute(
        """
        INSERT INTO media_files (
            scan_id, path, filename, extension,
            media_type, size_bytes, modified_timestamp,
            attributes, hidden, system
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(scan_id, path) DO NOTHING
        """,
        (
            scan_id,
            media["path"],
            media["filename"],
            media["extension"],
            media["media_type"],
            media["size_bytes"],
            media["modified_timestamp"],
            media["attributes"],
            int(media["hidden"]),
            int(media["system"]),
        ),
    )


def record_issue(connection, scan_id, path, issue_type, reason):
    """Record skipped or inaccessible files and directories."""

    connection.execute(
        """
        INSERT INTO scan_issues (
            scan_id, path, issue_type, reason
        )
        VALUES (?, ?, ?, ?)
        """,
        (scan_id, str(path), issue_type, str(reason)),
    )


def record_directory(connection, scan_id, path, attributes):
    """Record hidden, system and dot-named directories."""

    hidden = bool(attributes & 0x2)
    system = bool(attributes & 0x4)
    dot_named = Path(path).name.startswith(".")

    if not (hidden or system or dot_named):
        return

    connection.execute(
        '''
        INSERT INTO discovered_directories (
            scan_id, path, attributes, hidden, system, dot_named
        )
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(scan_id, path) DO NOTHING
        ''',
        (
            scan_id, str(path), attributes,
            int(hidden), int(system), int(dot_named)
        ),
    )


def finish_scan(connection, scan_id, status="completed"):
    """Save pending records and update the scan status."""

    if status not in ("completed", "interrupted", "failed"):
        raise ValueError("Invalid scan completion status")

    connection.execute(
        """
        UPDATE scan_runs
        SET status = ?, finished_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (status, scan_id),
    )

    connection.commit()


def get_scan_summary(connection, scan_id):
    """Calculate inventory totals for a particular scan."""

    media = connection.execute(
        """
        SELECT media_type,
               COUNT(*) AS file_count,
               COALESCE(SUM(size_bytes), 0) AS total_bytes
        FROM media_files
        WHERE scan_id = ?
        GROUP BY media_type
        """,
        (scan_id,),
    ).fetchall()

    issues = connection.execute(
        """
        SELECT issue_type, COUNT(*) AS issue_count
        FROM scan_issues
        WHERE scan_id = ?
        GROUP BY issue_type
        """,
        (scan_id,),
    ).fetchall()

    return {
        "scan_id": scan_id,
        "media": [dict(row) for row in media],
        "issues": [dict(row) for row in issues],
    }
