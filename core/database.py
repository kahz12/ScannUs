"""
core/database.py — SQLite DAO for ScannUs investigation cases.

Persists named cases and exposes CRUD helpers. save_case() returns a conflict
signal when a case name already exists, so callers can offer an "overwrite?"
prompt rather than failing silently; update_case() performs that overwrite and
delete_case() removes a case by name.

Cases hold personal data, so the database file is readable by its owner only.
"""

import sqlite3
import os
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator
from cli.ui import console, THEME
from core.config import DIR_CASES, DIR_VISION


class DBManager:
    """
    Data Access Object mapped to a local SQLite instance.
    Manages serialisation and hydration of investigation case sessions.
    """

    def __init__(self, db_path: str = os.path.join(DIR_CASES, "cases.db")):
        self.db_path = db_path
        self._initialize_db()

    # ------------------------------------------------------------------
    # Schema bootstrap
    # ------------------------------------------------------------------

    def _initialize_db(self) -> None:
        """Creates tables if they do not already exist (idempotent)."""
        try:
            with self._connect() as conn:
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS cases (
                        id         INTEGER PRIMARY KEY AUTOINCREMENT,
                        name       TEXT UNIQUE NOT NULL,
                        query_data TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );

                    CREATE TABLE IF NOT EXISTS results (
                        id        INTEGER PRIMARY KEY AUTOINCREMENT,
                        case_id   INTEGER,
                        result_id INTEGER,
                        title     TEXT,
                        description TEXT,
                        link      TEXT,
                        FOREIGN KEY (case_id) REFERENCES cases (id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_results_case_result
                        ON results(case_id, result_id);

                    CREATE TABLE IF NOT EXISTS evidence (
                        id             INTEGER PRIMARY KEY AUTOINCREMENT,
                        case_id        INTEGER NOT NULL,
                        category       TEXT NOT NULL,
                        value          TEXT NOT NULL,
                        confidence     TEXT,
                        source         TEXT NOT NULL DEFAULT '',
                        tool           TEXT,
                        found_at       TEXT,
                        content_sha256 TEXT,
                        UNIQUE (case_id, category, value, source),
                        FOREIGN KEY (case_id) REFERENCES cases (id) ON DELETE CASCADE
                    );
                """)
                # Databases created before these columns existed gain them here.
                columns = {row[1] for row in conn.execute("PRAGMA table_info(cases)")}
                if "investigation" not in columns:
                    conn.execute("ALTER TABLE cases ADD COLUMN investigation TEXT")
                if "identity_graph" not in columns:
                    conn.execute("ALTER TABLE cases ADD COLUMN identity_graph TEXT")
            os.chmod(self.db_path, 0o600)
        except Exception as e:
            console.print(f"  [{THEME['ERROR']}]✘[/]  DB init error: {e}")

    # ------------------------------------------------------------------
    # Connection helper
    # ------------------------------------------------------------------

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Write operations
    # ------------------------------------------------------------------

    def save_case(self, name: str, current_case: dict) -> tuple[bool, str, bool]:
        """
        Persists a case to the database.

        Returns:
            (success, message, name_conflict)
            - name_conflict is True when the name already exists, so the
              caller can offer an 'overwrite?' prompt.
        """
        query_data = json.dumps(current_case.get("search_params", {}), ensure_ascii=False)
        investigation = self._dump_investigation(current_case)
        identity_graph = self._dump_identity_graph(current_case)
        results = current_case.get("results", [])
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")

        try:
            with self._connect() as conn:
                try:
                    cursor = conn.execute(
                        "INSERT INTO cases (name, query_data, investigation, identity_graph, "
                        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (name, query_data, investigation, identity_graph, now, now),
                    )
                    case_id = cursor.lastrowid
                except sqlite3.IntegrityError:
                    # UNIQUE constraint → duplicate name
                    return False, f"A case named '{name}' already exists.", True

                self._insert_results(conn, case_id, results)
                self._insert_evidence(conn, case_id, current_case.get("evidence", []))
                return True, f"Case '{name}' saved successfully.", False

        except Exception as e:
            return False, f"Error saving case: {e}", False

    def update_case(self, name: str, current_case: dict) -> tuple[bool, str]:
        """
        Overwrites an existing case (by name) with new data.
        All previous results for the case are deleted before re-inserting.

        Returns:
            (success, message)
        """
        query_data = json.dumps(current_case.get("search_params", {}), ensure_ascii=False)
        investigation = self._dump_investigation(current_case)
        identity_graph = self._dump_identity_graph(current_case)
        results = current_case.get("results", [])

        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT id FROM cases WHERE name = ?", (name,)
                ).fetchone()

                if not row:
                    return False, f"No case named '{name}' found."

                case_id = row[0]
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")

                conn.execute(
                    "UPDATE cases SET query_data = ?, investigation = ?, identity_graph = ?, "
                    "updated_at = ? WHERE id = ?",
                    (query_data, investigation, identity_graph, now, case_id),
                )
                conn.execute("DELETE FROM results WHERE case_id = ?", (case_id,))
                conn.execute("DELETE FROM evidence WHERE case_id = ?", (case_id,))
                self._insert_results(conn, case_id, results)
                self._insert_evidence(conn, case_id, current_case.get("evidence", []))

            return True, f"Case '{name}' updated successfully."

        except Exception as e:
            return False, f"Error updating case: {e}"

    def delete_case(self, name: str) -> tuple[bool, str]:
        """
        Deletes a case (and all its results via CASCADE) from the database.

        Returns:
            (success, message)
        """
        try:
            with self._connect() as conn:
                cursor = conn.execute(
                    "DELETE FROM cases WHERE name = ?", (name,)
                )
                if cursor.rowcount == 0:
                    return False, f"No case named '{name}' found."
            return True, f"Case '{name}' deleted."
        except Exception as e:
            return False, f"Error deleting case: {e}"

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    def get_all_cases(self) -> list[tuple]:
        """Returns all cases as (id, name, created_at) tuples, newest first."""
        try:
            with self._connect() as conn:
                return conn.execute(
                    "SELECT id, name, created_at FROM cases ORDER BY created_at DESC"
                ).fetchall()
        except Exception as e:
            console.print(f"  [{THEME['ERROR']}]✘[/]  Error fetching cases: {e}")
            return []

    def get_case_by_name(self, name: str) -> dict | None:
        """
        Deep-fetches a saved case by its unique name, or returns None if absent.
        """
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT id FROM cases WHERE name = ?", (name,)
                ).fetchone()
            if not row:
                return None
            return self.get_case_by_id(row[0])
        except Exception as e:
            console.print(f"  [{THEME['ERROR']}]✘[/]  Error loading case: {e}")
            return None

    def get_case_by_id(self, case_id: int) -> dict | None:
        """
        Deep-fetches a case by ID, joining root metadata with its result nodes
        and evidence.

        Returns:
            dict with keys 'name', 'search_params', 'results', 'evidence' and
            'investigation', or None on failure.
        """
        try:
            with self._connect() as conn:
                conn.row_factory = sqlite3.Row

                case_row = conn.execute(
                    "SELECT name, query_data, investigation, identity_graph FROM cases WHERE id = ?",
                    (case_id,),
                ).fetchone()

                if not case_row:
                    return None

                result_rows = conn.execute(
                    "SELECT result_id, title, description, link "
                    "FROM results WHERE case_id = ? ORDER BY result_id ASC",
                    (case_id,),
                ).fetchall()

                evidence_rows = conn.execute(
                    "SELECT category, value, confidence, source, tool, found_at, content_sha256 "
                    "FROM evidence WHERE case_id = ? ORDER BY id ASC",
                    (case_id,),
                ).fetchall()

            search_params = json.loads(case_row["query_data"]) if case_row["query_data"] else {}
            results = [
                {
                    "id":          row["result_id"],
                    "title":       row["title"],
                    "description": row["description"],
                    "link":        row["link"],
                }
                for row in result_rows
            ]

            investigation = case_row["investigation"]
            identity_graph = case_row["identity_graph"]
            return {
                "name":           case_row["name"],
                "search_params":  search_params,
                "results":        results,
                "evidence":       [dict(row) for row in evidence_rows],
                "investigation":  json.loads(investigation) if investigation else None,
                "identity_graph": json.loads(identity_graph) if identity_graph else None,
            }

        except Exception as e:
            console.print(f"  [{THEME['ERROR']}]✘[/]  Error loading case: {e}")
            return None

    def find_cross_case_matches(
        self,
        selectors: dict[str, list[str]],
        *,
        exclude_case: str | None = None,
    ) -> list[dict]:
        """
        On-demand lookup across previously saved cases for overlapping handles,
        emails, domains, phones, wallets or avatar SHA-256 hashes.
        """
        targets: dict[str, set[str]] = {
            "username": {v.lower() for v in selectors.get("usernames") or [] if v},
            "email":    {v.lower() for v in selectors.get("emails") or [] if v},
            "domain":   {v.lower() for v in selectors.get("domains") or [] if v},
            "phone":    {v.lower() for v in selectors.get("phones") or [] if v},
            "wallet":   {v.lower() for v in selectors.get("wallets") or [] if v},
            "avatar":   {v.lower() for v in selectors.get("avatars") or [] if v},
        }
        if not any(targets.values()):
            return []

        cat_to_kind = {
            "username": "username", "usernames": "username",
            "email": "email", "emails": "email",
            "domain": "domain",
            "phone": "phone", "phones": "phone",
            "btc_addresses": "wallet", "eth_addresses": "wallet", "wallet": "wallet",
        }
        matches: list[dict] = []
        seen: set[tuple[str, str, str]] = set()

        def record(case_name: str, kind: str, value: str) -> None:
            key = (case_name, kind, value.lower())
            if key not in seen:
                seen.add(key)
                matches.append({"case_name": case_name, "kind": kind, "value": value})

        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT c.name, e.category, e.value "
                    "FROM evidence e JOIN cases c ON c.id = e.case_id"
                ).fetchall()
                for case_name, category, value in rows:
                    if exclude_case and case_name == exclude_case:
                        continue
                    kind = cat_to_kind.get((category or "").lower())
                    if kind and (value or "").lower() in targets.get(kind, set()):
                        record(case_name, kind, value)

                graph_rows = conn.execute(
                    "SELECT name, identity_graph FROM cases WHERE identity_graph IS NOT NULL"
                ).fetchall()
                for case_name, raw_graph in graph_rows:
                    if exclude_case and case_name == exclude_case:
                        continue
                    try:
                        data = json.loads(raw_graph)
                    except ValueError:
                        continue
                    for node in data.get("nodes") or []:
                        kind = (node.get("kind") or "").lower()
                        val = (
                            (node.get("meta") or {}).get("sha256")
                            if kind == "avatar"
                            else node.get("value")
                        ) or ""
                        if kind in targets and val.lower() in targets[kind]:
                            record(case_name, kind, val)
        except Exception as e:
            console.print(f"  [{THEME['ERROR']}]✘[/]  Error checking cross-case matches: {e}")

        # Enrich cross-case correlation with visual intelligence DB if present
        vision_db = os.path.join(DIR_VISION, "vision.db")
        avatar_shas = list(targets.get("avatar") or ())
        avatar_pdqs = [v for v in (selectors.get("avatar_pdqs") or []) if v]
        face_embs = list(selectors.get("face_embeddings") or ())
        if (avatar_shas or avatar_pdqs or face_embs) and os.path.isfile(vision_db):
            try:
                from analysis.vision.store import VisionStore
                vstore = VisionStore(vision_db)
                vhits = vstore.find_cross_case_visual_matches(
                    sha256s=avatar_shas,
                    pdq_hexes=avatar_pdqs,
                    face_embeddings=face_embs,
                    exclude_case=exclude_case or "",
                )
                for vh in vhits:
                    record(vh["case_name"], vh["kind"], vh["value"])
            except Exception as e:
                console.print(f"  [{THEME['ERROR']}]✘[/]  Vision cross-case lookup failed: {e}")
        return matches

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _dump_investigation(current_case: dict) -> str | None:
        investigation = current_case.get("investigation")
        return json.dumps(investigation, ensure_ascii=False) if investigation else None

    @staticmethod
    def _dump_identity_graph(current_case: dict) -> str | None:
        graph = current_case.get("identity_graph")
        return json.dumps(graph, ensure_ascii=False) if graph else None

    def _insert_evidence(self, conn: sqlite3.Connection,
                         case_id: int, evidence: list) -> None:
        """Batch-inserts evidence rows, keeping one row per value and source."""
        conn.executemany(
            "INSERT OR IGNORE INTO evidence "
            "(case_id, category, value, confidence, source, tool, found_at, content_sha256) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (case_id, e["category"], e["value"], e.get("confidence", ""),
                 e.get("source", ""), e.get("tool", ""), e.get("found_at", ""),
                 e.get("content_sha256", ""))
                for e in evidence
            ],
        )

    def _insert_results(self, conn: sqlite3.Connection,
                        case_id: int, results: list) -> None:
        """Batch-inserts result rows into the results table."""
        conn.executemany(
            "INSERT INTO results (case_id, result_id, title, description, link) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (case_id, r.get("id"), r.get("title"),
                 r.get("description"), r.get("link"))
                for r in results
            ],
        )
