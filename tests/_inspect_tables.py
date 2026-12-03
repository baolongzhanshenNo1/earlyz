"""Quick inspect: dump tables from 毕业设计.docx"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
from agent_loop import inspect_document
import json

result = inspect_document(Path(__file__).resolve().parent.parent / "output" / "毕业设计.docx")
tables = result.get("tables", [])
print(f"Total tables: {len(tables)}")
for t in tables:
    print(f"  Index {t['index']}: rows={t['row_count']}, first_cell={t['first_cell'][:60]!r}, header_repeat={t['has_header_repeat']}")

# Also dump full tables to file for reference
with open(Path(__file__).resolve().parent / "_table_dump.json", "w", encoding="utf-8") as f:
    json.dump(tables, f, ensure_ascii=False, indent=2, default=str)
print("Dumped to _table_dump.json")
