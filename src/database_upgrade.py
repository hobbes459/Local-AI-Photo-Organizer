"""Backward-compatible database upgrades for successive archive passes."""

import re


def allow_multiple_destinations(connection, table):
    """Remove the legacy unique-destination constraint safely."""

    if table not in (
        "migration_sessions",
        "archive_workflow_jobs",
    ):
        raise ValueError("Unsupported upgrade table")

    unique_destination = False

    for index in connection.execute(
        f'PRAGMA index_list("{table}")'
    ):

        if not index[2]:
            continue

        name = index[1].replace('"', '""')

        columns = [
            row[2]
            for row in connection.execute(
                f'PRAGMA index_info("{name}")'
            )
        ]

        if columns == ["destination"]:
            unique_destination = True

    if not unique_destination:
        return

    def quoted(value):
        return '"' + value.replace('"', '""') + '"'

    connection.execute("BEGIN IMMEDIATE")

    try:

        schema = connection.execute(
            """
            SELECT sql FROM sqlite_master
            WHERE type = 'table' AND name = ?
            """,
            (table,),
        ).fetchone()[0]

        revised, count = re.subn(
            r"(?im)(^\s*destination\s+TEXT\s+NOT\s+NULL"
            r"\s+COLLATE\s+NOCASE)\s+UNIQUE\b",
            r"\1",
            schema,
        )

        if count != 1:
            raise RuntimeError(
                "Unexpected legacy table structure"
            )

        # Do not rebuild tables referenced by foreign keys.
        tables = connection.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table'
            AND name NOT LIKE 'sqlite_%'
            """
        ).fetchall()

        for row in tables:

            for foreign_key in connection.execute(
                f"PRAGMA foreign_key_list({quoted(row[0])})"
            ):

                if foreign_key[2].casefold() == table.casefold():

                    raise RuntimeError(
                        "Unexpected foreign-key dependency"
                    )

        if connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'trigger' AND tbl_name = ?
            """,
            (table,),
        ).fetchone():

            raise RuntimeError("Unexpected database trigger")

        indexes = [
            row[0]
            for row in connection.execute(
                """
                SELECT sql FROM sqlite_master
                WHERE type = 'index'
                AND tbl_name = ?
                AND sql IS NOT NULL
                """,
                (table,),
            )
        ]

        columns = [
            row[1]
            for row in connection.execute(
                f'PRAGMA table_info("{table}")'
            )
        ]

        names = ", ".join(
            quoted(name) for name in columns
        )

        replacement = table + "_upgrade"

        definition = (
            f'CREATE TABLE "{replacement}" '
            + revised[revised.index("("):]
        )

        connection.execute(definition)

        connection.execute(
            f"""
            INSERT INTO "{replacement}" ({names})
            SELECT {names} FROM "{table}"
            """
        )

        original_count = connection.execute(
            f'SELECT COUNT(*) FROM "{table}"'
        ).fetchone()[0]

        copied_count = connection.execute(
            f'SELECT COUNT(*) FROM "{replacement}"'
        ).fetchone()[0]

        if original_count != copied_count:
            raise RuntimeError("Database upgrade count mismatch")

        connection.execute(f'DROP TABLE "{table}"')

        connection.execute(
            f'ALTER TABLE "{replacement}" RENAME TO "{table}"'
        )

        for index_sql in indexes:
            connection.execute(index_sql)

        connection.commit()

    except BaseException:

        connection.rollback()
        raise
