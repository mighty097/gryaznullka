# Dictionary data attribution

Japanese Sensei uses JMdict data compiled by the Electronic Dictionary Research and
Development Group (EDRDG). The local SQLite dictionary is derived from the
`jmdict-simplified` JSON export, which is a conversion of JMdict data.

- Dictionary project: https://www.edrdg.org/wiki/index.php/JMdict-EDICT_Dictionary_Project
- EDRDG licence statement: https://www.edrdg.org/edrdg/licence.html
- Data licence: Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0), as stated
  by the current EDRDG licence page.
- JSON export and conversion project: https://github.com/scriptin/jmdict-simplified
- Imported release: `3.6.2+20261201004531`, dictionary data dated `2026-11-30`.
- Source archive SHA-256: `b3079eb97f7fd08d29988d52a64aedc62b224fe9d6ed32084e885eef1dea1dbf`.
- The EDRDG licence covers the Japanese and English components of JMdict; other
  translation languages are separately copyrighted by their respective compilers.
  Sensei therefore imports Japanese lexical forms/readings and English glosses only.
  Russian explanations and meanings in the course are authored independently.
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

Attribution notice for this project:

> This application uses JMdict dictionary data. JMdict is the property of the
> Electronic Dictionary Research and Development Group (EDRDG). The data is used
> under the Creative Commons Attribution-ShareAlike 4.0 licence. The JMdict data
> was converted to JSON by the jmdict-simplified project.
