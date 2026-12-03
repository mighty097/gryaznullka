"""Local-first core for a personal Japanese language tutor."""

from japanese_sensei.catalog import SeedResult, seed_basic_kana_catalog
from japanese_sensei.content_builder import ContentBuildError, ContentBuildResult, build_content
from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.curriculum import CurriculumEngine, CurriculumSelection
from japanese_sensei.database import Database
from japanese_sensei.dictionary import DictionaryBuildError, DictionaryRepository, build_dictionary
from japanese_sensei.japanese_validator import JapaneseValidator, ValidationResult
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.model_gateway import ModelFeedback, ModelGateway, OllamaChatClient, TeacherTurn
from japanese_sensei.models import LearningAttempt, LearningCard, LearningReview
from japanese_sensei.store import LearningStore

__all__ = [
    "ContentBuildError",
    "ContentBuildResult",
    "ContentRepository",
    "DictionaryBuildError",
    "DictionaryRepository",
    "JapaneseValidator",
    "ValidationResult",
    "LearnerStore",
    "ModelFeedback",
    "ModelGateway",
    "OllamaChatClient",
    "TeacherTurn",
    "CurriculumEngine",
    "CurriculumSelection",
    "Database",
    "LearningStore",
    "LearningAttempt",
    "LearningCard",
    "LearningReview",
    "SeedResult",
    "seed_basic_kana_catalog",
    "build_content",
    "build_dictionary",
]
__version__ = "0.6.0.dev0"
