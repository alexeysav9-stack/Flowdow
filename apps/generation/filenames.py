import os
import re


def sanitize_filename(name: str, fallback: str = "document") -> str:
    """Removes filesystem-unsafe characters to prevent path traversal or broken filenames."""
    cleaned = re.sub(r'[\x00-\x1f\\/*?:"<>|]', "", name)
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    cleaned = re.sub(r"\s+", "_", cleaned).strip(" ._")
    return cleaned[:80] or fallback


def deduplicate_zip_arcname(base_name: str, seen_names: set[str]) -> str:
    """Ensures every entry inside a batch ZIP archive has a unique filename."""
    clean_base = os.path.basename(base_name) or "document.docx"
    stem, ext = os.path.splitext(clean_base)
    candidate = clean_base
    suffix_idx = 2
    while candidate in seen_names:
        candidate = f"{stem}_{suffix_idx}{ext}"
        suffix_idx += 1
    seen_names.add(candidate)
    return candidate
