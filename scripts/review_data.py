"""Project files, review records, and text comparison for the local reader."""

import hashlib
import re
import sqlite3
import uuid
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from itertools import accumulate
from pathlib import Path


MANUSCRIPT_TYPES = {".txt", ".md"}
SNAPSHOT_ID = re.compile(r"[0-9a-f]{64}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS versions (
    id TEXT PRIMARY KEY,
    work TEXT NOT NULL,
    name TEXT NOT NULL,
    ref TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    content BLOB NOT NULL,
    captured_at TEXT NOT NULL,
    reviewed_at TEXT
);
CREATE INDEX IF NOT EXISTS versions_work ON versions(work);
CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL REFERENCES versions(id),
    start_pos INTEGER NOT NULL,
    end_pos INTEGER NOT NULL,
    quote TEXT NOT NULL,
    left_context TEXT NOT NULL,
    right_context TEXT NOT NULL,
    body TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'open',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS notes_version ON notes(version_id);
CREATE TABLE IF NOT EXISTS replies (
    note_id TEXT NOT NULL REFERENCES notes(id),
    version_id TEXT NOT NULL REFERENCES versions(id),
    body TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (note_id, version_id)
);
"""


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def work_key(name):
    stem = Path(name).stem
    event = re.match(r"^(V[0-9]+-[A-Z]+)(?=$|[ _])", stem, re.IGNORECASE)
    if event:
        return event[1].upper()
    chapters = re.match(r"^([0-9]+)(?:-([0-9]+))?(?=$|[ _])", stem)
    if chapters:
        first = f"{int(chapters[1]):04d}"
        return f"{first}-{int(chapters[2]):04d}" if chapters[2] else first
    return re.sub(r"(?:[_ -]?v[0-9]+)?(?:_AI草稿)?$", "", stem, flags=re.IGNORECASE)


@dataclass(frozen=True)
class Manuscript:
    ref: str
    name: str
    raw: bytes

    @property
    def work(self):
        return work_key(self.name)

    @property
    def text(self):
        return self.raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")

    @property
    def sha256(self):
        return hashlib.sha256(self.raw).hexdigest()

    @property
    def id(self):
        return hashlib.sha256(self.ref.encode("utf-8") + b"\0" + self.raw).hexdigest()


class Project:
    def __init__(self, path):
        root = Path(path).resolve(strict=True)
        body = root / "正文"
        self.body = body if body.is_dir() and body.resolve() == body else root
        if not any((self.body / name).is_dir() for name in ("缓冲区", "AI代写", "定稿")):
            raise ValueError("请选择含有缓冲区、AI代写或定稿目录的小说项目。")
        self.name = self.body.parent.name if self.body.name == "正文" else root.name
        self.areas = {
            "buffer": self.body / "缓冲区",
            "draft": self.body / "AI代写" / "02_AI草稿",
            "archive": self.body / "AI代写" / "05_归档",
        }
        self.database = self.body / "AI代写" / "03_审校与修改建议" / "审稿页" / "reviews.sqlite3"

    def manuscript(self, ref):
        area, *parts = ref.split("/")
        folder = self.areas.get(area)
        if (
            folder is None or not parts
            or (area != "archive" and len(parts) != 1)
            or any(part in ("", ".", "..") or "\\" in part or ":" in part for part in parts)
        ):
            raise ValueError("请选择审稿页列出的稿件。")
        path = folder.joinpath(*parts)
        if path.suffix.lower() not in MANUSCRIPT_TYPES or path.resolve() != path or not path.is_file():
            raise ValueError("稿件不可读取，请刷新稿件列表。")
        draft = Manuscript(ref, path.name, path.read_bytes())
        try:
            draft.text
        except UnicodeDecodeError as error:
            raise ValueError("请先将稿件保存为 UTF-8。") from error
        return draft

    def _list(self, area, folder):
        if folder.resolve() != folder or not folder.is_dir():
            return []
        root = self.areas[area]
        files = []
        for path in folder.iterdir():
            if path.suffix.lower() in MANUSCRIPT_TYPES and path.resolve() == path and path.is_file():
                files.append({
                    "ref": area + "/" + path.relative_to(root).as_posix(),
                    "name": path.name,
                    "work": work_key(path.name),
                    "stamp": str(path.stat().st_mtime_ns),
                })
        return files

    def buffer_files(self):
        return sorted(self._list("buffer", self.areas["buffer"]), key=lambda f: f["name"])

    def prior_files(self, draft):
        archive = self.areas["archive"]
        folders = [archive / "作者合稿"]
        if archive.is_dir() and archive.resolve() == archive:
            folders.extend(
                p for p in archive.iterdir()
                if p.is_dir() and p != folders[0] and work_key(p.name) == draft.work
            )
        files = self._list("draft", self.areas["draft"])
        for folder in folders:
            files.extend(self._list("archive", folder))
        return sorted(
            (f for f in files if f["work"] == draft.work), key=lambda f: f["name"], reverse=True
        )


class ReviewStore:
    def __init__(self, project):
        self.project = project
        self.path = project.database

    @contextmanager
    def connection(self, write=False):
        if self.path.resolve() != self.path:
            raise ValueError("审阅记录位置必须在本书的审校目录内。")
        if not write and not self.path.is_file():
            yield None
            return
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path)
        else:
            conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        with closing(conn), conn:
            conn.row_factory = sqlite3.Row
            if write:
                conn.execute("PRAGMA foreign_keys = ON")
                conn.executescript(SCHEMA)
            yield conn

    def _capture(self, conn, draft):
        conn.execute(
            """INSERT OR IGNORE INTO versions (id, work, name, ref, sha256, content, captured_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (draft.id, draft.work, draft.name, draft.ref, draft.sha256, draft.raw, timestamp()),
        )

    def snapshot(self, version):
        with self.connection() as conn:
            row = None
            if conn:
                row = conn.execute(
                    "SELECT ref, name, content FROM versions WHERE id = ?", (version,),
                ).fetchone()
        if row is None:
            raise ValueError("这份快照尚未保存，请重新打开稿件。")
        return Manuscript(row["ref"], row["name"], row["content"])

    def history(self, work):
        with self.connection() as conn:
            if conn is None:
                return []
            return [
                dict(row) for row in conn.execute(
                    """SELECT id, name, reviewed_at, sha256,
                              EXISTS (SELECT 1 FROM notes WHERE version_id = versions.id) AS has_notes
                       FROM versions WHERE work = ?
                       ORDER BY reviewed_at IS NULL, reviewed_at DESC, captured_at DESC""",
                    (work,),
                )
            ]

    def notes(self, version_id, reply_target=""):
        """An event groups comparison candidates. Only a single snapshot owns its notes."""
        with self.connection() as conn:
            if conn is None:
                return []
            rows = conn.execute(
                """SELECT n.*, v.name AS original_name, r.body AS reply,
                          r.version_id AS reply_version, target.name AS reply_name
                   FROM notes n JOIN versions v ON v.id = n.version_id
                   LEFT JOIN replies r ON r.rowid = (
                       SELECT rowid FROM replies WHERE note_id = n.id
                       ORDER BY version_id != ?, updated_at DESC LIMIT 1
                   )
                   LEFT JOIN versions target ON target.id = r.version_id
                   WHERE n.version_id = ? ORDER BY n.start_pos, n.rowid""",
                (reply_target, version_id),
            )
            return [dict(row) for row in rows]

    def save_note(self, draft, data):
        body = data.get("body")
        if not isinstance(body, str) or not body.strip():
            raise ValueError("请输入批注。")
        existing = data.get("id")
        with self.connection(write=True) as conn:
            if existing:
                result = conn.execute(
                    "UPDATE notes SET body = ?, updated_at = ? WHERE id = ? AND version_id = ?",
                    (body.strip(), timestamp(), existing, draft.id),
                )
                if not result.rowcount:
                    raise ValueError("找不到这条批注。")
                return existing

            text = draft.text
            start, end = data.get("start"), data.get("end")
            if (
                type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
                or text[start:end] != data.get("quote") or not text[start:end].strip()
            ):
                raise ValueError("划选的位置已失效，请重新选择。")
            self._capture(conn, draft)
            note_id = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO notes (
                       id, version_id, start_pos, end_pos, quote, left_context, right_context, body, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    note_id, draft.id, start, end, text[start:end], text[max(0, start - 36):start],
                    text[end:end + 36], body.strip(), timestamp(),
                ),
            )
            return note_id

    def set_state(self, note_id, state):
        if state not in ("open", "confirmed", "withdrawn"):
            raise ValueError("批注状态无效。")
        with self.connection(write=True) as conn:
            result = conn.execute(
                "UPDATE notes SET state = ?, updated_at = ? WHERE id = ?",
                (state, timestamp(), note_id),
            )
            if not result.rowcount:
                raise ValueError("找不到这条批注。")

    def finish(self, draft, reviewed):
        with self.connection(write=True) as conn:
            self._capture(conn, draft)
            conn.execute(
                "UPDATE versions SET reviewed_at = ? WHERE id = ?",
                (timestamp() if reviewed else None, draft.id),
            )

    def feedback(self, selector=""):
        """Resolve a single live file first, or an explicitly requested saved version."""
        snapshot = selector if SNAPSHOT_ID.fullmatch(selector) else None
        filename = selector if Path(selector).suffix.lower() in MANUSCRIPT_TYPES else None
        work = work_key(selector) if selector and not snapshot else None
        matches = [] if snapshot else self.project.buffer_files()
        if filename:
            matches = [item for item in matches if item["name"] == filename]
        elif work:
            matches = [item for item in matches if item["work"] == work]
        if len(matches) > 1:
            raise ValueError("匹配到多份缓冲稿，请用 --feedback 指定完整文件名。")
        draft = self.project.manuscript(matches[0]["ref"]) if matches else None
        if draft:
            snapshot = draft.id
        with self.connection() as conn:
            active = None if conn is None else conn.execute(
                """SELECT id, work, name, ref, sha256, reviewed_at FROM versions
                   WHERE (:id IS NULL OR id = :id)
                     AND (:name IS NULL OR name = :name)
                     AND (:work IS NULL OR work = :work)
                   ORDER BY captured_at DESC, rowid DESC LIMIT 1""",
                {"id": snapshot, "name": filename, "work": work},
            ).fetchone()
        if active is not None:
            version = dict(active)
        elif draft:
            # Do not fall back to another file or an older copy of the same filename.
            version = {
                "id": draft.id, "work": draft.work, "name": draft.name, "ref": draft.ref,
                "sha256": draft.sha256, "reviewed_at": None,
            }
        else:
            raise ValueError("找不到这份稿件的审阅记录。")
        return {
            "source": "buffer" if draft else "snapshot",
            "version": version,
            "notes": [note for note in self.notes(version["id"]) if note["state"] == "open"],
        }

    def save_replies(self, draft, entries):
        if not isinstance(entries, list) or not entries:
            raise ValueError("改稿说明应为包含 id 和 body 的记录列表。")
        with self.connection(write=True) as conn:
            self._capture(conn, draft)
            seen = set()
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ValueError("每条改稿说明都需要 id 和 body。")
                note_id, body = entry.get("id"), entry.get("body")
                if not isinstance(note_id, str) or not isinstance(body, str) or not body.strip() or note_id in seen:
                    raise ValueError("每条改稿说明需有唯一的批注 id 和非空说明。")
                seen.add(note_id)
                owner = conn.execute(
                    "SELECT v.work FROM notes n JOIN versions v ON v.id = n.version_id WHERE n.id = ?",
                    (note_id,),
                ).fetchone()
                if owner is None or owner["work"] != draft.work:
                    raise ValueError(f"本稿件没有这条批注 {note_id}。")
                conn.execute(
                    """INSERT INTO replies (note_id, version_id, body, updated_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT (note_id, version_id) DO UPDATE
                       SET body = excluded.body, updated_at = excluded.updated_at""",
                    (note_id, draft.id, body.strip(), timestamp()),
                )


def inline_changes(old, new):
    if not old or not new or len(old) * len(new) > 1_500_000:
        return [["delete", old]], [["insert", new]]
    before, after = [], []
    for kind, i, j, k, l in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if i != j:
            before.append(["equal" if kind == "equal" else "delete", old[i:j]])
        if k != l:
            after.append(["equal" if kind == "equal" else "insert", new[k:l]])
    return before, after


def compare(old, new):
    old_lines = old.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    left = [line.strip() for line in old_lines]
    right = [line.strip() for line in new_lines]
    old_pos = list(accumulate(map(len, old_lines), initial=0))
    new_pos = list(accumulate(map(len, new_lines), initial=0))
    changes = SequenceMatcher(None, left, right, autojunk=False).get_opcodes()
    old_counts, new_counts = Counter(left), Counter(right)
    exact_moves = {
        line for line, count in old_counts.items() if len(line) >= 8 and count == new_counts[line] == 1
    }
    for kind, i, j, k, l in changes:
        if kind == "equal":
            exact_moves.difference_update(left[i:j])
    blocks = []
    reused = 0
    for kind, i, j, k, l in changes:
        before, after = old[old_pos[i]:old_pos[j]], new[new_pos[k]:new_pos[l]]
        if kind == "equal" and before == after:
            reused += sum(not c.isspace() for c in after)
            continue
        if kind == "equal":
            kind = "format"
            reused += sum(not c.isspace() for c in after)
        moves = exact_moves.intersection(left[i:j] + right[k:l])
        old_parts, new_parts = inline_changes(before, after)
        nearby = [row.strip() for row in new_lines[max(0, k - 3):k] if row.strip()][-1:]
        after_context = [row.strip() for row in new_lines[l:l + 3] if row.strip()][:1]
        blocks.append({
            "kind": kind,
            "old_range": [old_pos[i], old_pos[j]],
            "new_range": [new_pos[k], new_pos[l]],
            "old_line": i + 1,
            "new_line": k + 1,
            "moved": len(moves),
            "before": old_parts,
            "after": new_parts,
            "previous": nearby[0] if nearby else "",
            "next": after_context[0] if after_context else "",
        })
    return {"blocks": blocks, "reused": reused, "total": sum(not c.isspace() for c in new)}
