"""Deterministic Japanese token, reading and i+1 validation."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fugashi import Tagger

from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.grammar_catalog import GrammarPattern, load_grammar_catalog


@dataclass(frozen=True, slots=True)
class TokenResult:
    surface: str
    lemma: str
    reading: str
    pos: str
    known: bool


@dataclass(slots=True)
class ValidationResult:
    accepted: bool
    issues: list[str] = field(default_factory=list)
    tokens: list[TokenResult] = field(default_factory=list)
    tts: str = ""
    warnings: list[str] = field(default_factory=list)
    diagnostic_reading: str = ""
    # `unclassified` means the deterministic catalogue has no exact match;
    # it is deliberately not a claim that arbitrary grammar is correct.
    # `insufficient_confidence` means lexical/reading analysis itself is not
    # strong enough to classify the construction.
    grammar_status: str = "insufficient_confidence"
    curriculum_status: str = "lexically_unverified"
    grammar_pattern_ids: list[str] = field(default_factory=list)


_PARTICLE_TTS = {"は": "わ", "へ": "え", "を": "お"}
_NON_LEXICAL_POS = {"補助記号", "空白", "記号"}
_GRAMMAR_ERROR_PREFIXES = (
    "invalid_",
    "nonstandard_",
    "repeated_particle:",
    "adjacent_wa_ga_particles:",
    "incompatible_case_particle_sequence:",
)
_KANJI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_KANJI_CLASS = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff々"
_FURIGANA_RE = re.compile(
    rf"(?P<surface>(?=[{_KANJI_CLASS}ぁ-ゖァ-ヺー]*[{_KANJI_CLASS}])"
    rf"[{_KANJI_CLASS}ぁ-ゖァ-ヺー]+)（(?P<reading>[ぁ-ゖ]+)）"
    rf"(?P<following>[ぁ-ゖ]*)"
)


def _to_hiragana(value: str) -> str:
    output: list[str] = []
    for character in value:
        codepoint = ord(character)
        if 0x30A1 <= codepoint <= 0x30F6:
            output.append(chr(codepoint - 0x60))
        elif character == "ヵ":
            output.append("ゕ")
        elif character == "ヶ":
            output.append("ゖ")
        else:
            output.append(character)
    return "".join(output)


def _is_kana_text(value: str) -> bool:
    return bool(value) and all(
        0x3040 <= ord(character) <= 0x309F
        or 0x30A0 <= ord(character) <= 0x30FF
        or 0x31F0 <= ord(character) <= 0x31FF
        or character == "ー"
        for character in value
    )


def strip_furigana(value: str) -> str:
    """Return the kana reading for simple kanji（かな） ruby markup."""
    return _FURIGANA_RE.sub(lambda match: match.group("reading"), value)


class JapaneseValidator:
    """Validate words against JMdict and readings against UniDic's token analysis.

    `known_terms` is the set of dictionary forms already introduced to the learner.
    A sentence may contain at most `max_new_terms` other dictionary-known words.
    """

    def __init__(
        self,
        dictionary: DictionaryRepository,
        tagger: Tagger | None = None,
        grammar_catalog: Sequence[GrammarPattern] | None = None,
    ) -> None:
        self.dictionary = dictionary
        self.tagger = tagger or Tagger()
        self.grammar_catalog = (
            tuple(grammar_catalog) if grammar_catalog is not None else load_grammar_catalog()
        )

    def validate(
        self,
        text: str,
        *,
        known_terms: set[str] | None = None,
        max_new_terms: int = 1,
        require_furigana: bool = False,
        grammar_progress: Mapping[str, set[str]] | None = None,
        course_level_rank: int = 0,
    ) -> ValidationResult:
        if not isinstance(text, str) or not text.strip():
            return ValidationResult(False, ["empty_text"])
        if max_new_terms < 0:
            raise ValueError("max_new_terms cannot be negative")
        if isinstance(course_level_rank, bool) or not isinstance(course_level_rank, int):
            raise ValueError("course_level_rank must be an integer from trusted curriculum state")

        known = set(known_terms or ())
        # A learner may have learned a dictionary entry in kanji while the
        # generated sentence uses its kana spelling (e.g. 食べる -> たべる).
        # Expand only forms linked to the same JMdict entry, not arbitrary
        # homophones that merely share a reading.
        for term in tuple(known):
            if self.dictionary.contains(term):
                known.update(self.dictionary.forms_for(term))
        furigana_issues: list[str] = []
        for match in list(_FURIGANA_RE.finditer(text)):
            surface = match.group("surface")
            reading = match.group("reading")
            following = match.group("following")
            matched_reading = False
            checked_form = surface
            checked_reading = reading
            # JMdict commonly stores okurigana as part of the written form
            # (食べる), while ruby may annotate only its kanji (食（た）べる).
            # Find the shortest following-kana suffix that completes a known
            # spelling/reading pair; ordinary token validation checks the rest.
            for suffix_length in range(len(following) + 1):
                candidate_form = surface + following[:suffix_length]
                candidate_reading = reading + following[:suffix_length]
                if candidate_reading in self.dictionary.readings_for(candidate_form):
                    matched_reading = True
                    checked_form = candidate_form
                    checked_reading = candidate_reading
                    break
            if not matched_reading and not following:
                known_readings = self.dictionary.readings_for(surface)
                if known_readings:
                    furigana_issues.append(
                        f"furigana_reading_mismatch:{checked_form}:{checked_reading}"
                    )
            text = text.replace(match.group(0), reading + following, 1)
        if require_furigana:
            missing = _KANJI_RE.findall(text)
            if missing:
                furigana_issues.extend(f"missing_furigana:{character}" for character in missing)
        if furigana_issues:
            return ValidationResult(
                False,
                furigana_issues,
                grammar_status="insufficient_confidence",
                curriculum_status="lexically_unverified",
            )

        issues: list[str] = []
        warnings: list[str] = []
        tokens: list[TokenResult] = []
        diagnostic_reading_parts: list[str] = []
        new_terms: set[str] = set()

        # A kana-only headword is already its own reading. Prefer the exact JMdict
        # entry over UniDic's sometimes ambiguous segmentation (e.g. がくせい).
        if _is_kana_text(text.strip()) and not any(char.isspace() for char in text):
            exact_form = text.strip()
            if self.dictionary.contains(exact_form):
                is_known = exact_form in known
                if not is_known:
                    new_terms.add(exact_form)
                if len(new_terms) > max_new_terms:
                    issues.append(f"i_plus_one_exceeded:{len(new_terms)}:{max_new_terms}")
                return ValidationResult(
                    accepted=not issues,
                    issues=issues,
                    tokens=[TokenResult(exact_form, exact_form, exact_form, "kana", is_known)],
                    diagnostic_reading=exact_form,
                    grammar_status="unclassified",
                    curriculum_status="exceeds_i_plus_one"
                    if issues
                    else "known_terms_only"
                    if is_known
                    else "i_plus_one_new_terms",
                )

        tokenized_surface: list[str] = []
        raw_tokens = list(self.tagger(text))
        normalized_tokens: list[tuple[str, Any, str | None]] = []
        index = 0
        while index < len(raw_tokens):
            token = raw_tokens[index]
            feature = token.feature
            surface = token.surface
            pos = str(getattr(feature, "pos1", ""))
            if pos == "名詞":
                combined_surface = surface
                combined_reading = str(getattr(feature, "kana", "") or "")
                best_match: tuple[str, str, int] | None = None
                cursor = index + 1
                while cursor < len(raw_tokens):
                    next_token = raw_tokens[cursor]
                    next_feature = next_token.feature
                    if str(getattr(next_feature, "pos1", "")) not in {"名詞", "接尾辞"}:
                        break
                    combined_surface += next_token.surface
                    combined_reading += str(getattr(next_feature, "kana", "") or "")
                    if self.dictionary.contains(combined_surface):
                        best_match = (combined_surface, combined_reading, cursor)
                    cursor += 1
                if best_match is not None:
                    surface, combined_reading, last_index = best_match
                    normalized_tokens.append((surface, feature, combined_reading))
                    index = last_index + 1
                    continue
            normalized_tokens.append((surface, feature, None))
            index += 1

        # Keep the validation pipeline explicit. Each layer has a deliberately
        # narrow contract; none of them claims full sentence-level grammar.
        issues.extend(_validate_morphology(normalized_tokens))
        issues.extend(_validate_local_constructions(normalized_tokens))
        issues.extend(_validate_lexical_frames(normalized_tokens))

        for surface, feature, reading_override in normalized_tokens:
            tokenized_surface.append(surface)
            pos = str(getattr(feature, "pos1", ""))
            if not surface.strip():
                continue
            if pos in _NON_LEXICAL_POS:
                if _is_kana_text(surface):
                    is_known_kana = surface in known
                    if not self.dictionary.contains(surface) and not is_known_kana:
                        issues.append(f"unknown_word:{surface}")
                        tokens.append(TokenResult(surface, surface, "", pos, False))
                        continue
                    if not is_known_kana:
                        new_terms.add(surface)
                    tokens.append(TokenResult(surface, surface, surface, pos, is_known_kana))
                    diagnostic_reading_parts.append(surface)
                continue

            lemma = (
                surface
                if reading_override is not None
                else str(
                    getattr(feature, "orthBase", "") or getattr(feature, "lemma", "") or surface
                )
            )
            # Prefer UniDic's dictionary-form base over the surface spelling.
            # Some inflected verb stems are also independent dictionary entries
            # (e.g. 飲み as a noun), but here they belong to 飲む.
            candidates = list(dict.fromkeys((lemma, surface)))
            matched_form = next(
                (candidate for candidate in candidates if self.dictionary.contains(candidate)), None
            )
            if matched_form is None:
                issues.append(f"unknown_word:{surface}")
                tokens.append(TokenResult(surface, lemma, "", pos, False))
                continue

            allowed_readings = {
                _to_hiragana(reading) for reading in self.dictionary.readings_for(matched_form)
            }
            common_readings = {
                _to_hiragana(reading)
                for reading in self.dictionary.common_readings_for(matched_form)
            }
            is_dictionary_surface = matched_form == surface
            token_reading = str(
                reading_override or getattr(feature, "kana", "")
                if is_dictionary_surface
                else getattr(feature, "kanaBase", "")
            )
            normalized_reading = _to_hiragana(token_reading)
            reading_unverified = False
            if len(common_readings) > 1 and _KANJI_RE.search(surface):
                # JMdict records lexical readings, not a context-complete
                # disambiguation model. UniDic's single analysis can be a
                # plausible but non-intended choice (e.g. 今日 in a sentence).
                # Preserve lexical acceptance while refusing to present that
                # single analysis as a verified reading.
                warnings.append(f"reading_ambiguous:{surface}:{'/'.join(sorted(common_readings))}")
                normalized_reading = ""
                reading_unverified = True
            elif (
                len(common_readings) == 1
                and normalized_reading in allowed_readings
                and normalized_reading not in common_readings
            ):
                # Prefer the source's common reading over a rare lexical
                # variant selected by the morphological analyser.
                normalized_reading = next(iter(common_readings))
            if normalized_reading and normalized_reading not in allowed_readings:
                # UniDic can misread a compound that JMdict records as one
                # unambiguous lexical entry (e.g. 九時: UniDic きゅうじ, JMdict くじ).
                # Prefer the pinned dictionary only when it offers exactly one
                # reading; ambiguous entries still require a matching analysis.
                if reading_override is not None and len(allowed_readings) == 1:
                    normalized_reading = next(iter(allowed_readings))
                else:
                    entry_ids = self.dictionary.entry_ids_for(matched_form)
                    # Do not maintain a hand-written list of compounds such
                    # as 日本人. If JMdict has one exact entry with one gloss,
                    # lexical acceptance is safe while the analyser's
                    # conflicting compound reading remains explicitly
                    # unverified. Homographic entries are not covered by this
                    # fallback and still require an exact reading match.
                    has_unambiguous_meaning = (
                        reading_override is not None
                        and len(entry_ids) == 1
                        and len(self.dictionary.entry_glosses(next(iter(entry_ids)))) == 1
                    )
                    if has_unambiguous_meaning:
                        warnings.append(f"reading_unverified:{surface}:{normalized_reading}")
                        normalized_reading = ""
                        reading_unverified = True
                    else:
                        issues.append(
                            f"reading_mismatch:{surface}:{normalized_reading}:"
                            f"{'/'.join(sorted(allowed_readings))}"
                        )

            is_known = surface in known or matched_form in known or lemma in known
            if not is_known:
                new_terms.add(matched_form)
            tokens.append(TokenResult(surface, matched_form, normalized_reading, pos, is_known))

            if pos == "助詞" and surface in _PARTICLE_TTS:
                diagnostic_reading_parts.append(_PARTICLE_TTS[surface])
            else:
                pronunciation = str(
                    normalized_reading
                    if reading_override is not None and normalized_reading in allowed_readings
                    else reading_override
                    or getattr(feature, "kana", "")
                    or getattr(feature, "kanaBase", "")
                    or getattr(feature, "pron", "")
                    or ""
                )
                if not reading_unverified:
                    diagnostic_reading_parts.append(_to_hiragana(pronunciation))

        if len(new_terms) > max_new_terms:
            issues.append(f"i_plus_one_exceeded:{len(new_terms)}:{max_new_terms}")

        source_without_spaces = "".join(text.split())
        tokenized_without_spaces = "".join("".join(tokenized_surface).split())
        if tokenized_surface and tokenized_without_spaces != source_without_spaces:
            issues.append("uncovered_text")

        # UniDic intentionally omits some isolated kana from its lexical lattice.
        # A single kana already present in the learner's known set is still a valid
        # script item; arbitrary un-tokenized text must never pass silently.
        if not tokens:
            if text in known and _is_kana_text(text):
                tokens.append(TokenResult(text, text, text, "kana", True))
                diagnostic_reading_parts.append(text)
            else:
                issues.append("no_lexical_tokens")

        grammar_status, grammar_pattern_ids = _classify_grammar_patterns(
            normalized_tokens,
            issues,
            warnings,
            self.grammar_catalog,
            grammar_progress or {},
            course_level_rank,
        )
        curriculum_status = _curriculum_validation_status(tokens, issues)
        return ValidationResult(
            accepted=not issues,
            issues=issues,
            tokens=tokens,
            # UniDic output is useful for diagnostics, but is not a trusted TTS
            # source. Runtime speech must use authored, reviewed content.tts.
            tts="",
            warnings=warnings,
            diagnostic_reading="".join(diagnostic_reading_parts),
            grammar_status=grammar_status,
            curriculum_status=curriculum_status,
            grammar_pattern_ids=grammar_pattern_ids,
        )


def _classify_grammar_patterns(
    tokens: list[tuple[str, Any, str | None]],
    issues: list[str],
    warnings: list[str],
    catalog: Sequence[GrammarPattern],
    progress: Mapping[str, set[str]],
    course_level_rank: int,
) -> tuple[str, list[str]]:
    """Classify only exact catalogue matches; otherwise abstain."""
    matched_errors: list[str] = []
    for pattern in catalog:
        if pattern.classification != "known_error":
            continue
        if (
            _grammar_match(pattern.matcher, tokens)
            or any(
                issue.startswith(prefix) for issue in issues for prefix in pattern.issue_prefixes
            )
            or (
                pattern.matcher == "polite_verb_copula"
                and any(issue.startswith("nonstandard_polite_verb_copula:") for issue in issues)
            )
            or (
                pattern.id == "grammar:invalid-masu-attachment"
                and any(issue.startswith("invalid_masu_attachment:") for issue in issues)
            )
        ):
            matched_errors.append(pattern.id)
    if any(issue.startswith(_GRAMMAR_ERROR_PREFIXES) for issue in issues):
        # A known grammar issue is only given a catalogue identity when an
        # exact registered rule matched. Unknown legacy issue families abstain.
        if matched_errors:
            return "known_error", matched_errors
        return "insufficient_confidence", []
    matched_context_sensitive = [
        pattern.id
        for pattern in catalog
        if pattern.classification == "context_sensitive" and _grammar_match(pattern.matcher, tokens)
    ]
    if matched_context_sensitive:
        return "insufficient_confidence", matched_context_sensitive
    if issues or warnings:
        return "insufficient_confidence", []

    for pattern in catalog:
        if pattern.classification != "supported" or not _grammar_match(pattern.matcher, tokens):
            continue
        mastered_skills = progress.get(pattern.id, set())
        if set(pattern.required_skills).issubset(mastered_skills):
            return "known_and_studied", [pattern.id]
        if pattern.level_rank > course_level_rank:
            return "outside_course", [pattern.id]
        return "correct_unstudied", [pattern.id]
    return "unclassified", []


def _grammar_match(matcher: str, tokens: list[tuple[str, Any, str | None]]) -> bool:
    if matcher in {"none", "polite_verb_copula"}:
        return False
    visible = [
        (surface, feature)
        for surface, feature, _ in tokens
        if str(getattr(feature, "pos1", "")) not in _NON_LEXICAL_POS
    ]
    surfaces = [surface for surface, _ in visible]
    parts = [str(getattr(feature, "pos1", "")) for _, feature in visible]
    lemmas = [
        str(getattr(feature, "orthBase", "") or getattr(feature, "lemma", ""))
        for _, feature in visible
    ]
    if matcher == "polite_verb":
        return (
            len(visible) == 2
            and parts == ["動詞", "助動詞"]
            and lemmas[-1] == "ます"
            and surfaces[-1] == "ます"
        )
    if matcher in {"noun_copula", "copula_question"}:
        if matcher == "copula_question":
            if len(visible) not in {3, 5} or parts[-1] != "助詞" or surfaces[-1] != "か":
                return False
            visible = visible[:-1]
            surfaces = surfaces[:-1]
            parts = parts[:-1]
            lemmas = lemmas[:-1]
        base = (
            len(visible) == 2
            and parts[0] in {"名詞", "代名詞"}
            and parts[1] == "助動詞"
            and lemmas[1] == "です"
        ) or (
            len(visible) == 4
            and parts[0] in {"名詞", "代名詞"}
            and parts[1] == "助詞"
            and surfaces[1] == "は"
            and parts[2] == "名詞"
            and parts[3] == "助動詞"
            and lemmas[3] == "です"
        )
        if matcher == "noun_copula":
            return base
        return base
    if matcher == "i_adjective_na_noun":
        return any(
            parts[index] == "形容詞"
            and surfaces[index + 1] == "な"
            and parts[index + 1] == "助詞"
            and parts[index + 2] == "名詞"
            for index in range(max(0, len(visible) - 2))
        )
    if matcher in {"case_wo_iku", "case_de_iku", "case_de_sumu"}:
        particle = {"case_wo_iku": "を", "case_de_iku": "で", "case_de_sumu": "で"}[matcher]
        predicate = {"case_wo_iku": "行く", "case_de_iku": "行く", "case_de_sumu": "住む"}[matcher]
        return any(
            surfaces[index] == particle
            and parts[index] == "助詞"
            and lemmas[index + 1] == predicate
            for index in range(len(visible) - 1)
        )
    if matcher == "case_ni_benkyou":
        return any(
            surfaces[index] == "に"
            and parts[index] == "助詞"
            and lemmas[index + 1] == "勉強"
            and lemmas[index + 2] == "する"
            for index in range(len(visible) - 2)
        )
    if matcher == "stative_ga":
        stative_predicates = {"好き", "嫌い", "上手", "下手"}
        return any(
            surfaces[index] == "が"
            and parts[index] == "助詞"
            and lemmas[index + 1] in stative_predicates
            for index in range(len(visible) - 1)
        )
    if matcher == "i_adjective_ja_nai":
        return any(
            parts[index] == "形容詞"
            and surfaces[index + 1] in {"じゃ", "では"}
            and surfaces[index + 2] == "ない"
            for index in range(len(visible) - 2)
        )
    if matcher == "no_before_verb":
        return any(
            surfaces[index] == "の" and parts[index] == "助詞" and parts[index + 1] == "動詞"
            for index in range(len(visible) - 1)
        )
    if matcher == "past_time_present":
        past_time_words = {"昨日", "おととい", "先週", "先月", "去年", "一昨日"}
        has_past_time = any(surface in past_time_words for surface in surfaces)
        has_non_past_verb = any(
            part == "動詞"
            and not any(marker in str(getattr(feature, "cForm", "")) for marker in ("過去",))
            for part, (_, feature) in zip(parts, visible, strict=True)
        )
        return has_past_time and has_non_past_verb
    return False


def _curriculum_validation_status(tokens: list[TokenResult], issues: list[str]) -> str:
    if any(
        issue.startswith(
            ("unknown_word:", "uncovered_text", "no_lexical_tokens", "reading_mismatch:")
        )
        for issue in issues
    ):
        return "lexically_unverified"
    if any(issue.startswith("i_plus_one_exceeded:") for issue in issues):
        return "exceeds_i_plus_one"
    if any(not token.known for token in tokens):
        return "i_plus_one_new_terms"
    return "known_terms_only"


def _validate_morphology(tokens: list[tuple[str, Any, str | None]]) -> list[str]:
    """Validate the supported subset of inflection and auxiliary attachment."""
    return _validate_auxiliary_sequences(tokens)


def _validate_auxiliary_sequences(tokens: list[tuple[str, Any, str | None]]) -> list[str]:
    """Reject a small set of unambiguously malformed beginner verb endings.

    UniDic identifies conjugation forms but does not itself judge whether an
    auxiliary can attach to the preceding form. Keep this deliberately narrow:
    uncertain particle/argument structure belongs to a later syntax layer.
    """
    issues: list[str] = []
    for index, (surface, feature, _) in enumerate(tokens):
        lemma = str(getattr(feature, "orthBase", "") or getattr(feature, "lemma", ""))
        if (
            lemma
            not in {
                "ます",
                "ない",
                "た",
                "です",
                "たい",
                "られる",
                "れる",
                "せる",
                "させる",
                "て",
                "ば",
            }
            or index == 0
        ):
            continue

        previous_surface, previous_feature, _ = tokens[index - 1]
        previous_lemma = str(
            getattr(previous_feature, "orthBase", "") or getattr(previous_feature, "lemma", "")
        )
        previous_pos = str(getattr(previous_feature, "pos1", ""))
        previous_form = str(getattr(previous_feature, "cForm", ""))
        previous_conjugation = str(getattr(previous_feature, "cType", ""))

        if lemma == "ます":
            if previous_pos != "動詞" or not previous_form.startswith("連用形"):
                issues.append(f"invalid_masu_attachment:{previous_surface}{surface}")
        elif lemma == "ない" and previous_pos == "動詞":
            if not previous_form.startswith("未然形"):
                issues.append(f"invalid_nai_attachment:{previous_surface}{surface}")
        elif lemma == "たい" and previous_pos == "動詞":
            if not previous_form.startswith("連用形"):
                issues.append(f"invalid_tai_attachment:{previous_surface}{surface}")
        elif lemma in {"られる", "れる"} and previous_pos == "動詞":
            if not previous_form.startswith("未然形"):
                issues.append(f"invalid_passive_attachment:{previous_surface}{surface}")
        elif lemma in {"せる", "させる"} and previous_pos == "動詞":
            required_form = "未然形" if "五段" in previous_conjugation else "連用形"
            if not previous_form.startswith(required_form):
                issues.append(f"invalid_causative_attachment:{previous_surface}{surface}")
        elif lemma == "た":
            if previous_pos == "動詞" and not previous_form.startswith("連用形"):
                issues.append(f"invalid_past_attachment:{previous_surface}{surface}")
            elif previous_lemma == "ます" and not previous_form.startswith("連用形"):
                issues.append(f"invalid_polite_past_attachment:{previous_surface}{surface}")
            elif previous_lemma in {"ない", "です"} and not previous_form.startswith("連用形"):
                issues.append(f"invalid_auxiliary_past_attachment:{previous_surface}{surface}")
            if previous_lemma == "です" and index >= 2:
                before_copula = tokens[index - 2][1]
                if str(getattr(before_copula, "pos1", "")) == "形容詞":
                    issues.append(f"invalid_i_adjective_past_copula:{previous_surface}{surface}")
        elif lemma == "て" and previous_pos == "動詞":
            if not previous_form.startswith("連用形"):
                issues.append(f"invalid_te_attachment:{previous_surface}{surface}")
        elif lemma == "ば" and previous_pos == "動詞":
            if not previous_form.startswith("仮定形"):
                issues.append(f"invalid_ba_attachment:{previous_surface}{surface}")
        elif lemma == "です" and previous_lemma == "ます":
            issues.append(f"nonstandard_polite_verb_copula:{previous_surface}{surface}")
        elif lemma == "です" and previous_lemma == "ぬ" and index >= 2:
            before_negative = tokens[index - 2][1]
            if str(
                getattr(before_negative, "orthBase", "") or getattr(before_negative, "lemma", "")
            ) == "ます" and all(
                str(getattr(trailing_feature, "pos1", "")) in _NON_LEXICAL_POS
                for _, trailing_feature, _ in tokens[index + 1 :]
            ):
                issues.append(f"nonstandard_polite_verb_copula:{previous_surface}{surface}")
        elif lemma == "です" and previous_lemma in {"た", "だ"}:
            before_past = tokens[index - 2][1] if index >= 2 else None
            before_past_pos = str(getattr(before_past, "pos1", ""))
            if previous_lemma == "だ" or before_past_pos != "形容詞":
                issues.append(f"nonstandard_past_copula:{previous_surface}{surface}")
        elif lemma == "です" and previous_pos == "形容詞":
            if previous_form.startswith("連用形"):
                issues.append(f"invalid_adjective_copula:{previous_surface}{surface}")
        elif lemma == "です" and previous_pos == "動詞":
            issues.append(f"nonstandard_verb_copula:{previous_surface}{surface}")

    return issues


def _validate_local_constructions(tokens: list[tuple[str, Any, str | None]]) -> list[str]:
    """Validate adjacent particle and predicate patterns without semantic parsing."""
    return [
        *_validate_repeated_particles(tokens),
        *_validate_adjacent_wa_ga_particles(tokens),
        *_validate_particle_constructions(tokens),
        *_validate_adjective_attributive(tokens),
    ]


def _validate_adjective_attributive(
    tokens: list[tuple[str, Any, str | None]],
) -> list[str]:
    """Reject the high-confidence i-adjective + な + noun misuse."""
    issues: list[str] = []
    for (adjective, adjective_feature, _), (particle, particle_feature, _), (
        noun,
        noun_feature,
        _,
    ) in zip(tokens, tokens[1:], tokens[2:], strict=False):
        if (
            str(getattr(adjective_feature, "pos1", "")) == "形容詞"
            and particle == "な"
            and str(getattr(particle_feature, "pos1", "")) == "助詞"
            and str(getattr(noun_feature, "pos1", "")) == "名詞"
        ):
            issues.append(f"invalid_i_adjective_na_attributive:{adjective}{particle}{noun}")
    return issues


def _validate_repeated_particles(tokens: list[tuple[str, Any, str | None]]) -> list[str]:
    """Reject immediately repeated core particles without judging their semantics."""
    issues: list[str] = []
    core_particles = {"は", "が", "を", "に", "で", "へ", "の", "と"}
    for previous, current in zip(tokens, tokens[1:], strict=False):
        previous_surface, previous_feature, _ = previous
        surface, feature, _ = current
        if (
            previous_surface == surface
            and surface in core_particles
            and str(getattr(previous_feature, "pos1", "")) == "助詞"
            and str(getattr(feature, "pos1", "")) == "助詞"
        ):
            issues.append(f"repeated_particle:{surface}{surface}")
    return issues


def _validate_adjacent_wa_ga_particles(tokens: list[tuple[str, Any, str | None]]) -> list[str]:
    """Flag an immediately adjacent は/が particle pair without semantic inference."""
    issues: list[str] = []
    for previous, current in zip(tokens, tokens[1:], strict=False):
        previous_surface, previous_feature, _ = previous
        surface, feature, _ = current
        if (
            {previous_surface, surface} == {"は", "が"}
            and previous_surface != surface
            and str(getattr(previous_feature, "pos1", "")) == "助詞"
            and str(getattr(feature, "pos1", "")) == "助詞"
        ):
            issues.append(f"adjacent_wa_ga_particles:{previous_surface}{surface}")
    return issues


def _validate_particle_constructions(tokens: list[tuple[str, Any, str | None]]) -> list[str]:
    """Check a few high-confidence particle/predicate constructions.

    This is intentionally not a general case-frame parser. In particular, it
    does not infer a verb's arguments from meaning: particles such as が and を
    can have several grammatical roles depending on the predicate and context.
    """
    issues: list[str] = []
    case_particles = {"に", "へ"}
    stative_predicates = {"好き", "嫌い", "上手", "下手"}
    copulas = {"です", "だ"}
    for index, (surface, feature, _) in enumerate(tokens):
        if (
            surface in case_particles
            and str(getattr(feature, "pos1", "")) == "助詞"
            and str(getattr(feature, "pos2", "")) == "格助詞"
            and index + 1 < len(tokens)
        ):
            next_surface, next_feature, _ = tokens[index + 1]
            if (
                next_surface in case_particles
                and str(getattr(next_feature, "pos1", "")) == "助詞"
                and str(getattr(next_feature, "pos2", "")) == "格助詞"
            ):
                issues.append(f"incompatible_case_particle_sequence:{surface}{next_surface}")

        if surface != "好き" and surface not in stative_predicates:
            continue
        if index < 1 or index + 1 >= len(tokens):
            continue

        previous_surface, previous_feature, _ = tokens[index - 1]
        next_surface, next_feature, _ = tokens[index + 1]
        previous_is_object_marker = (
            previous_surface == "を"
            and str(getattr(previous_feature, "pos1", "")) == "助詞"
            and str(getattr(previous_feature, "pos2", "")) == "格助詞"
        )
        if (
            previous_is_object_marker
            and next_surface in copulas
            and str(getattr(next_feature, "pos1", "")) == "助動詞"
        ):
            issues.append(f"invalid_wo_stative_predicate:{previous_surface}{surface}{next_surface}")

    return issues


def _validate_lexical_frames(tokens: list[tuple[str, Any, str | None]]) -> list[str]:
    """Apply a small explicit lexical blocklist, not a general valency model.

    These predicates do not ordinarily take を as their preceding case marker.
    The check is intentionally lexical and local; it does not infer arguments
    from meaning or attempt to validate unrestricted verb-particle relations.
    """
    issues: list[str] = []
    disallow_wo_before_verbs = {"会う", "乗る", "入る"}
    for index, (surface, feature, _) in enumerate(tokens):
        lemma = str(getattr(feature, "orthBase", "") or getattr(feature, "lemma", ""))
        if lemma not in disallow_wo_before_verbs or str(getattr(feature, "pos1", "")) != "動詞":
            continue
        if index == 0:
            continue
        previous_surface, previous_feature, _ = tokens[index - 1]
        if (
            previous_surface == "を"
            and str(getattr(previous_feature, "pos1", "")) == "助詞"
            and str(getattr(previous_feature, "pos2", "")) == "格助詞"
        ):
            issues.append(f"invalid_wo_verb_frame:{previous_surface}{surface}")
    return issues
