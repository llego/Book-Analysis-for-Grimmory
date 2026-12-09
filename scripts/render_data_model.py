"""Render DATA_MODEL.md's Mermaid entities as a local, dependency-free SVG.

Run after changing the data model. Update POSITIONS and RELATIONSHIPS when
adding entities or relationships; the checks intentionally fail on drift.
"""

from html import escape
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "DATA_MODEL.md"
OUTPUT = ROOT / "web" / "static" / "data-model.svg"

POSITIONS = {
    "LIBRARY_ANALYSIS_BATCH": (30, 40),
    "LIBRARY_ANALYSIS_ITEM": (365, 40),
    "ANALYSIS_RUN": (700, 40),
    "ANALYSIS_RESULT": (700, 450),
    "AUTHOR": (30, 450),
    "ANALYSIS_RUN_AUTHOR": (365, 450),
    "BOOK_WORD": (365, 740),
    "WORD": (30, 740),
    "BOOK_WORD_FORM": (700, 760),
    "WORD_FORM": (30, 1040),
    "DISTINCTIVE_BASELINE_WORD": (365, 1250),
    "DISTINCTIVE_BASELINE": (700, 1250),
    "DICTIONARY_SOURCE": (30, 1500),
    "DICTIONARY_ENTRY": (365, 1500),
}
WIDTH = 280
HEIGHT = 1900

# Each path runs between table edges; endpoint labels show the cardinality at
# that end. Keep these relationships in sync with the Mermaid lines.
RELATIONSHIPS = {
    ("LIBRARY_ANALYSIS_BATCH", "LIBRARY_ANALYSIS_ITEM"): ("M310 125 H365", "1", 315, 115, "0..*", 337, 115),
    ("ANALYSIS_RUN", "LIBRARY_ANALYSIS_ITEM"): ("M700 125 H645", "0..1", 663, 115, "0..*", 642, 145),
    ("ANALYSIS_RUN", "ANALYSIS_RESULT"): ("M840 324 V450", "1", 848, 348, "0..*", 848, 440),
    ("ANALYSIS_RUN", "ANALYSIS_RUN_AUTHOR"): ("M750 324 V395 H505 V450", "1", 755, 348, "0..*", 510, 440),
    ("AUTHOR", "ANALYSIS_RUN_AUTHOR"): ("M310 510 H365", "1", 315, 500, "0..*", 337, 500),
    ("ANALYSIS_RUN", "BOOK_WORD"): ("M980 260 H1000 V700 H505 V740", "1", 984, 250, "0..*", 512, 730),
    ("WORD", "BOOK_WORD"): ("M310 795 H365", "1", 315, 785, "0..*", 337, 785),
    ("WORD", "WORD_FORM"): ("M170 880 V1040", "1", 178, 898, "0..*", 178, 1030),
    ("BOOK_WORD", "BOOK_WORD_FORM"): ("M645 815 H700", "1", 650, 805, "0..*", 672, 805),
    ("WORD_FORM", "BOOK_WORD_FORM"): ("M310 1095 H840 V882", "1", 315, 1085, "0..*", 848, 899),
    ("DISTINCTIVE_BASELINE", "DISTINCTIVE_BASELINE_WORD"): (
        "M700 1310 H645", "1", 663, 1300, "0..*", 642, 1330,
    ),
    ("DICTIONARY_SOURCE", "DICTIONARY_ENTRY"): (
        "M310 1560 H365", "1", 315, 1550, "0..*", 337, 1550,
    ),
}


def render() -> str:
    source = SOURCE.read_text(encoding="utf-8").split("```mermaid\n", 1)[1].split("```", 1)[0]
    entities: dict[str, list[str]] = {}
    relationships = set()
    current = None
    for line in source.splitlines():
        opening = re.fullmatch(r"\s*([A-Z_]+)\s*\{\s*", line)
        if opening:
            current = opening.group(1)
            entities[current] = []
        elif line.strip() == "}":
            current = None
        elif current and line.strip():
            entities[current].append(line.strip())
        else:
            relation = re.match(r"\s*([A-Z_]+)\s+[|o{}-]+\s+([A-Z_]+)\s*:", line)
            if relation:
                relationships.add((relation.group(1), relation.group(2)))
    if set(entities) != set(POSITIONS) or relationships != set(RELATIONSHIPS):
        raise ValueError("Update the SVG layout for the changed data-model entities or relationships.")

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1020 {HEIGHT}" role="img" aria-labelledby="title desc">',
        '<title id="title">Companion database entity-relationship diagram</title>',
        '<desc id="desc">Each column name is followed by its data type and any key markers. Primary and foreign keys connect analysis runs, library jobs, authors, words, forms, shared distinctive-word baselines, and imported dictionary definitions. Numbers indicate cardinality.</desc>',
        f'<rect width="1020" height="{HEIGHT}" fill="#141518"/>',
        '<g fill="none" stroke="#a4a1a0" stroke-width="2">',
    ]
    for path, *_ in RELATIONSHIPS.values():
        lines.append(f'<path d="{path}"/>')
    lines.append('</g><g fill="#d7a665" font-family="sans-serif" font-size="12">')
    for _, first, x1, y1, second, x2, y2 in RELATIONSHIPS.values():
        lines.extend([f'<text x="{x1}" y="{y1}">{first}</text>', f'<text x="{x2}" y="{y2}">{escape(second)}</text>'])
    lines.append('</g>')
    for name, fields in entities.items():
        x, y = POSITIONS[name]
        height = 50 + len(fields) * 18
        lines.extend([
            f'<rect x="{x}" y="{y}" width="{WIDTH}" height="{height}" rx="8" fill="#1e1f23" stroke="#676166"/>',
            f'<path d="M{x} {y + 35} H{x + WIDTH}" stroke="#676166"/>',
            f'<text x="{x + 12}" y="{y + 23}" fill="#d7a665" font-family="sans-serif" font-weight="bold" font-size="13">{escape(name.lower())}</text>',
        ])
        for index, field in enumerate(fields):
            data_type, column_name, *markers = field.split(maxsplit=2)
            keys = f' <tspan fill="#d7a665">{escape(markers[0])}</tspan>' if markers else ""
            lines.append(
                f'<text x="{x + 12}" y="{y + 55 + index * 18}" fill="#f3f0e9" font-family="monospace" font-size="12">'
                f'{escape(column_name)}: <tspan fill="#8ec5de">{escape(data_type)}</tspan>{keys}</text>'
            )
    lines.append('</svg>')
    return "\n".join(lines) + "\n"


def main() -> None:
    svg = render()
    if "--check" in sys.argv:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != svg:
            raise SystemExit("The data-model SVG is out of date; run scripts/render_data_model.py.")
    else:
        OUTPUT.write_text(svg, encoding="utf-8")


if __name__ == "__main__":
    main()
