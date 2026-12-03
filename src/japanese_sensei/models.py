"""Small domain objects shared by the persistence layer and future services."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

UNIT_TYPES = frozenset({"kana", "vocabulary", "kanji", "grammar", "expression"})
UNIT_STATUSES = frozenset({"new", "learning", "review", "mastered", "suspended"})
SESSION_TYPES = frozenset({"lesson", "review", "conversation", "assessment", "free_practice"})
MEMORY_CATEGORIES = frozenset(
    {
        "profile",
        "preference",
        "goal",
        "strength",
        "weakness",
        "teaching_strategy",
        "session_summary",
        "observation",
    }
)
EVENT_TYPES = frozenset({"introduced", "reviewed", "answered", "corrected", "assessed", "note"})
EVENT_OUTCOMES = frozenset({"correct", "incorrect", "partial", "unknown"})
CARD_SKILLS = frozenset({"recognize", "recall", "listen", "speak", "write"})
ATTEMPT_OUTCOMES = frozenset({"correct", "incorrect", "partial", "unknown"})


@dataclass(slots=True)
class StudentProfile:
    display_name: str = "Student"
    native_language: str = "ru"
    target_language: str = "ja"
    current_level: str = "A0"
    long_term_goal: str = ""
    preferences: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class LearningUnit:
    id: str
    unit_type: str
    surface: str
    meaning: str = ""
    reading: str = ""
    level: str = "A0"
    explanation: str = ""
    source_name: str = ""
    source_ref: str = ""
    source_license: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class LearningState:
    unit_id: str
    status: str = "new"
    due_at: str | None = None
    last_reviewed_at: str | None = None
    review_count: int = 0
    lapse_count: int = 0
    scheduler_name: str = "unassigned"
    scheduler_state: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class LearningEvent:
    event_type: str
    unit_id: str | None = None
    session_id: str | None = None
    outcome: str = "unknown"
    user_answer: str = ""
    expected_answer: str = ""
    feedback: str = ""
    error_tags: list[str] = field(default_factory=list)
    occurred_at: str | None = None
    id: str = field(default_factory=lambda: str(uuid4()))


@dataclass(slots=True)
class MemoryNote:
    title: str
    content: str
    category: str = "observation"
    importance: int = 3
    tags: list[str] = field(default_factory=list)
    source_session_id: str | None = None
    valid_from: str | None = None
    valid_until: str | None = None
    id: str = field(default_factory=lambda: str(uuid4()))


@dataclass(slots=True)
class LearningSession:
    session_type: str = "lesson"
    focus: str = ""
    id: str = field(default_factory=lambda: str(uuid4()))
    summary: str = ""
    model_provider: str = ""
    model_name: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CurriculumModule:
    id: str
    title: str
    level: str
    sequence: int
    description: str = ""
    source_name: str = ""
    source_ref: str = ""
    source_license: str = ""
    objectives: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CurriculumModuleUnit:
    module_id: str
    unit_id: str
    position: int
    relation: str = "introduces"


@dataclass(slots=True)
class LearningCard:
    """One content unit practiced through one independent skill."""

    unit_id: str
    skill: str
    id: str = field(default_factory=lambda: str(uuid4()))
    due_at: str | None = None
    fsrs_state: dict[str, Any] = field(default_factory=dict)
    fsrs_state_version: int = 1


@dataclass(slots=True)
class LearningAttempt:
    """Any learner response; it is not automatically a scheduled review."""

    card_id: str
    outcome: str
    user_answer: str = ""
    expected_answer: str = ""
    feedback: str = ""
    error_tags: list[str] = field(default_factory=list)
    session_id: str | None = None
    id: str = field(default_factory=lambda: str(uuid4()))
    attempted_at: str | None = None


@dataclass(slots=True)
class LearningReview:
    """A scheduled review event, distinct from ordinary lesson attempts."""

    card_id: str
    rating: int
    id: str = field(default_factory=lambda: str(uuid4()))
    attempt_id: str | None = None
    reviewed_at: str | None = None
    scheduled_due_at: str | None = None
    fsrs_state: dict[str, Any] = field(default_factory=dict)
    fsrs_state_version: int = 1
