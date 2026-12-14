from pathlib import Path
from typing import Dict, List


def parse_markdown_sops(folder_path: str = "docs/sops") -> List[Dict]:
    """Parse SOP Markdown files into one chunk per section heading."""
    chunks = []
    folder = Path(folder_path)

    for md_file in sorted(folder.glob("*.md")):
        sop_id = md_file.stem
        content = md_file.read_text(encoding="utf-8")

        for idx, section in enumerate(content.split("\n## ")[1:], 1):
            lines = section.strip().split("\n", 1)
            section_title = lines[0].strip()
            section_body = lines[1].strip() if len(lines) > 1 else ""

            chunks.append(
                {
                    "chunk_id": f"{sop_id}-S{idx}",
                    "sop_id": sop_id,
                    "section": section_title,
                    "content": section_body,
                }
            )

    return chunks
