"""Build and query a compact, read-only JMdict-derived SQLite dictionary."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
import tarfile
import tempfile
from pathlib import Path
from typing import Any


class DictionaryBuildError(ValueError):
    """Raised when a JMdict source file cannot be converted safely."""


_SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA user_version = 1;

CREATE TABLE dictionary_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE lexical_forms (
    form TEXT NOT NULL,
    reading TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    common INTEGER NOT NULL DEFAULT 0,
    pos_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (form, reading, entry_id)
);
CREATE INDEX idx_lexical_forms_form ON lexical_forms(form);
CREATE INDEX idx_lexical_forms_reading ON lexical_forms(reading);
CREATE INDEX idx_lexical_forms_entry_id ON lexical_forms(entry_id);

CREATE TABLE dictionary_glosses (
    entry_id TEXT NOT NULL,
    language TEXT NOT NULL,
    gloss TEXT NOT NULL,
    PRIMARY KEY (entry_id, language, gloss)
);
CREATE INDEX idx_dictionary_glosses_language ON dictionary_glosses(language, gloss);
"""


def _insert_word(connection: sqlite3.Connection, word: dict[str, Any]) -> tuple[int, int]:
    entry_id = str(word.get("id", "")).strip()
    if not entry_id:
        raise DictionaryBuildError("JMdict word has no entry id")

    kanji_forms = word.get("kanji", [])
    kana_forms = word.get("kana", [])
    senses = word.get("sense", [])
    if not isinstance(kanji_forms, list) or not isinstance(kana_forms, list):
        raise DictionaryBuildError(f"JMdict entry {entry_id} has invalid forms")

    pos_tags = sorted(
        {
            str(tag)
            for sense in senses
            for tag in sense.get("partOfSpeech", [])
            if isinstance(tag, str)
        }
    )
    kanji_texts = [str(item["text"]) for item in kanji_forms if item.get("text")]
    lexical_rows: set[tuple[str, str, int, str]] = set()

    for kana in kana_forms:
        reading = str(kana.get("text", "")).strip()
        if not reading:
            continue
        applies = kana.get("appliesToKanji", ["*"])
        allowed_kanji = (
            kanji_texts if "*" in applies else [form for form in kanji_texts if form in applies]
        )
        forms = allowed_kanji or [reading]
        for form in forms:
            lexical_rows.add(
                (
                    form,
                    reading,
                    int(bool(kana.get("common"))),
                    json.dumps(pos_tags, ensure_ascii=False),
                )
            )
        # A kana spelling is also a searchable form even when kanji spellings exist.
        lexical_rows.add(
            (
                reading,
                reading,
                int(bool(kana.get("common"))),
                json.dumps(pos_tags, ensure_ascii=False),
            )
        )

    connection.executemany(
        """INSERT OR IGNORE INTO lexical_forms(form, reading, entry_id, common, pos_json)
           VALUES (?, ?, ?, ?, ?)""",
        [(form, reading, entry_id, common, pos) for form, reading, common, pos in lexical_rows],
    )

    gloss_rows = {
        (entry_id, str(gloss.get("lang", "")), str(gloss.get("text", "")))
        for sense in senses
        for gloss in sense.get("gloss", [])
        if gloss.get("lang") == "eng" and gloss.get("text")
    }
    connection.executemany(
        "INSERT OR IGNORE INTO dictionary_glosses(entry_id, language, gloss) VALUES (?, ?, ?)",
        sorted(gloss_rows),
    )
    return len(lexical_rows), len(gloss_rows)


def build_dictionary(source: str | Path, destination: str | Path) -> dict[str, Any]:
    """Build an atomic SQLite dictionary from jmdict-simplified JSON export."""
    source_path = Path(source).expanduser().resolve()
    output_path = Path(destination).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    if source_path == output_path:
        raise DictionaryBuildError("Source and destination paths must be different")

    source_digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
    manifest_path = source_path.with_suffix(source_path.suffix + ".manifest.json")
    source_manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        with manifest_path.open(encoding="utf-8") as manifest_file:
            source_manifest = json.load(manifest_file)

    if source_path.name.endswith((".tgz", ".tar.gz")):
        with tarfile.open(source_path, "r:gz") as archive:
            json_members = [
                member for member in archive.getmembers() if member.name.endswith(".json")
            ]
            if len(json_members) != 1:
                raise DictionaryBuildError(
                    "Expected exactly one JSON file in the jmdict-simplified archive"
                )
            source_file = archive.extractfile(json_members[0])
            if source_file is None:
                raise DictionaryBuildError("Could not read the JSON file from the source archive")
            with source_file:
                data = json.load(source_file)
    else:
        with source_path.open(encoding="utf-8") as source_file:
            data = json.load(source_file)
    if not isinstance(data, dict) or not isinstance(data.get("words"), list):
        raise DictionaryBuildError("Expected jmdict-simplified JSON with a 'words' array")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    directory_fd = os.open(output_path.parent, os.O_RDONLY)
    try:
        fcntl.flock(directory_fd, fcntl.LOCK_EX)
        prefix = f".{output_path.name}."
        for abandoned in output_path.parent.glob(f"{prefix}*.tmp"):
            abandoned.unlink(missing_ok=True)
            for suffix in ("-journal", "-wal", "-shm"):
                Path(f"{abandoned}{suffix}").unlink(missing_ok=True)

        handle = tempfile.NamedTemporaryFile(
            prefix=prefix, suffix=".tmp", dir=output_path.parent, delete=False
        )
        temp_path = Path(handle.name)
        handle.close()
        connection: sqlite3.Connection | None = None
        form_count = 0
        gloss_count = 0
        try:
            connection = sqlite3.connect(temp_path)
            connection.executescript(_SCHEMA)
            metadata = {
                "source": "JMdict / EDRDG via jmdict-simplified JSON export",
                "source_version": str(data.get("version", "unknown")),
                "source_release": str(
                    source_manifest.get("tag_name", data.get("version", "unknown"))
                ),
                "dictionary_date": str(data.get("dictDate", "unknown")),
                "source_file": source_path.name,
                "source_sha256": source_digest,
                "source_url": str(source_manifest.get("source_url", "")),
                "source_languages_available": json.dumps(
                    data.get("languages", []), ensure_ascii=False
                ),
                "source_languages_included": json.dumps(["eng"], ensure_ascii=False),
                "entry_count": str(len(data["words"])),
            }
            connection.executemany(
                "INSERT INTO dictionary_meta(key, value) VALUES (?, ?)", sorted(metadata.items())
            )
            for index, word in enumerate(data["words"], start=1):
                forms, glosses = _insert_word(connection, word)
                form_count += forms
                gloss_count += glosses
                if index % 5000 == 0:
                    connection.commit()
            connection.commit()
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise DictionaryBuildError(f"SQLite integrity check failed: {integrity}")
            foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
            if foreign_key_errors:
                raise DictionaryBuildError(
                    f"SQLite foreign-key check failed before publication: {foreign_key_errors[:5]}"
                )
            connection.close()
            connection = None
            with temp_path.open("rb") as artifact:
                os.fsync(artifact.fileno())
            os.replace(temp_path, output_path)
            directory_descriptor = os.open(output_path.parent, os.O_RDONLY)
            try:
                try:
                    os.fsync(directory_descriptor)
                except OSError as exc:
                    raise DictionaryBuildError(
                        "Dictionary database was published, but syncing its parent directory "
                        f"failed; durability after sudden power loss is uncertain: {exc}"
                    ) from exc
            finally:
                os.close(directory_descriptor)
        except BaseException:
            if connection is not None:
                connection.rollback()
                connection.close()
            temp_path.unlink(missing_ok=True)
            for suffix in ("-journal", "-wal", "-shm"):
                Path(f"{temp_path}{suffix}").unlink(missing_ok=True)
            raise
    finally:
        try:
            fcntl.flock(directory_fd, fcntl.LOCK_UN)
        finally:
            os.close(directory_fd)

    return {
        "destination": output_path,
        "entries": len(data["words"]),
        "lexical_forms": form_count,
        "glosses": gloss_count,
        "dictionary_date": metadata["dictionary_date"],
        "source_version": metadata["source_version"],
        "source_release": metadata["source_release"],
        "source_sha256": metadata["source_sha256"],
    }


class DictionaryRepository:
    """Read-only dictionary lookup API used by the Japanese validator."""

    def __init__(self, path: str | Path) -> None:
        database_path = Path(path).expanduser().resolve()
        if not database_path.is_file():
            raise FileNotFoundError(database_path)
        self.connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA query_only = ON")
        self._contains_cache: dict[str, bool] = {}
        self._readings_cache: dict[str, set[str]] = {}
        self._common_readings_cache: dict[str, set[str]] = {}
        self._forms_cache: dict[str, set[str]] = {}
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version != 1:
            self.connection.close()
            raise RuntimeError(f"Unsupported dictionary schema version: {version}")

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> DictionaryRepository:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def readings_for(self, form: str) -> set[str]:
        cached = self._readings_cache.get(form)
        if cached is not None:
            return set(cached)
        rows = self.connection.execute(
            "SELECT DISTINCT reading FROM lexical_forms WHERE form = ?", (form,)
        ).fetchall()
        result = {row["reading"] for row in rows}
        self._readings_cache[form] = result
        return set(result)

    def common_readings_for(self, form: str) -> set[str]:
        """Return JMdict readings marked common, without discarding rare variants."""
        cached = self._common_readings_cache.get(form)
        if cached is not None:
            return set(cached)
        rows = self.connection.execute(
            "SELECT DISTINCT reading FROM lexical_forms WHERE form = ? AND common = 1",
            (form,),
        ).fetchall()
        result = {row["reading"] for row in rows}
        self._common_readings_cache[form] = result
        return set(result)

    def entry_ids_for(self, form: str) -> set[str]:
        """Return exact JMdict entry IDs for a written or kana form."""
        rows = self.connection.execute(
            "SELECT DISTINCT entry_id FROM lexical_forms WHERE form = ?", (form,)
        ).fetchall()
        return {row["entry_id"] for row in rows}

    def contains(self, form: str) -> bool:
        cached = self._contains_cache.get(form)
        if cached is not None:
            return cached
        result = (
            self.connection.execute(
                "SELECT 1 FROM lexical_forms WHERE form = ? LIMIT 1", (form,)
            ).fetchone()
            is not None
        )
        self._contains_cache[form] = result
        return result

    def forms_for(self, form: str) -> set[str]:
        """Return all written/reading forms belonging to the same JMdict entry."""
        cached = self._forms_cache.get(form)
        if cached is not None:
            return set(cached)
        rows = self.connection.execute(
            """SELECT DISTINCT related.form FROM lexical_forms AS source
               JOIN lexical_forms AS related ON related.entry_id = source.entry_id
               WHERE source.form = ?""",
            (form,),
        ).fetchall()
        result = {row["form"] for row in rows}
        self._forms_cache[form] = result
        return set(result)

    def glosses_for(self, form: str, language: str = "eng") -> list[str]:
        rows = self.connection.execute(
            """SELECT DISTINCT g.gloss FROM lexical_forms AS f
               JOIN dictionary_glosses AS g ON g.entry_id = f.entry_id
               WHERE f.form = ? AND g.language = ? ORDER BY g.gloss""",
            (form, language),
        ).fetchall()
        return [row["gloss"] for row in rows]

    def entry_has_form(self, entry_id: str, form: str, reading: str) -> bool:
        """Check that a specific JMdict entry contains this exact spelling/reading pair."""
        return (
            self.connection.execute(
                """SELECT 1 FROM lexical_forms
                   WHERE entry_id = ? AND form = ? AND reading = ? LIMIT 1""",
                (entry_id, form, reading),
            ).fetchone()
            is not None
        )

    def entry_glosses(self, entry_id: str, language: str = "eng") -> list[str]:
        """Return glosses for one exact dictionary entry, without homonym aggregation."""
        rows = self.connection.execute(
            """SELECT gloss FROM dictionary_glosses
               WHERE entry_id = ? AND language = ? ORDER BY gloss""",
            (entry_id, language),
        ).fetchall()
        return [row["gloss"] for row in rows]

    def metadata(self) -> dict[str, str]:
        return {
            row["key"]: row["value"]
            for row in self.connection.execute("SELECT key, value FROM dictionary_meta")
        }
