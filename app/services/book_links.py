"""Place reviewed references only on the exact PDF editions they describe."""
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=1)
def _catalogue():
    return json.loads(Path(__file__).with_name("empower_book_links.json").read_text(encoding="utf-8"))


def book_references(document, numbers):
    if document is None:
        return {}
    pages = _catalogue().get(document.uploaded_file.sha256, {})
    return {number: pages[str(number)] for number in numbers if str(number) in pages}


def reference_target_anchor(source_checksum, source_page, index):
    return f"book-destination-{source_checksum[:12]}-{source_page}-{index}"


def book_reference_targets(document, numbers):
    """Return exact in-page destinations referenced by other reviewed books."""
    if document is None:
        return {}
    checksum = document.uploaded_file.sha256
    allowed = set(numbers)
    result = defaultdict(list)
    for source_checksum, source_pages in _catalogue().items():
        for source_page, references in source_pages.items():
            for index, reference in enumerate(references, 1):
                if len(reference) != 12:
                    continue
                _, target_checksum, target_page, _, _, _, _, _, x, y, width, height = reference
                if target_checksum != checksum or target_page not in allowed:
                    continue
                result[target_page].append(dict(
                    anchor=reference_target_anchor(source_checksum, int(source_page), index),
                    x=x, y=y, width=width, height=height,
                ))
    return dict(result)


def book_links(document, numbers, resolve):
    """Resolve destinations through the caller's role and publication scope."""
    result = defaultdict(list)
    for number, references in book_references(document, numbers).items():
        for index, reference in enumerate(references, 1):
            kind, checksum, target, printed, x, y, width, height = reference[:8]
            target_anchor = (reference_target_anchor(document.uploaded_file.sha256, number, index)
                             if len(reference) == 12 else None)
            href = resolve(kind, checksum, target, target_anchor)
            if href:
                result[number].append(dict(
                    anchor=f"book-reference-{number}-{index}", href=href, kind=kind,
                    printed=printed, x=x, y=y, width=width, height=height,
                ))
    return result
