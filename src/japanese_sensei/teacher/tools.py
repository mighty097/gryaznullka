"""Code-owned learning tools exposed to the free-form conversation model."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.lesson_runner import _romaji_to_hiragana, evaluate_answer_outcome
from japanese_sensei.skills import skill_for_exercise

_JAPANESE_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff]")
_CHOICE_KINDS = {"choose_meaning", "choose_kana", "choose_context", "choose_sound"}


class LearningTools:
    """Expose bounded operations; the model never writes learner state directly."""

    def __init__(
        self,
        learner: Any,
        *,
        session_id: str,
        validator: JapaneseValidator | None,
        verified_bank: Sequence[Mapping[str, Any]],
        lookup_bank: Sequence[Mapping[str, Any]] | None = None,
        topic_units: Mapping[str, Sequence[str]] | None = None,
        selected_topic_id: str | None = None,
        grammar_cards: Sequence[Mapping[str, Any]] = (),
        known_terms: set[str] | None = None,
    ) -> None:
        self.learner = learner
        self.session_id = session_id
        self.validator = validator
        self.known_terms = set(known_terms or ())
        self.grammar_cards = [dict(card) for card in grammar_cards]
        self.lookup_bank = [dict(unit) for unit in (lookup_bank or verified_bank)]
        self.topic_units = {
            str(topic_id): {str(unit_id) for unit_id in unit_ids}
            for topic_id, unit_ids in (topic_units or {}).items()
        }
        self.selected_topic_id = selected_topic_id
        self.exercise_queue: list[dict[str, Any]] = []
        self.active_exercise: dict[str, Any] | None = None
        self.exercise_indices: dict[str, int] = {}
        self.checked_answers: list[dict[str, str]] = []
        due_keys = {
            (str(card["content_id"]), str(card["skill"]))
            for card in learner.list_due_cards(limit=100)
        }
        seen_exercises: set[str] = set()
        for unit in verified_bank:
            if (
                unit.get("unit_status") != "machine_verified"
                or unit.get("phrase_status") != "machine_verified"
            ):
                continue
            for exercise in unit.get("exercises", ()):
                if not isinstance(exercise, Mapping):
                    continue
                if not exercise.get("mastery_eligible", True):
                    continue
                item = dict(exercise)
                unit_type = str(unit.get("unit_type", ""))
                unit_known = bool(unit.get("_unit_known", False))
                choices = item.get("choices", [])
                if "answer_mode" not in item:
                    accepted = item.get("accept", [])
                    item["answer_mode"] = (
                        "kana_transcription"
                        if any(_JAPANESE_RE.search(str(answer)) for answer in accepted)
                        and item.get("kind") not in _CHOICE_KINDS
                        else "choice"
                        if choices
                        else "text"
                    )
                if (
                    unit_type == "kana"
                    and not unit_known
                    and (
                        str(item.get("skill") or skill_for_exercise(item)) == "write"
                        or item.get("answer_mode") == "kana_transcription"
                    )
                ):
                    continue
                exercise_id = str(item.get("id", ""))
                if not exercise_id or exercise_id in seen_exercises:
                    continue
                seen_exercises.add(exercise_id)
                unit_id = str(unit.get("unit_id", ""))
                skill = str(item.get("skill") or skill_for_exercise(item))
                has_successful_exercise = getattr(learner, "has_successful_exercise", None)
                if (
                    callable(has_successful_exercise)
                    and has_successful_exercise(unit_id, exercise_id, skill)
                    and (unit_id, skill) not in due_keys
                ):
                    continue
                item["unit_id"] = unit_id
                item["unit_title_ru"] = str(unit.get("title_ru", unit.get("headword", "")))
                item["unit_type"] = unit_type
                item["meaning_ru"] = str(unit.get("meaning_ru", ""))
                self.exercise_queue.append(item)
        indexed_exercises = list(enumerate(self.exercise_queue))
        indexed_exercises.sort(
            key=lambda pair: (
                (
                    str(pair[1]["unit_id"]),
                    str(pair[1].get("skill") or skill_for_exercise(pair[1])),
                )
                not in due_keys,
                pair[0],
            )
        )
        self.exercise_queue = [exercise for _, exercise in indexed_exercises]

    def handlers(self) -> dict[str, Any]:
        return {
            "check_answer": self.check_answer,
            "next_exercise": self.next_exercise,
            "lookup_word": self.lookup_word,
            "grammar_card": self.grammar_card,
            "recast": self.recast,
            "due_cards": self.due_cards,
            "save_note": self.save_note,
        }

    @property
    def active_exercise_completed(self) -> bool:
        if self.active_exercise is None:
            return False
        exercise_id = str(self.active_exercise.get("id", ""))
        return any(
            item.get("exercise_id") == exercise_id and item.get("outcome") == "correct"
            for item in self.checked_answers
        )

    def next_exercise(self, topic_id: str | None = None) -> dict[str, Any]:
        if topic_id:
            if self.topic_units and topic_id not in self.topic_units:
                return {"ok": False, "available": False, "message": "Тема недоступна."}
            self.selected_topic_id = topic_id
        selected_units = self.topic_units.get(self.selected_topic_id or "")
        queue = (
            [item for item in self.exercise_queue if item["unit_id"] in selected_units]
            if selected_units is not None
            else self.exercise_queue
        )
        index_key = self.selected_topic_id or "__all__"
        exercise_index = self.exercise_indices.get(index_key, 0)
        if exercise_index >= len(queue):
            self.active_exercise = None
            return {
                "ok": False,
                "available": False,
                "message": "Нет следующего доступного упражнения.",
            }
        exercise = queue[exercise_index]
        self.exercise_indices[index_key] = exercise_index + 1
        self.active_exercise = exercise
        prompt = str(exercise.get("prompt_ru") or exercise.get("prompt_ja") or "")
        answer_mode = str(exercise.get("answer_mode", "text"))
        response_instructions = {
            "choice": "Попроси выбрать один вариант цифрой; не проси писать японский знак.",
            "kana_transcription": (
                "Разреши ответ хираганой, ромадзи Hepburn или русской транскрипцией."
            ),
            "text": "Попроси ответить обычным текстом.",
        }.get(answer_mode, "Попроси ответить способом, указанным в задании.")
        return {
            "ok": True,
            "available": True,
            "exercise_id": exercise.get("id"),
            "topic_id": self.selected_topic_id,
            "unit_id": exercise["unit_id"],
            "unit_title": exercise["unit_title_ru"],
            "prompt": prompt,
            "prompt_ja": exercise.get("prompt_ja"),
            "answer_mode": answer_mode,
            "response_instructions": response_instructions,
            "choices": exercise.get("choices", []),
            "skill": exercise.get("skill") or skill_for_exercise(exercise),
            "teacher_reference": {
                "accepted_answers": [str(item) for item in exercise.get("accept", ())],
                "partial_answers": [str(item) for item in exercise.get("accept_partial", ())],
            },
        }

    def check_answer(self, text: str) -> dict[str, Any]:
        if not isinstance(text, str) or not text.strip():
            return {"ok": False, "error": "Ответ пустой."}
        exercise = self.active_exercise
        if exercise is None:
            return {"ok": False, "error": "Сейчас нет открытого упражнения."}
        if any(
            item.get("exercise_id") == exercise.get("id") and item.get("outcome") == "correct"
            for item in self.checked_answers
        ):
            return {
                "ok": False,
                "checked": False,
                "error": "Это упражнение уже отвечено верно; предложи следующий шаг.",
            }
        accepted = [str(item) for item in exercise.get("accept", ())]
        partial = [str(item) for item in exercise.get("accept_partial", ())]
        outcome = evaluate_answer_outcome(
            text,
            accepted,
            accept_partial=partial,
            allow_romaji=exercise.get("answer_mode") == "kana_transcription",
        )
        skill = str(exercise.get("skill") or skill_for_exercise(exercise))
        schedule_eligible = bool(exercise.get("schedule_eligible", False))
        mastery_eligible = bool(exercise.get("mastery_eligible", True))
        self.learner.record_attempt(
            session_id=self.session_id,
            content_id=str(exercise["unit_id"]),
            exercise_id=str(exercise["id"]),
            skill=skill,
            prompt=str(exercise.get("prompt_ru") or exercise.get("prompt_ja") or ""),
            answer=text,
            outcome=outcome,
            checked_by="code",
            schedule_rating=(
                {"correct": 3, "partial": 2, "incorrect": 1}[outcome] if schedule_eligible else None
            ),
            mastery_eligible=mastery_eligible,
        )
        self.checked_answers.append(
            {
                "exercise_id": str(exercise["id"]),
                "outcome": outcome,
                "submitted_answer": text,
            }
        )
        return {
            "ok": True,
            "outcome": outcome,
            "submitted_answer": text,
            "correct_answer": accepted[0] if accepted else None,
            "meaning_ru": exercise.get("meaning_ru"),
            "partial_answers": partial if outcome == "partial" else [],
            "unit_id": exercise["unit_id"],
            "exercise_id": exercise["id"],
            "mastery_eligible": mastery_eligible,
            "schedule_eligible": schedule_eligible,
        }

    def lookup_word(self, ru_or_ja: str) -> dict[str, Any]:
        query = ru_or_ja.strip()
        if not query:
            return {"ok": False, "found": False, "message": "Пустой запрос."}
        kana_query = _romaji_to_hiragana(query.casefold())
        if kana_query != query.casefold():
            query = kana_query
        normalized = query.casefold()
        for unit in self.lookup_bank:
            searchable = " ".join(
                str(unit.get(field, ""))
                for field in (
                    "title_ru",
                    "unit_title_ru",
                    "meaning_ru",
                    "prompt_ru",
                    "unit_id",
                    "headword",
                    "kana",
                    "ja",
                )
            ).casefold()
            if normalized in searchable:
                return {
                    "ok": True,
                    "found": True,
                    "japanese": unit.get("headword") or unit.get("kana") or unit.get("ja"),
                    "meaning_ru": unit.get("meaning_ru"),
                    "source": "verified_course_content",
                }
        if self.validator is None:
            return {"ok": True, "found": False, "message": "Словарь сейчас недоступен."}

        dictionary = self.validator.dictionary
        if dictionary.contains(query):
            readings = sorted(dictionary.readings_for(query))
            return {
                "ok": True,
                "found": True,
                "query": query,
                "readings": readings[:5],
                "glosses": dictionary.glosses_for(query)[:8],
                "source": "JMdict",
            }

        english_query = {
            "красный": "red",
            "красная": "red",
            "красное": "red",
            "красного": "red",
            "синий": "blue",
            "синяя": "blue",
            "голубой": "azure",
            "белый": "white",
            "чёрный": "black",
            "черный": "black",
        }.get(normalized, query)
        rows = dictionary.connection.execute(
            """SELECT f.reading, MAX(f.common) AS common,
                      GROUP_CONCAT(DISTINCT g.gloss) AS glosses
               FROM dictionary_glosses AS g
               JOIN lexical_forms AS f ON f.entry_id = g.entry_id
               WHERE g.language = 'eng' AND lower(g.gloss) = ?
               GROUP BY f.reading
               ORDER BY common DESC, length(f.reading), f.reading LIMIT 8""",
            (english_query.casefold(),),
        ).fetchall()
        if not rows:
            return {"ok": True, "found": False, "message": "В словаре точного совпадения нет."}
        return {
            "ok": True,
            "found": True,
            "query": query,
            "dictionary_query": english_query,
            "preferred_reading": rows[0]["reading"],
            "glosses": rows[0]["glosses"].split(",") if rows[0]["glosses"] else [],
            "source": "JMdict English gloss index",
        }

    def grammar_card(self, id: str) -> dict[str, Any]:
        query = id.strip().casefold()
        for card in self.grammar_cards:
            searchable = " ".join(
                [
                    str(card.get("id", "")),
                    str(card.get("title_ru", "")),
                    *map(str, card.get("keywords", [])),
                ]
            ).casefold()
            if query == str(card.get("id", "")).casefold() or query in searchable:
                return {
                    "ok": True,
                    "id": card["id"],
                    "title": card["title_ru"],
                    "explanation": card["explanation_ru"],
                    "examples": [item["ja"] for item in card.get("examples", [])],
                    "source": "verified_grammar_card",
                }
        return {"ok": True, "found": False, "message": "Подходящая карточка не найдена."}

    def recast(self, text: str) -> dict[str, Any]:
        if self.validator is None:
            return {"ok": False, "verified": False, "message": "Проверка японского недоступна."}
        result = self.validator.validate(text, known_terms=self.known_terms, max_new_terms=1)
        return {
            "ok": True,
            "verified": result.accepted,
            "text": text if result.accepted else None,
            "issues": result.issues,
            "grammar_status": result.grammar_status,
            "curriculum_status": result.curriculum_status,
        }

    def due_cards(self) -> dict[str, Any]:
        cards = self.learner.list_due_cards(limit=50)
        return {
            "ok": True,
            "count": len(cards),
            "cards": [
                {"content_id": item["content_id"], "skill": item["skill"], "due": item["due"]}
                for item in cards
            ],
        }

    def save_note(self, text: str) -> dict[str, Any]:
        note = text.strip()
        if not note or len(note) > 400:
            return {
                "ok": False,
                "saved": False,
                "message": "Заметка должна быть длиной 1–400 символов.",
            }
        saved = self.learner.add_memory_note(
            category="observation",
            title=note[:80],
            content=note,
            importance=2,
            source_session_id=self.session_id,
        )
        return {"ok": True, "saved": True, "note_id": saved["id"]}
