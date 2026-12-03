"""Command-line interface for the local Japanese tutor."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path

from japanese_sensei.backup import create_learner_backup
from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.database import Database
from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import MEMORY_CATEGORIES, LearnerStore
from japanese_sensei.lesson_engine import ContentCurriculumEngine
from japanese_sensei.lesson_runner import LessonRunner
from japanese_sensei.model_gateway import ModelGateway, OllamaChatClient


def _lesson_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--content-db",
        type=Path,
        default=Path("data/content.sqlite"),
        help="путь к read-only базе учебного контента",
    )
    parser.add_argument(
        "--learner-db",
        type=Path,
        default=Path("data/learner.sqlite"),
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
        default=Path("data/dictionaries/jmdict.sqlite"),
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
        default=Path("data/learner.sqlite"),
        help="путь к базе прогресса ученика",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=Path("data/backups"),
        help="каталог резервных копий (по умолчанию: data/backups)",
    )
    parser.add_argument(
        "--keep-days",
        type=int,
        default=30,
        help="сколько дней хранить резервные копии (по умолчанию: 30)",
    )


def _profile_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="profile_action", required=True)
    show = actions.add_parser("show", help="показать профиль ученика")
    show.add_argument("--learner-db", type=Path, default=Path("data/learner.sqlite"))
    update = actions.add_parser("set", help="создать или обновить профиль ученика")
    update.add_argument("--learner-db", type=Path, default=Path("data/learner.sqlite"))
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
    add.add_argument("--learner-db", type=Path, default=Path("data/learner.sqlite"))
    add.add_argument("--category", required=True, choices=sorted(MEMORY_CATEGORIES))
    add.add_argument("--title", required=True)
    add.add_argument("--content", required=True)
    add.add_argument("--importance", type=int, choices=range(1, 6), default=3)
    add.add_argument("--tag", action="append", default=[])

    list_notes = actions.add_parser("list", help="показать активные заметки")
    list_notes.add_argument("--learner-db", type=Path, default=Path("data/learner.sqlite"))
    list_notes.add_argument("--limit", type=int, default=5)
    list_notes.add_argument("--category", choices=sorted(MEMORY_CATEGORIES))

    search = actions.add_parser("search", help="найти заметки по тексту")
    search.add_argument("--learner-db", type=Path, default=Path("data/learner.sqlite"))
    search.add_argument("--query", required=True)
    search.add_argument("--limit", type=int, default=5)


def _error_review_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--content-db",
        type=Path,
        default=Path("data/content.sqlite"),
        help="путь к read-only базе учебного контента",
    )
    parser.add_argument(
        "--learner-db",
        type=Path,
        default=Path("data/learner.sqlite"),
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
    backup_parser = subparsers.add_parser("backup", help="создать резервную копию прогресса")
    _backup_parser(backup_parser)
    profile_parser = subparsers.add_parser("profile", help="настроить профиль ученика")
    _profile_parser(profile_parser)
    note_parser = subparsers.add_parser("note", help="управлять заметками для учителя")
    _note_parser(note_parser)
    args = parser.parse_args(argv)

    if args.command in {"profile", "note"}:
        database = Database(args.learner_db)
        learner = LearnerStore(database)
        try:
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
        except (sqlite3.Error, RuntimeError, ValueError, KeyError) as exc:
            output_fn(f"Ошибка: {exc}")
            return 2
        finally:
            learner.close()

    if args.command == "backup":
        try:
            result = create_learner_backup(
                args.learner_db,
                args.backup_dir,
                keep_days=args.keep_days,
            )
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
            output_fn(f"Ошибка резервного копирования: {exc}")
            return 2
        if result is None:
            output_fn("База ученика ещё не создана; резервное копирование пропущено.")
            return 0
        output_fn(f"Резервная копия создана: {result.path}")
        output_fn(f"Удалено устаревших копий: {result.removed}")
        return 0

    if args.command not in {"lesson", "review-errors"}:
        return 2

    database = Database(args.learner_db)
    dictionary = None
    try:
        with ContentRepository(args.content_db) as content:
            learner = LearnerStore(database)
            try:
                profile = learner.get_profile()
                level = args.level or (profile["current_level"] if profile else "A0")
                model_gateway = None
                model_name = getattr(args, "model", None)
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
                else:
                    runner.run_error_review(
                        level=level,
                        include_drafts=args.preview_drafts,
                    )
            finally:
                learner.close()
        return 0
    except (FileNotFoundError, RuntimeError, sqlite3.Error, ValueError, KeyError) as exc:
        output_fn(f"Ошибка: {exc}")
        database.close()
        return 2
    finally:
        if dictionary is not None:
            dictionary.close()


if __name__ == "__main__":
    raise SystemExit(main())
