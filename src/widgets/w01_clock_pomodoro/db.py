"""SQLite persistence for Widget 01 (Clock + Pomodoro) tasks and focus sessions."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from core.paths import AppPaths


def default_pomodoro_db_path() -> Path:
    """Return the canonical Pomodoro SQLite database path (~/.local/share/smart-widgets/pomodoro.db)."""
    return AppPaths.user_data_dir() / "pomodoro.db"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today_local_iso() -> str:
    return date.today().isoformat()


@dataclass(frozen=True)
class PomodoroTask:
    """Immutable snapshot of a row in the ``tasks`` table."""

    id: int
    title: str
    completed: bool
    est_cycles: int
    done_cycles: int
    created_at: str
    completed_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "completed": self.completed,
            "est_cycles": self.est_cycles,
            "done_cycles": self.done_cycles,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }


@dataclass(frozen=True)
class PomodoroSession:
    """Immutable snapshot of a row in the ``sessions`` table."""

    id: int
    phase: str
    duration_sec: int
    completed: bool
    task_id: int | None
    started_at: str
    ended_at: str
    session_date: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "phase": self.phase,
            "duration_sec": self.duration_sec,
            "completed": self.completed,
            "task_id": self.task_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "session_date": self.session_date,
        }


class PomodoroDatabase:
    """SQLite repository for Pomodoro tasks and completed work/break sessions."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path: Path = Path(db_path) if db_path is not None else default_pomodoro_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    completed INTEGER NOT NULL DEFAULT 0,
                    est_cycles INTEGER NOT NULL DEFAULT 1,
                    done_cycles INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    completed_at TEXT NULL
                );
                """
            )
            cols = {
                str(r["name"])
                for r in self._conn.execute("PRAGMA table_info(tasks);").fetchall()
            }
            if "completed_at" not in cols:
                self._conn.execute("ALTER TABLE tasks ADD COLUMN completed_at TEXT NULL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phase TEXT NOT NULL,
                    duration_sec INTEGER NOT NULL,
                    completed INTEGER NOT NULL DEFAULT 1,
                    task_id INTEGER NULL,
                    started_at TEXT NOT NULL,
                    ended_at TEXT NOT NULL,
                    session_date TEXT NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE SET NULL
                );
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sessions_date_phase ON sessions(session_date, phase);"
            )

    def close(self) -> None:
        """Close the underlying SQLite connection cleanly."""
        if getattr(self, "_conn", None) is not None:
            self._conn.close()
            self._conn = None  # type: ignore[assignment]

    def __enter__(self) -> "PomodoroDatabase":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> PomodoroTask:
        comp_at = row["completed_at"] if "completed_at" in row.keys() else None
        return PomodoroTask(
            id=int(row["id"]),
            title=str(row["title"]),
            completed=bool(row["completed"]),
            est_cycles=int(row["est_cycles"]),
            done_cycles=int(row["done_cycles"]),
            created_at=str(row["created_at"]),
            completed_at=str(comp_at) if comp_at is not None else None,
        )

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> PomodoroSession:
        return PomodoroSession(
            id=int(row["id"]),
            phase=str(row["phase"]),
            duration_sec=int(row["duration_sec"]),
            completed=bool(row["completed"]),
            task_id=int(row["task_id"]) if row["task_id"] is not None else None,
            started_at=str(row["started_at"]),
            ended_at=str(row["ended_at"]),
            session_date=str(row["session_date"]),
        )

    # ------------------------------------------------------------------
    # Tasks CRUD
    # ------------------------------------------------------------------

    def create_task(
        self,
        title: str,
        est_cycles: int = 1,
        done_cycles: int = 0,
        completed: bool = False,
        created_at: str | None = None,
    ) -> PomodoroTask:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("Task title cannot be empty")
        est = max(1, int(est_cycles))
        done = max(0, int(done_cycles))
        ts = created_at or _utc_now_iso()
        comp_day = _today_local_iso() if completed else None
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO tasks (title, completed, est_cycles, done_cycles, created_at, completed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (clean_title, int(bool(completed)), est, done, ts, comp_day),
            )
            task_id = int(cur.lastrowid)
        task = self.get_task(task_id)
        assert task is not None
        return task

    def get_task(self, task_id: int) -> PomodoroTask | None:
        row = self._conn.execute(
            "SELECT id, title, completed, est_cycles, done_cycles, created_at, completed_at "
            "FROM tasks WHERE id = ?",
            (int(task_id),),
        ).fetchone()
        return self._row_to_task(row) if row is not None else None

    def list_tasks(self, include_completed: bool = True) -> list[PomodoroTask]:
        if include_completed:
            rows = self._conn.execute(
                "SELECT id, title, completed, est_cycles, done_cycles, created_at, completed_at "
                "FROM tasks ORDER BY completed ASC, id ASC"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT id, title, completed, est_cycles, done_cycles, created_at, completed_at "
                "FROM tasks WHERE completed = 0 ORDER BY id ASC"
            ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def update_task(
        self,
        task_id: int,
        *,
        title: str | None = None,
        completed: bool | None = None,
        est_cycles: int | None = None,
        done_cycles: int | None = None,
    ) -> PomodoroTask | None:
        existing = self.get_task(task_id)
        if existing is None:
            return None

        new_title = existing.title if title is None else title.strip()
        if not new_title:
            raise ValueError("Task title cannot be empty")
        new_completed = existing.completed if completed is None else bool(completed)
        new_est = existing.est_cycles if est_cycles is None else max(1, int(est_cycles))
        new_done = existing.done_cycles if done_cycles is None else max(0, int(done_cycles))
        if completed is None:
            new_completed_at = existing.completed_at
        elif new_completed:
            new_completed_at = existing.completed_at or _today_local_iso()
        else:
            new_completed_at = None

        with self._conn:
            self._conn.execute(
                """
                UPDATE tasks
                SET title = ?, completed = ?, est_cycles = ?, done_cycles = ?, completed_at = ?
                WHERE id = ?
                """,
                (new_title, int(new_completed), new_est, new_done, new_completed_at, int(task_id)),
            )
        return self.get_task(task_id)

    def get_daily_completed_tasks_count(self, session_date: str | None = None) -> int:
        day = session_date or _today_local_iso()
        row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM tasks "
            "WHERE completed = 1 AND (completed_at = ? OR (completed_at IS NULL AND substr(created_at, 1, 10) = ?))",
            (day, day),
        ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    def toggle_task_completed(self, task_id: int) -> PomodoroTask | None:
        existing = self.get_task(task_id)
        if existing is None:
            return None
        return self.update_task(task_id, completed=not existing.completed)

    def increment_task_done_cycles(self, task_id: int, delta: int = 1) -> PomodoroTask | None:
        existing = self.get_task(task_id)
        if existing is None:
            return None
        return self.update_task(task_id, done_cycles=max(0, existing.done_cycles + int(delta)))

    def delete_task(self, task_id: int) -> bool:
        with self._conn:
            cur = self._conn.execute("DELETE FROM tasks WHERE id = ?", (int(task_id),))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Sessions / Daily Streak
    # ------------------------------------------------------------------

    def record_session(
        self,
        phase: str,
        duration_sec: int,
        *,
        completed: bool = True,
        task_id: int | None = None,
        started_at: str | None = None,
        ended_at: str | None = None,
        session_date: str | None = None,
    ) -> PomodoroSession:
        now_iso = _utc_now_iso()
        start = started_at or now_iso
        end = ended_at or now_iso
        day = session_date or _today_local_iso()
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO sessions (phase, duration_sec, completed, task_id, started_at, ended_at, session_date)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (str(phase), max(0, int(duration_sec)), int(bool(completed)), task_id, start, end, day),
            )
            sess_id = int(cur.lastrowid)
        row = self._conn.execute(
            "SELECT id, phase, duration_sec, completed, task_id, started_at, ended_at, session_date "
            "FROM sessions WHERE id = ?",
            (sess_id,),
        ).fetchone()
        assert row is not None
        return self._row_to_session(row)

    def list_sessions(self, session_date: str | None = None) -> list[PomodoroSession]:
        if session_date is not None:
            rows = self._conn.execute(
                "SELECT id, phase, duration_sec, completed, task_id, started_at, ended_at, session_date "
                "FROM sessions WHERE session_date = ? ORDER BY id ASC",
                (session_date,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT id, phase, duration_sec, completed, task_id, started_at, ended_at, session_date "
                "FROM sessions ORDER BY id ASC"
            ).fetchall()
        return [self._row_to_session(r) for r in rows]

    def get_daily_focus_count(self, session_date: str | None = None) -> int:
        day = session_date or _today_local_iso()
        row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM sessions "
            "WHERE session_date = ? AND phase = 'FOCUS' AND completed = 1",
            (day,),
        ).fetchone()
        return int(row["cnt"]) if row is not None else 0
