"""Command-line interface for the local Japanese tutor."""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from japanese_sensei.backup import create_learner_backup, restore_learner_backup
from japanese_sensei.content_builder import load_content, machine_content_hash
from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.database import Database
from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import MEMORY_CATEGORIES, LearnerStore
from japanese_sensei.lesson_engine import ContentCurriculumEngine
from japanese_sensei.lesson_runner import LessonExit, LessonRunner
from japanese_sensei.model_gateway import ModelGateway, OllamaChatClient
from japanese_sensei.paths import default_data_dir
from japanese_sensei.teacher.personas import AXES, compile_character, load_characters
from japanese_sensei.teacher.talk import load_persona, run_talk


def _validate_database_paths(*named_paths: tuple[str, Path]) -> None:
    """Prevent a caller from opening one SQLite file as two different resources."""
    resolved: list[tuple[str, Path]] = []
    for label, raw_path in named_paths:
        path = raw_path.expanduser().resolve()
        for other_label, other_path in resolved:
            same_path = path == other_path
            if not same_path and path.exists() and other_path.exists():
                same_path = path.samefile(other_path)
            if same_path:
                raise ValueError(
                    f"Базы {label} и {other_label} должны быть разными файлами: {path}"
                )
        resolved.append((label, path))


def _lesson_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--content-db",
        type=Path,
        default=default_data_dir() / "content.sqlite",
        help="путь к read-only базе учебного контента",
    )
    parser.add_argument(
        "--learner-db",
        type=Path,
        default=default_data_dir() / "learner.sqlite",
        help="путь к отдельной базе прогресса ученика",
    )
    parser.add_argument(
        "--level",
        default=None,
        help="уровень курса; по умолчанию берётся из профиля (A0, если профиль не задан)",
    )
    parser.add_argument(
        "--new-units",
        type=int,
        choices=(1, 2, 3),
        default=1,
        help="максимум новых единиц за урок (1–3; по умолчанию: 1)",
    )
    parser.add_argument(
        "--exercises",
        type=int,
        choices=(4, 5, 6),
        default=4,
        help="максимум упражнений новой практики, без разминки (4–6; по умолчанию: 4)",
    )
    parser.add_argument(
        "--preview-drafts",
        action="store_true",
        help="разрешить интерактивный просмотр непроверенных черновиков",
    )
    parser.add_argument(
        "--model",
        help="необязательная модель Ollama; выбор по benchmark ещё не утверждён",
    )
    parser.add_argument(
        "--dictionary-db",
        type=Path,
        default=default_data_dir() / "dictionaries/jmdict.sqlite",
        help="локальная база JMdict для проверки ответов модели",
    )
    parser.add_argument(
        "--ollama-url",
        default="http://127.0.0.1:11434",
        help="адрес локального Ollama API",
    )


def _backup_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--learner-db",
        type=Path,
        default=default_data_dir() / "learner.sqlite",
        help="путь к базе прогресса ученика",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=default_data_dir() / "backups",
        help="каталог резервных копий (по умолчанию: data/backups)",
    )
    parser.add_argument(
        "--keep-days",
        type=int,
        default=30,
        help="сколько дней хранить резервные копии (по умолчанию: 30)",
    )


def _restore_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--from", dest="source", type=Path, required=True)
    parser.add_argument(
        "--learner-db",
        type=Path,
        default=default_data_dir() / "learner.sqlite",
        help="путь к восстанавливаемой базе ученика",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=default_data_dir() / "backups",
        help="каталог для обязательной копии текущей базы перед восстановлением",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        required=True,
        help="подтвердить замену базы после создания защитной копии",
    )


def _profile_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="profile_action", required=True)
    show = actions.add_parser("show", help="показать профиль ученика")
    show.add_argument("--learner-db", type=Path, default=default_data_dir() / "learner.sqlite")
    update = actions.add_parser("set", help="создать или обновить профиль ученика")
    update.add_argument("--learner-db", type=Path, default=default_data_dir() / "learner.sqlite")
    update.add_argument("--name", dest="display_name")
    update.add_argument("--native-language")
    update.add_argument("--target-language")
    update.add_argument("--level", choices=sorted({"A0", "A1", "A2", "B1", "N5", "N4", "N3", "N2"}))
    update.add_argument("--goal", dest="long_term_goal")
    update.add_argument(
        "--preferences-json",
        help='объект предпочтений в JSON, например \'{"lesson_length":"short"}\'',
    )


def _note_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="note_action", required=True)
    add = actions.add_parser("add", help="сохранить заметку для учителя")
    add.add_argument("--learner-db", type=Path, default=default_data_dir() / "learner.sqlite")
    add.add_argument("--category", required=True, choices=sorted(MEMORY_CATEGORIES))
    add.add_argument("--title", required=True)
    add.add_argument("--content", required=True)
    add.add_argument("--importance", type=int, choices=range(1, 6), default=3)
    add.add_argument("--tag", action="append", default=[])

    list_notes = actions.add_parser("list", help="показать активные заметки")
    list_notes.add_argument(
        "--learner-db", type=Path, default=default_data_dir() / "learner.sqlite"
    )
    list_notes.add_argument("--limit", type=int, default=5)
    list_notes.add_argument("--category", choices=sorted(MEMORY_CATEGORIES))

    search = actions.add_parser("search", help="найти заметки по тексту")
    search.add_argument("--learner-db", type=Path, default=default_data_dir() / "learner.sqlite")
    search.add_argument("--query", required=True)
    search.add_argument("--limit", type=int, default=5)


def _persona_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="persona_action", required=True)
    list_parser = actions.add_parser("list", help="показать доступные характеры")
    list_parser.add_argument(
        "--learner-db", type=Path, default=default_data_dir() / "learner.sqlite"
    )
    show = actions.add_parser("show", help="показать настройки характера")
    show.add_argument("id", nargs="?")
    show.add_argument("--learner-db", type=Path, default=default_data_dir() / "learner.sqlite")
    set_parser = actions.add_parser("set", help="выбрать характер")
    set_parser.add_argument("id")
    set_parser.add_argument(
        "--learner-db", type=Path, default=default_data_dir() / "learner.sqlite"
    )
    tune = actions.add_parser("tune", help="изменить одну ось характера: axis=0..4")
    tune.add_argument("assignment")
    tune.add_argument("--learner-db", type=Path, default=default_data_dir() / "learner.sqlite")


def _error_review_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--content-db",
        type=Path,
        default=default_data_dir() / "content.sqlite",
        help="путь к read-only базе учебного контента",
    )
    parser.add_argument(
        "--learner-db",
        type=Path,
        default=default_data_dir() / "learner.sqlite",
        help="путь к отдельной базе прогресса ученика",
    )
    parser.add_argument(
        "--level",
        default=None,
        help="уровень курса; по умолчанию берётся из профиля (A0, если профиль не задан)",
    )
    parser.add_argument(
        "--preview-drafts",
        action="store_true",
        help="разрешить разбор ошибок по непроверенным черновикам",
    )


def _talk_parser(parser: argparse.ArgumentParser) -> None:
    data_dir = default_data_dir()
    parser.add_argument("--learner-db", type=Path, default=data_dir / "learner.sqlite")
    parser.add_argument("--content-db", type=Path, default=data_dir / "content.sqlite")
    parser.add_argument(
        "--dictionary-db", type=Path, default=data_dir / "dictionaries/jmdict.sqlite"
    )
    parser.add_argument("--persona", type=Path)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--fake-llm", action="store_true", help="offline deterministic fake model")
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument(
        "--machine-label",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="помечать японские фразы как проверенные машиной (по умолчанию включено)",
    )


def _today_parser(parser: argparse.ArgumentParser) -> None:
    data_dir = default_data_dir()
    parser.add_argument("--learner-db", type=Path, default=data_dir / "learner.sqlite")
    parser.add_argument("--content-db", type=Path, default=data_dir / "content.sqlite")
    parser.add_argument(
        "--dictionary-db", type=Path, default=data_dir / "dictionaries/jmdict.sqlite"
    )
    parser.add_argument("--level", default=None)
    parser.add_argument("--minutes", type=int, default=15)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--preview-drafts", action="store_true")
    parser.add_argument(
        "--fake-llm",
        action="store_true",
        help="автономные реплики Director без обращения к Ollama",
    )


def _verified_teacher_bank(source: Path) -> tuple[list[dict[str, object]], set[str]]:
    bank: list[dict[str, object]] = []
    known_terms: set[str] = set()
    for source_unit in load_content(source):
        data = source_unit.data
        metadata = data["metadata"]
        machine = metadata.get("machine_verification", {})
        unit_hash = machine_content_hash(data)
        if (
            metadata.get("publication_status") != "machine_verified"
            or machine.get("status") != "machine_verified"
            or machine.get("content_hash") != unit_hash
        ):
            continue
        terms = {data["headword"]} if data.get("headword") else set()
        for pattern in data["patterns"]:
            phrase_machine = pattern["checked"].get("machine", {})
            if (
                phrase_machine.get("status") != "machine_verified"
                or phrase_machine.get("content_hash") != unit_hash
            ):
                continue
            phrase_terms = terms | {
                value for value in (pattern.get("ja"), pattern.get("kana")) if value
            }
            bank.append(
                {
                    "unit_id": data["id"],
                    "unit_type": data["type"],
                    "title_ru": data["title_ru"],
                    "prerequisites": list(data["prerequisites"]),
                    "unit_status": "machine_verified",
                    "phrase_status": "machine_verified",
                    "ja": pattern["ja"],
                    "grammar_pattern_id": pattern.get("grammar_pattern_id"),
                    "headword": data.get("headword", ""),
                    "kana": data.get("kana", ""),
                    "meaning_ru": data.get("meaning_ru", ""),
                    "explanation_ru": data.get("explanation_ru", ""),
                    "exercises": data.get("exercises", []),
                    "terms": sorted(phrase_terms),
                }
            )
            known_terms.update(phrase_terms)
        known_terms.update(terms)
    return bank, known_terms


def main(
    argv: Sequence[str] | None = None,
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    parser = argparse.ArgumentParser(prog="sensei", description="Локальный учитель японского")
    subparsers = parser.add_subparsers(dest="command", required=True)
    lesson_parser = subparsers.add_parser("lesson", help="провести следующий урок или повторение")
    _lesson_parser(lesson_parser)
    error_parser = subparsers.add_parser(
        "review-errors", help="разобрать две самые частые ошибки за последнюю неделю"
    )
    _error_review_parser(error_parser)
    talk_parser = subparsers.add_parser("talk", help="поговорить с локальным учителем")
    _talk_parser(talk_parser)
    today_parser = subparsers.add_parser("today", help="провести ежедневное занятие")
    _today_parser(today_parser)
    backup_parser = subparsers.add_parser("backup", help="создать резервную копию прогресса")
    _backup_parser(backup_parser)
    restore_parser = subparsers.add_parser(
        "restore", help="восстановить прогресс из проверенной резервной копии"
    )
    _restore_parser(restore_parser)
    profile_parser = subparsers.add_parser("profile", help="настроить профиль ученика")
    _profile_parser(profile_parser)
    note_parser = subparsers.add_parser("note", help="управлять заметками для учителя")
    _note_parser(note_parser)
    persona_parser = subparsers.add_parser("persona", help="настроить характер учителя")
    _persona_parser(persona_parser)
    status_parser = subparsers.add_parser("status", help="показать состояние обучения")
    status_parser.add_argument(
        "--learner-db", type=Path, default=default_data_dir() / "learner.sqlite"
    )
    subparsers.add_parser("init", help="показать и создать каталог локальных данных")
    subparsers.add_parser("build", help="собрать словарь и учебный контент")
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(raw_argv)

    if args.command == "persona":
        database = None
        learner = None
        try:
            characters = load_characters()
            if args.persona_action == "list":
                profile = None
                active_id = None
                if args.learner_db.is_file():
                    database = Database(args.learner_db)
                    learner = LearnerStore(database)
                    profile = learner.get_profile()
                    preferences = profile.get("preferences", {}) if profile else {}
                    active_id = (
                        preferences.get("teacher_persona")
                        if isinstance(preferences, dict)
                        else None
                    )
                for character_id, character in characters.items():
                    suffix = " (выбран)" if character_id == active_id else ""
                    output_fn(f"{character_id} — {character['name']}{suffix}")
                return 0

            database = Database(args.learner_db)
            learner = LearnerStore(database)
            profile = learner.get_profile() or {"preferences": {}}
            preferences = dict(profile.get("preferences", {}))
            active_id = preferences.get("teacher_persona", "calm-sensei")
            if args.persona_action == "set":
                if args.id not in characters:
                    raise ValueError(f"Unknown teacher character: {args.id}")
                preferences["teacher_persona"] = args.id
                preferences["teacher_tuning"] = {}
                learner.update_profile(preferences=preferences)
                output_fn(f"Характер выбран: {characters[args.id]['name']}.")
                return 0
            if args.persona_action == "tune":
                axis, separator, raw_value = args.assignment.partition("=")
                if not separator or axis not in AXES or not raw_value.isdigit():
                    raise ValueError("Используй формат axis=0..4 и одну из шести осей")
                value = int(raw_value)
                if not 0 <= value <= 4:
                    raise ValueError("Значение оси должно быть от 0 до 4")
                tuning = dict(preferences.get("teacher_tuning", {}))
                tuning[axis] = value
                preferences["teacher_tuning"] = tuning
                learner.update_profile(preferences=preferences)
                output_fn(f"Настройка сохранена: {axis}={value}.")
                return 0
            character_id = args.id or active_id
            if character_id not in characters:
                raise ValueError(f"Unknown teacher character: {character_id}")
            compiled = compile_character(
                characters[character_id],
                tuning=preferences.get("teacher_tuning", {}) if character_id == active_id else {},
            )
            output_fn(f"{compiled['name']} ({character_id})")
            output_fn(
                "Оси: " + ", ".join(f"{key}={value}" for key, value in compiled["axes"].items())
            )
            output_fn(f"Обращение: {compiled['address_form']}")
            output_fn(f"Поправка: {compiled['correction_style']}")
            output_fn(f"Интервал юмора: {compiled['humor_cooldown_turns']} ходов")
            output_fn(f"Пауза между вопросами: {compiled['question_pause_turns']} ходов")
            output_fn("Доля русского A0: " + str(compiled["language_mix"]["A0"]["ru"]))
            return 0
        except (OSError, sqlite3.Error, RuntimeError, ValueError, KeyError) as exc:
            output_fn(f"Ошибка настройки характера: {exc}")
            return 2
        finally:
            if learner is not None:
                learner.close()
            elif database is not None:
                database.close()

    if args.command == "init":
        try:
            data_dir = default_data_dir()
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / "dictionaries").mkdir(exist_ok=True)
            (data_dir / "backups").mkdir(exist_ok=True)
            database = Database(data_dir / "learner.sqlite")
            try:
                database.initialize()
            finally:
                database.close()
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
            output_fn(f"Ошибка инициализации: {exc}")
            return 2
        except KeyboardInterrupt:
            output_fn("Инициализация прервана. Повторный запуск `sensei init` безопасен.")
            return 130
        output_fn(f"Каталог данных: {data_dir}")
        output_fn(f"База ученика: {data_dir / 'learner.sqlite'}")
        output_fn(f"База контента: {data_dir / 'content.sqlite'}")
        output_fn(f"JMdict: {data_dir / 'dictionaries' / 'jmdict.sqlite'}")
        return 0

    if args.command == "build":
        try:
            project_root = Path(__file__).resolve().parents[2]
            data_dir = default_data_dir()
            dictionary_dir = data_dir / "dictionaries"
            dictionary_dir.mkdir(parents=True, exist_ok=True)
            archive = dictionary_dir / "JMdict-current.json.tgz"
            dictionary_db = dictionary_dir / "jmdict.sqlite"
            content_db = data_dir / "content.sqlite"
            commands = []
            if not archive.is_file():
                commands.append(
                    [
                        sys.executable,
                        str(project_root / "tools/download_dictionary.py"),
                        "--output",
                        str(archive),
                    ]
                )
            commands.extend(
                [
                    [
                        sys.executable,
                        str(project_root / "tools/build_dictionary.py"),
                        "--source",
                        str(archive),
                        "--output",
                        str(dictionary_db),
                    ],
                    [
                        sys.executable,
                        str(project_root / "tools/build_content.py"),
                        "--source",
                        str(project_root / "content/levels"),
                        "--output",
                        str(content_db),
                        "--dictionary",
                        str(dictionary_db),
                    ],
                ]
            )
            for command in commands:
                result = subprocess.run(command, capture_output=True, text=True, check=False)
                if result.stdout:
                    for line in result.stdout.splitlines():
                        output_fn(line)
                if result.returncode != 0:
                    if result.stderr:
                        for line in result.stderr.splitlines():
                            output_fn(line)
                    return result.returncode
        except KeyboardInterrupt:
            output_fn("Сборка прервана. Проверьте состояние словаря и повторите команду.")
            return 130
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
            output_fn(f"Ошибка сборки: {exc}")
            return 2
        return 0

    if args.command == "talk":
        database = None
        learner = None
        dictionary = None
        content = None
        try:
            paths = [("ученика", args.learner_db)]
            if args.content_db.exists():
                paths.append(("учебного контента", args.content_db))
            if args.dictionary_db.exists():
                paths.append(("словаря", args.dictionary_db))
            _validate_database_paths(*paths)
            database = Database(args.learner_db)
            learner = LearnerStore(database)
            known_terms: set[str] = set()
            verified_bank: list[dict[str, object]] = []
            validator = None
            content_source = Path(__file__).resolve().parents[2] / "content" / "levels"
            if content_source.is_dir():
                for source_unit in load_content(content_source):
                    metadata = source_unit.data["metadata"]
                    machine = metadata.get("machine_verification", {})
                    unit_hash = machine_content_hash(source_unit.data)
                    if (
                        metadata.get("publication_status") != "machine_verified"
                        or machine.get("status") != "machine_verified"
                        or machine.get("content_hash") != unit_hash
                    ):
                        continue
                    terms = (
                        {source_unit.data["headword"]} if source_unit.data["headword"] else set()
                    )
                    for pattern in source_unit.data["patterns"]:
                        phrase_machine = pattern["checked"].get("machine", {})
                        if (
                            phrase_machine.get("status") != "machine_verified"
                            or phrase_machine.get("content_hash") != unit_hash
                        ):
                            continue
                        phrase_terms = terms | {
                            value for value in (pattern.get("ja"), pattern.get("kana")) if value
                        }
                        verified_bank.append(
                            {
                                "unit_id": source_unit.data["id"],
                                "unit_type": source_unit.data["type"],
                                "title_ru": source_unit.data["title_ru"],
                                "prerequisites": list(source_unit.data["prerequisites"]),
                                "unit_status": "machine_verified",
                                "phrase_status": "machine_verified",
                                "ja": pattern["ja"],
                                "grammar_pattern_id": pattern.get("grammar_pattern_id"),
                                "headword": source_unit.data.get("headword", ""),
                                "kana": source_unit.data.get("kana", ""),
                                "meaning_ru": source_unit.data.get("meaning_ru", ""),
                                "explanation_ru": source_unit.data.get("explanation_ru", ""),
                                "exercises": source_unit.data.get("exercises", []),
                                "terms": sorted(phrase_terms),
                            }
                        )
                        known_terms.update(phrase_terms)
                    known_terms.update(terms)
            if args.content_db.is_file():
                content = ContentRepository(args.content_db)
                card_ids = {
                    row["content_id"]
                    for row in learner.connection.execute("SELECT DISTINCT content_id FROM cards")
                }
                for content_id in card_ids:
                    unit = content.get_unit(content_id)
                    if unit is None:
                        continue
                    headword = unit.get("headword", "")
                    if headword:
                        known_terms.add(headword)
                    for pattern in unit["patterns"]:
                        if pattern.get("ja"):
                            known_terms.add(pattern["ja"])
                        if pattern.get("kana"):
                            known_terms.add(pattern["kana"])
                if known_terms and args.dictionary_db.is_file():
                    dictionary = DictionaryRepository(args.dictionary_db)
                    validator = JapaneseValidator(dictionary)
            persona = load_persona(args.persona) if args.persona else None
            result = run_talk(
                learner,
                input_fn=input_fn,
                output_fn=output_fn,
                seed=args.seed,
                fake_llm=args.fake_llm,
                model=args.model,
                ollama_url=args.ollama_url,
                persona=persona,
                validator=validator,
                known_terms=known_terms,
                verified_bank=verified_bank,
                show_machine_label=args.machine_label,
            )
            output_fn(f"Сессия сохранена. Ходов учителя: {result.turns}.")
            return 0
        except EOFError:
            return 0
        except KeyboardInterrupt:
            output_fn("Беседа прервана. Ходы сохранены.")
            return 130
        except (OSError, sqlite3.Error, RuntimeError, ValueError, KeyError) as exc:
            output_fn(f"Ошибка беседы: {exc}")
            return 2
        finally:
            if content is not None:
                content.close()
            if dictionary is not None:
                dictionary.close()
            if learner is not None:
                learner.close()
            elif database is not None:
                database.close()

    if args.command == "restore":
        try:
            result = restore_learner_backup(args.source, args.learner_db, args.backup_dir)
        except KeyboardInterrupt:
            output_fn(
                "Восстановление прервано. Проверьте состояние базы и сохранённую safety-копию."
            )
            return 130
        except (FileNotFoundError, OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
            output_fn(f"Ошибка восстановления: {exc}")
            return 2
        if result.safety_backup is not None:
            output_fn(f"Текущая база сохранена: {result.safety_backup}")
        output_fn(f"База восстановлена: {result.path}")
        output_fn(
            "При следующем запуске Sensei недостающие миграции будут применены автоматически."
        )
        return 0

    learner_db_option = any(
        argument == "--learner-db" or argument.startswith("--learner-db=") for argument in raw_argv
    )
    if (
        args.command != "backup"
        and hasattr(args, "learner_db")
        and not args.learner_db.exists()
        and not learner_db_option
    ):
        output_fn(
            f"База ученика не найдена: {args.learner_db}. "
            "Выполни `sensei init` или укажи `--learner-db` явно."
        )
        return 2

    if args.command in {"profile", "note", "status"}:
        database = None
        learner = None
        try:
            database = Database(args.learner_db)
            learner = LearnerStore(database)
            if args.command == "status":
                summary = learner.get_progress_summary()
                output_fn(
                    "Карточки: {cards}; к повторению: {due_cards}; попытки: {attempts}; "
                    "повторения: {reviews}; ошибки: {mistakes}.".format(**summary)
                )
                return 0
            if args.command == "profile" and args.profile_action == "show":
                profile = learner.get_profile()
                if profile is None:
                    output_fn("Профиль ещё не настроен. Используй sensei profile set.")
                else:
                    output_fn(f"Имя: {profile['display_name']}")
                    output_fn(f"Родной язык: {profile['native_language']}")
                    output_fn(f"Изучаемый язык: {profile['target_language']}")
                    output_fn(f"Уровень: {profile['current_level']}")
                    output_fn(f"Цель: {profile['long_term_goal'] or 'не задана'}")
                    output_fn(
                        "Предпочтения: "
                        + json.dumps(profile["preferences"], ensure_ascii=False, sort_keys=True)
                    )
                return 0
            if args.command == "profile" and args.profile_action == "set":
                if not any(
                    getattr(args, key) is not None
                    for key in (
                        "display_name",
                        "native_language",
                        "target_language",
                        "level",
                        "long_term_goal",
                        "preferences_json",
                    )
                ):
                    output_fn("Не указаны поля профиля для изменения.")
                    return 2
                preferences = None
                if args.preferences_json is not None:
                    preferences = json.loads(args.preferences_json)
                    if not isinstance(preferences, dict):
                        raise ValueError("preferences-json must contain a JSON object")
                profile = learner.update_profile(
                    display_name=args.display_name,
                    native_language=args.native_language,
                    target_language=args.target_language,
                    current_level=args.level,
                    long_term_goal=args.long_term_goal,
                    preferences=preferences,
                )
                output_fn(f"Профиль сохранён. Уровень: {profile['current_level']}.")
                return 0
            if args.command == "note" and args.note_action == "add":
                note = learner.add_memory_note(
                    category=args.category,
                    title=args.title,
                    content=args.content,
                    importance=args.importance,
                    tags=args.tag,
                )
                output_fn(f"Заметка сохранена: {note['id']}")
                return 0
            if args.command == "note" and args.note_action == "list":
                notes = learner.list_memory_notes(args.limit, category=args.category)
            else:
                notes = learner.search_memory_notes(args.query, args.limit)
            if not notes:
                output_fn("Подходящих заметок нет.")
            for note in notes:
                output_fn(f"[{note['category']} · {note['importance']}/5] {note['title']}")
                output_fn(note["content"])
            return 0
        except (OSError, sqlite3.Error, RuntimeError, ValueError, KeyError) as exc:
            output_fn(f"Ошибка: {exc}")
            return 2
        finally:
            if learner is not None:
                learner.close()
            elif database is not None:
                database.close()

    if args.command == "backup":
        try:
            result = create_learner_backup(
                args.learner_db,
                args.backup_dir,
                keep_days=args.keep_days,
            )
        except KeyboardInterrupt:
            output_fn("Резервное копирование прервано. Повторный запуск безопасен.")
            return 130
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
            output_fn(f"Ошибка резервного копирования: {exc}")
            return 2
        if result is None:
            output_fn("База ученика ещё не создана; резервное копирование пропущено.")
            return 0
        output_fn(f"Резервная копия создана: {result.path}")
        output_fn(f"Удалено устаревших копий: {result.removed}")
        return 0

    if args.command not in {"lesson", "review-errors", "today"}:
        return 2

    database = None
    dictionary = None
    try:
        use_live_model = bool(getattr(args, "model", None)) and not (
            args.command == "today" and args.fake_llm
        )
        database_paths = [
            ("учебного контента", args.content_db),
            ("ученика", args.learner_db),
        ]
        if use_live_model:
            database_paths.append(("словаря", args.dictionary_db))
        _validate_database_paths(*database_paths)
        database = Database(args.learner_db)
        with ContentRepository(args.content_db) as content:
            learner = LearnerStore(database)
            try:
                profile = learner.get_profile()
                level = args.level or (profile["current_level"] if profile else "A0")
                if args.command == "today" and not args.fake_llm:
                    source_content = Path(__file__).resolve().parents[2] / "content" / "levels"
                    verified_bank, known_terms = _verified_teacher_bank(source_content)
                    dictionary = DictionaryRepository(args.dictionary_db)
                    validator = JapaneseValidator(dictionary)
                    result = run_talk(
                        learner,
                        input_fn=input_fn,
                        output_fn=output_fn,
                        seed=args.seed,
                        fake_llm=False,
                        model=args.model,
                        ollama_url=args.ollama_url,
                        validator=validator,
                        known_terms=known_terms,
                        verified_bank=verified_bank,
                        mode="lesson",
                        lesson_minutes=args.minutes,
                    )
                    output_fn(f"Дневной разговорный урок завершён. Ходов учителя: {result.turns}.")
                    return 0
                model_gateway = None
                model_name = getattr(args, "model", None) if use_live_model else None
                if model_name:
                    dictionary = DictionaryRepository(args.dictionary_db)
                    model_gateway = ModelGateway(
                        OllamaChatClient(args.ollama_url),
                        JapaneseValidator(dictionary),
                    )
                engine = ContentCurriculumEngine(content, learner)
                runner = LessonRunner(
                    engine,
                    learner,
                    input_fn=input_fn,
                    output_fn=output_fn,
                    model_gateway=model_gateway,
                    model_name=model_name,
                )
                if args.command == "lesson":
                    runner.run_once(
                        level=level,
                        include_drafts=args.preview_drafts,
                        max_new_units=args.new_units,
                        max_exercises=args.exercises,
                    )
                elif args.command == "today":
                    completed = runner.run_today(
                        level=level,
                        include_drafts=args.preview_drafts,
                        minutes=args.minutes,
                        seed=args.seed,
                        fake_llm=args.fake_llm,
                    )
                    if not completed:
                        return 2
                else:
                    runner.run_error_review(
                        level=level,
                        include_drafts=args.preview_drafts,
                    )
            finally:
                learner.close()
        return 0
    except LessonExit:
        output_fn("Сессия завершена по команде /выход. Прогресс сохранён.")
        return 0
    except EOFError:
        output_fn("Ввод завершён. Прогресс сохранён.")
        return 0
    except KeyboardInterrupt:
        output_fn("Сессия прервана. Прогресс сохранён.")
        return 130
    except (OSError, RuntimeError, sqlite3.Error, ValueError, KeyError) as exc:
        output_fn(f"Ошибка: {exc}")
        if database is not None:
            database.close()
        return 2
    finally:
        if dictionary is not None:
            dictionary.close()


if __name__ == "__main__":
    raise SystemExit(main())
