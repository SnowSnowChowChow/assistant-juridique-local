from __future__ import annotations

import re
from collections.abc import Sequence

from app.providers.interfaces import Evidence

CITATION_RE = re.compile(r"\[(S\d+)\]")
HEADING_RE = re.compile(r"^#{1,6}\s+(.+)$")
BOLD_HEADING_RE = re.compile(r"^\*\*(.+?)\*\*\s*(.*)$")
NO_SOURCE_WARNING = "Je ne dispose pas d'une source suffisamment fiable pour confirmer ce point."
SUBSTANTIVE_SECTIONS = ("règle", "textes", "jurisprudence", "analyse", "application", "conclusion")
NON_LEGAL_BLOCKS = (
    "mode de démonstration local",
    "le serveur qwen",
    "configurez llama.cpp",
    "validation humaine",
    "les sources récupérées sont présentées",
)


def citation_keys(text: str) -> set[str]:
    # Une référence reproduite dans un passage brut n'est pas une citation
    # ajoutée par l'assistant. Les clôtures plus courtes internes au passage
    # ne peuvent pas fermer la barrière qui le contient.
    outside_passages = re.sub(
        r"(?ms)^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$", "", text,
    )
    return set(CITATION_RE.findall(outside_passages))


def _substantive_blocks(text: str) -> list[str]:
    section_is_substantive = False
    result: list[str] = []
    for raw_block in re.split(r"\n\s*\n", text):
        block = raw_block.strip()
        if not block:
            continue
        lines = block.splitlines()
        heading = HEADING_RE.match(lines[0].strip())
        if heading:
            title = heading.group(1).casefold()
            section_is_substantive = any(word in title for word in SUBSTANTIVE_SECTIONS)
            prose = "\n".join(lines[1:]).strip()
        else:
            bold_heading = BOLD_HEADING_RE.match(lines[0].strip())
            if bold_heading:
                title = bold_heading.group(1).casefold()
                section_is_substantive = any(word in title for word in SUBSTANTIVE_SECTIONS)
                prose = "\n".join([bold_heading.group(2).strip(), *lines[1:]]).strip()
            else:
                prose = block
        normalized = prose.casefold()
        if (
            section_is_substantive
            and len(prose) >= 30
            and NO_SOURCE_WARNING.casefold() not in normalized
            and not any(value in normalized for value in NON_LEGAL_BLOCKS)
        ):
            result.append(block)
    return result


def validate_citations(text: str, evidence: Sequence[Evidence]) -> tuple[bool, set[str]]:
    allowed = {item.id for item in evidence}
    used = citation_keys(text)
    invalid = used - allowed
    if invalid:
        return False, invalid
    substantive = _substantive_blocks(text)
    # Une salutation ou une question sur le fonctionnement de l'outil n'est pas
    # une affirmation juridique et ne doit pas être rejetée parce que le RAG a
    # trouvé des extraits dans l'historique de recherche.
    if evidence and substantive and not used:
        return False, set()
    if any(not citation_keys(block) for block in substantive):
        return False, set()
    return True, set()


def fail_closed(text: str, evidence: Sequence[Evidence]) -> str:
    allowed = {item.id for item in evidence}
    substantive = set(_substantive_blocks(text))
    output: list[str] = []
    for raw_block in re.split(r"\n\s*\n", text):
        block = raw_block.strip()
        if not block:
            continue
        keys = citation_keys(block)
        must_replace = bool(keys - allowed) or (block in substantive and not keys)
        if must_replace:
            lines = block.splitlines()
            if HEADING_RE.match(lines[0].strip()):
                output.extend((lines[0].strip(), NO_SOURCE_WARNING))
            else:
                output.append(NO_SOURCE_WARNING)
        else:
            output.append(block)
    cleaned = "\n\n".join(output).strip()
    if NO_SOURCE_WARNING not in cleaned:
        cleaned += f"\n\n## Incertitudes\n\n{NO_SOURCE_WARNING}"
    return cleaned
