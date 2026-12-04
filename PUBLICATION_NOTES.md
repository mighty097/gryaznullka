# Public GitHub snapshot

This repository is a **source-only public snapshot** of Japanese Sensei. It is not
a complete, independently buildable Japanese course. The full local working copy
retains the A0 course and evaluation assets; they are intentionally not mirrored
here until the relevant rights and privacy decisions are resolved.

## Files withheld from this public snapshot

- `content/levels/a0/*.yaml` and `content/grammar/catalog.yaml`: original course
  explanations, prompts, examples and exercises have no selected distribution
  licence. Vocabulary units also contain JMdict-derived Japanese fields, while
  the licence status of particular Russian gloss formulations/adaptations remains
  unresolved. `ATTRIBUTION.md` records the open questions; this publication makes
  no legal determination and changes no licence.
- `eval/`: benchmark/validator datasets, gold answers and generated model reports
  are omitted. These contain original language examples and evaluation material
  for which no separate distribution licence has been selected; generated local
  results are not release assets.
- `docs/SPEC.md`: the authoritative local product specification is preserved in
  the owner's working copy but is not published because it contains personal
  information.
- `docs/A0_REVIEW_2026-12-04.md`,
  `docs/A0_TEACHER_REVIEW_PACKAGE_2026-12-04.md`,
  `IMPLEMENTATION_HANDOFF_2026-12-03.md` and `docs/archive/`: these are local review
  or historical handoff materials tied to withheld course content and/or
  user-specific database state.
- `docs/STATUS.md`, `docs/TRACEABILITY_2026-12-04.md`,
  `docs/EXPERT_AUDIT_RECONCILIATION_2026-12-04.md`, `PROJECT_STATUS.md`,
  `QWEN_TASK.md` and `UPGRADE_NOTES.md`: internal working history, audit notes,
  implementation prompts or local operational context; they are not public release
  documentation.
- `data/`, SQLite databases and sidecars, learner backups, downloaded JMdict
  archives/databases, `.env`, `.venv`, caches, temporary files and other generated
  local artifacts are not part of the public tree.

## Build and CI boundary

The Python source, build tools, schemas, tests and technical documentation are
published. The course YAML and benchmark data required by five test modules are
withheld, so GitHub Actions runs a **source-only no-skips suite** and explicitly
excludes:

- `tests/test_a0_content.py`
- `tests/test_learning_journey_integration.py`
- `tests/test_benchmark.py`
- `tests/test_validator_eval.py`
- `tests/test_grammar_catalog.py`

Three additional integration cases in `test_lesson_runner.py` and
`test_model_gateway.py` are deselected because they assert behavior from the
withheld authored grammar catalogue. The remaining runner and gateway tests run
against synthetic fixtures and the catalogue-free source snapshot.

Internal status, traceability and audit-reconciliation documents under `docs/`
are retained locally rather than published; they contain working-tree history
and internal review context. The README therefore links only to this
publication-boundary note, not to local-only audit documents.

The full local suite is run separately against the owner's complete working copy.
The public snapshot cannot compile or teach the A0 course until authorised course
content is supplied. No hosted Actions result is implied by this note.

The repository remains public, but this upload does not select or alter a licence
for the code or original educational material. `LicenseRef-Proprietary` and the
JMdict/EDRDG ShareAlike questions remain open for the rights holder and, if needed,
qualified legal review. No legal advice or licence grant is made here.
