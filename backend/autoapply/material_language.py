"""Applicant document phrases and parsing rules, shared by generation and its independent verifier."""

import json
from pathlib import Path

# Document language can differ from the interface language. Recognise all three in the same file.
LANGUAGE = json.loads((Path(__file__).parent / "templates/application/language.json").read_text(encoding="utf-8"))
