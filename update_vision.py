import json
import time
from pathlib import Path

cache_path = Path('Rag1/data/vision_cache.json')
with open(cache_path, 'r', encoding='utf-8') as f:
    cache = json.load(f)

full_floor_plan_text = """**QUERYA TECHNOLOGIES PVT. LTD.**

OFFICE FLOOR MAP

**FLOOR 1 (HR & FINANCE)**
- HR Department: Room 101
- HR Director: Room 102
- HR Meeting Room: Room 103
- Talent Acquisition: Room 104
- Learning & Development: Room 105
- Finance Director: Room 106
- Financial Analysis: Room 107
- Budget Analysis: Room 108
- Accounts Management: Room 109
- Finance Meeting Room: Room 110
- Pantry
- Reception & Waiting Area

**FLOOR 2 (ENGINEERING & PRODUCT)**
- AI Engineering: Room 201
- Software Engineering: Room 207
- Product Management: Room 203
- Project Room 1 (Alpha): Room 204
- Project Room 2 (Orion): Room 205
- Meeting Room 1: Room 206
- Meeting Room 2: Room 207
- Focus Room: Room 208
- Library / Resource Area: Room 209
- Innovation Lab: Room 210
- Collaboration Area
- Pantry

**FLOOR 3 (SECURITY & IT OPERATIONS)**
- Cyber Security Operations Center (SOC): Room 301
- Security Engineering: Room 302
- Network Operations: Room 303
- Incident Response Room: Room 304
- GRC & Compliance Room: Room 305
- IT Support Team Area: Room 306
- System Administration: Room 307
- Server Room: Room 308
- Backup & Storage: Room 309
- IT Help Desk: Room 310
- Pantry

**COMMON AREAS**
- Pantry (Each Floor)
- Restrooms (Male / Female)
- Lift Access (All Floors)
- Staircase Access
- Reception & Waiting (Floor 1)
- Collaboration Areas (Floor 2)
- IT Help Desk (Floor 3)

**NOTE:**
- Employee seating is organized by department.
- Room numbers are for reference and internal navigation."""

image_hash = "777e00bd0cdc7c4cc4717271c1045cff3062b6c7fd9e214fd09408877f863166"

cache[image_hash] = {
    "text": full_floor_plan_text,
    "model": "qwen2.5vl:3b",
    "cached_at": time.time(),
}

with open(cache_path, 'w', encoding='utf-8') as f:
    json.dump(cache, f, indent=2)

print(f"Updated vision cache for hash {image_hash}")
