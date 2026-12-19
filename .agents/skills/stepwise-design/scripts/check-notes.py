"""Check the Stepwise dependency index and numbered batches offline."""
from pathlib import Path
import re

root = Path(__file__).resolve().parents[1]
refs = root / "references"
links = re.findall(r'\]\((\.\./upstream/[^)]+/SKILL.md)\)', (refs / "dependencies.md").read_text())
installed = set((root / "upstream").rglob("SKILL.md"))
if len(links) != 45 or {(refs / link).resolve() for link in links} != installed:
    raise SystemExit("Dependency index differs from the 45 installed skills")
index = (refs / "design-notes.md").read_text()
seen = set()
batches = sorted((refs / "batches").glob("*.md"))
if not batches:
    raise SystemExit("Missing design notes")
for number, path in enumerate(batches, 1):
    # Context links can repeat across studies. Count only submitted sources.
    entries = path.read_text().split("\n## ")[1:]
    ids = re.findall(r'https://x.com/\w+/status/(\d+)', "\n".join(entry.split("\n\n")[1] for entry in entries))
    label = f"{number:03}"
    row = f"| [{label}](batches/{label}.md) | {len(ids)} |"
    if path.stem != label or row not in index or not ids or len(ids) != len(entries):
        raise SystemExit(f"Check index and source count for {path.name}")
    if seen.intersection(ids) or len(set(ids)) != len(ids):
        raise SystemExit(f"Duplicate source in {path.name}")
    seen.update(ids)
print(f"{len(links)} skills, {len(batches)} batches, {len(seen)} unique sources verified")
