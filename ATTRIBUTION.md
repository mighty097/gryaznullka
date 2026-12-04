# Dictionary data attribution

Japanese Sensei uses JMdict data compiled by the Electronic Dictionary Research and
Development Group (EDRDG). The local SQLite dictionary is derived from the
`jmdict-simplified` JSON export, which is a conversion of JMdict data.

- Dictionary project: https://www.edrdg.org/wiki/index.php/JMdict-EDICT_Dictionary_Project
- EDRDG licence statement: https://www.edrdg.org/edrdg/licence.html
- Data licence: Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0), as stated
  by the current EDRDG licence page.
- JSON export and conversion project: https://github.com/scriptin/jmdict-simplified
- The `jmdict-simplified` project distinguishes its converted JMdict data (which
  remains under the EDRDG dictionary licence) from its converter source code and
  other project files (CC BY-SA 4.0). Sensei downloads the published JSON data
  archive and does not copy the converter source code into this repository.
- Imported release: `3.6.2+20261201004531`, dictionary data dated `2026-11-30`.
- Source archive SHA-256: `b3079eb97f7fd08d29988d52a64aedc62b224fe9d6ed32084e885eef1dea1dbf`.
- The EDRDG licence covers the Japanese and English components of JMdict; other
  translation languages are separately copyrighted by their respective compilers.
  Sensei imports Japanese lexical forms/readings and English glosses only. Russian
  explanations and answer wording are written by the project authors, using the
  English glosses as a reference. Whether particular Russian formulations or
  selected gloss-derived meanings constitute adaptations for licence purposes has
  not been legally determined.
- Local copies of the EDRDG licence statement and CC BY-SA 4.0 legal code are in
  `licenses/EDRDG-GENERAL-DICTIONARY-LICENCE.html` and `licenses/CC-BY-SA-4.0.html`.

## Monthly dictionary update

The EDRDG licence requires applications using JMdict to have a procedure for
regular updates and specifies at least monthly updates. To update the local data:

```bash
python tools/download_dictionary.py --latest
python tools/build_dictionary.py
python tools/build_content.py
```

The downloader reads the latest `jmdict-simplified` GitHub release metadata and
verifies the asset SHA-256 before replacing the local archive. After an update,
record the new release tag, dictionary date and checksum in this file. The SQLite
database stores the imported release and checksum in `dictionary_meta`.

The dictionary is provided without warranty. It is a lexical reference, not a
substitute for editorial review by a Japanese teacher or native speaker.

## Project code and original educational content

The Python package metadata currently declares `LicenseRef-Proprietary` in
`pyproject.toml`. There is no root `LICENSE` file, and this metadata alone does not
identify a copyright holder, grant terms, or the intended scope of that label.
No code licence decision is recorded here.

The original Russian explanations, prompts, examples, exercise design and other
pedagogical material are separate from the imported JMdict dataset. No separate
licence for that original educational content has been selected. In A0 YAML,
`source.license` identifies the cited source material; it must not be read as a
licence declaration for every authored field in the same YAML file. In particular,
`JMdict/EDRDG licence` identifies the underlying dictionary source and does not
assert that the Russian wording is EDRDG-authored or that the whole unit is
licensed under one undifferentiated licence.

The code, original educational content, and JMdict-derived data must therefore be
tracked and reviewed as three distinct licensing scopes. No licence was changed
by this documentation update. The appropriate rights holder and, if needed,
qualified legal advice must determine the final terms before redistribution.

## KANJIDIC2 (not currently imported)

KANJIDIC2 is not part of the current A0 runtime because the authored A0 units do
not include kanji units. When kanji units are introduced, import KANJIDIC2 as a
separate read-only resource and preserve the EDRDG attribution and CC BY-SA 4.0
licence materials. Do not copy SKIP codes into the project unless their separate
CC BY-NC-SA conditions are also satisfied. The legacy `jlpt` field in KANJIDIC2
uses the pre-2010 four-level system; it must not be presented as an official N1–N5
kanji list.

- KANJIDIC2 project and XML fields: https://www.edrdg.org/wiki/KANJIDIC_Project.html
- EDRDG general dictionary licence and special KANJIDIC conditions:
  https://www.edrdg.org/edrdg/licence.html

Attribution notice for this project:

> This application uses JMdict dictionary data. JMdict is the property of the
> Electronic Dictionary Research and Development Group (EDRDG). The data is used
> under the Creative Commons Attribution-ShareAlike 4.0 licence. The JMdict data
> was converted to JSON by the jmdict-simplified project.
