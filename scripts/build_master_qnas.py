#!/usr/bin/env python3
"""Build master_qnas_de_rama.jsonl (rama.knowledge.qa.v2) from all Q&A sources.

Sources:
  - default/knowledge_source_*.jsonl   (v1 10-field records)
  - default/.backup_old/rama_qnas_3217_to_5000.tsv  (6-col TSV corpus)
  - default/.backup_old/text*.txt + numbered essays  (title-line Q + body A)
Dedupes by normalized question; upgrades everything to the v2 schema with
auto-generated enrichment fields.
"""
import json, re, glob, os, csv

BASE = "/Users/northiamran/Desktop/code/rama_main_2026_002/rama_data_room"
DEFAULT = os.path.join(BASE, "default")
BACKUP = os.path.join(DEFAULT, ".backup_old")
OUT = os.path.join(DEFAULT, "master_qnas_de_rama.jsonl")
TODAY = "2026-11-27"

DOMAINS = [
    "computer_science", "mathematics_and_logic", "physical_sciences",
    "life_sciences", "medicine_and_health", "earth_and_environment",
    "engineering_and_technology", "history_and_archaeology",
    "geography_and_places", "law_politics_and_governance",
    "economics_and_business", "social_sciences",
    "philosophy_and_religion", "arts_literature_and_culture",
]

DOMAIN_KW = {
 "computer_science": "algorithm code software program database network security ai machine learning neural algorithm python java compiler kernel internet web api server cloud computing chip transistor digital",
 "mathematics_and_logic": "math mathematics theorem proof equation algebra calculus geometry number theory probability statistics logic paradox set theory integer prime matrix eigenvalue integral derivative combinatorics",
 "physical_sciences": "physics chemistry quantum atom molecule energy force electron proton neutron photon spectrum reaction element compound organic inorganic thermodynamics electromagnetism optics astronomy",
 "life_sciences": "biology gene dna rna cell organism evolution species ecology ecosystem animal plant botany zoology neuron brain genetics adaptation mutation biodiversity",
 "medicine_and_health": "medicine disease patient doctor hospital diagnosis treatment drug vaccine symptom disease health anatomy physiology surgery therapy clinical",
 "earth_and_environment": "earth geology climate weather ocean atmosphere rock mineral volcano earthquake fossil environment pollution sustainability",
 "engineering_and_technology": "engineering mechanical electrical civil aerospace bridge engine machine robot manufacturing industrial technology invention",
 "history_and_archaeology": "history historical ancient medieval empire king queen war revolution civilization archaeology ancient rome greece egypt",
 "geography_and_places": "geography country city capital continent river mountain ocean island climate region map cartography population",
 "law_politics_and_governance": "law legal court judge constitution government politics political election democracy parliament policy justice",
 "economics_and_business": "economics economic market finance business company trade money price supply demand gdp inflation investment",
 "social_sciences": "psychology sociology anthropology culture society human behavior social linguistics language communication education",
 "philosophy_and_religion": "philosophy philosopher ethics moral religion religious god theology belief buddhism hinduism islam christianity",
 "arts_literature_and_culture": "art artist literature book novel poem poetry music composer painting sculpture film theater culture museum",
}
DK = {d: set(k.split()) for d, k in DOMAIN_KW.items()}

def classify(text):
    t = set(re.findall(r"[a-z']+", text.lower()))
    best, bs = "social_sciences", 0
    for d, kws in DK.items():
        s = len(t & kws)
        if s > bs: best, bs = d, s
    return best

STOP = set("the a an and or of to in is are was were be been it its this that for on with as at by from".split())
def kw_tags(text, n=12):
    words = [w for w in re.findall(r"[a-zA-Z][a-zA-Z'-]{2,}", text.lower()) if w not in STOP]
    seen, out = set(), []
    for w in words:
        if w not in seen: seen.add(w); out.append(w)
        if len(out) >= n: break
    return out

def entities(text, n=8):
    found, out = set(), []
    for m in re.finditer(r"\b([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+){0,3})\b", text):
        e = m.group(1).strip()
        if e.lower() in STOP or len(e) < 3: continue
        if e not in found: found.add(e); out.append(e)
        if len(out) >= n: break
    return out

def tldr(answer, question, n=60):
    sents = re.split(r"(?<=[.!?])\s+", answer.strip())
    t = " ".join(sents[:2]).strip()
    if len(t.split()) > n:
        t = " ".join(t.split()[:n]) + "…"
    if not t.endswith((".", "!", "?", "…")): t += "."
    return t

def variants(question):
    q = question.rstrip("?").strip()
    ql = q[0].lower() + q[1:]
    core = re.sub(r"^(what is|what are|what's|whats|how does|how do|how is|why does|why do|explain|describe|define)\s+", "", ql)
    return [
        f"Explain {core}.",
        f"What are the key aspects of {core}?",
        f"How does {core} work?",
    ][:2]

def enrich(rec):
    ans = rec["answer"]
    wc = len(ans.split())
    rec["word_count"] = wc
    rec["token_count"] = int(wc * 1.33)
    rec["section_headings"] = re.findall(r"^#{2,3}\s+(.+)$", ans, re.M)
    rec["has_code"] = bool(re.search(r"```|`[^`\n]+`", ans))
    rec["has_math"] = bool(re.search(r"\$[^$\n]+\$|\\frac|\\sum|\\int|≈|≤|≥|√|∑|∫|π\b", ans))
    rec["language_code"] = "en"
    rec["domain"] = rec.get("_domain") or classify(rec["question"] + " " + " ".join(rec.get("tags", [])))
    rec["topic"] = rec.get("topic") or rec["domain"].replace("_", " ")
    rec["subtopic"] = rec.get("subtopic")
    rec["entities"] = rec.get("entities") or entities(rec["question"] + " " + ans[:1500])
    rec["related_record_ids"] = rec.get("related_record_ids") or []
    rec["question_variants"] = rec.get("question_variants") or variants(rec["question"])
    rec["tldr_summary"] = rec.get("tldr_summary") or tldr(ans, rec["question"])
    rec["geographic_scope"] = rec.get("geographic_scope") or "global"
    rec["temporal_scope"] = rec.get("temporal_scope") or (
        "historical" if rec["domain"] in ("history_and_archaeology",) or re.search(
            r"\b(ancient|medieval|empire|century|BCE|CE|dynasty|war|revolution|pharaoh|king|queen)\b",
            rec["question"], re.I) else "timeless")
    rec["as_of_date"] = TODAY
    rec["difficulty"] = "intermediate" if wc > 400 else "foundational"
    rec["quality_score"] = round(0.95 if wc >= 600 else 0.85 if wc >= 400 else 0.7 if wc >= 250 else 0.55, 2)
    rec.pop("_domain", None)
    return rec

def v2_base(rid, q, a, topic="", legacy="", tags=None, ctx="encyclopedic knowledge QA corpus"):
    return {"record_id": rid, "record_type": "knowledge.qa", "legacy_id": legacy,
            "source_location": "Rama AI", "context": ctx, "language": "english",
            "question": q, "answer": a, "topic": topic, "tags": tags or [],
            "_domain": None}

records = []
seen_q = {}

def add(rec):
    key = re.sub(r"[^a-z0-9]+", " ", rec["question"].lower()).strip()
    if key in seen_q:
        i = seen_q[key]
        if len(rec["answer"]) > len(records[i]["answer"]):
            records[i] = rec
        return False
    seen_q[key] = len(records)
    records.append(rec)
    return True

# 1) v1 JSONL files (upgrade in place, keep record_id)
used_ids = set()
for f in sorted(glob.glob(os.path.join(DEFAULT, "knowledge_source_*.jsonl"))):
    for line in open(f):
        line = line.strip()
        if not line: continue
        d = json.loads(line)
        if d["record_id"] in used_ids: continue
        used_ids.add(d["record_id"])
        tags = [t for t in d.get("tags", []) if t.lower() != d["question"].lower()]
        r = v2_base(d["record_id"], d["question"], d["answer"], d.get("topic", ""),
                    d.get("legacy_id", ""), tags, d.get("context", "encyclopedic knowledge QA corpus"))
        r["_domain"] = classify(d["question"] + " " + d.get("topic", ""))
        add(enrich(r))

# 2) TSV corpus (master only; _part files are subsets — skipped)
tsv = os.path.join(BACKUP, "rama_qnas_3217_to_5000.tsv")
dom_ctr = {}
def new_id(domain):
    dom_ctr[domain] = dom_ctr.get(domain, 0) + 1
    return f"{domain}_{dom_ctr[domain]:04d}"

for row in csv.DictReader(open(tsv), delimiter="\t"):
    kp = [p.strip() for p in row["key_points"].split(";") if p.strip()]
    rc = [p.strip() for p in row["related_concepts"].split(";") if p.strip()]
    ans = row["context"].strip() + "\n\n" + row["answer_summary"].strip()
    wc = len(ans.split())
    if wc < 400 and kp:  # improve thin entries with their own key points
        ans += "\n\n## Key Points\n" + "\n".join(f"- {p}" for p in kp[:15])
    r = v2_base("", row["question_text"], ans, "", row["question_id"], rc)
    r["_domain"] = classify(row["question_text"] + " " + " ".join(rc))
    r["record_id"] = new_id(r["_domain"])
    while r["record_id"] in used_ids:
        r["_domain"] = classify(r["question"] + " xyz" + str(dom_ctr.get(r["_domain"],0)))
        r["record_id"] = new_id(r["_domain"])
    used_ids.add(r["record_id"])
    add(enrich(r))

# 3) backup essays (text*.txt, numbered .txt)
for f in sorted(glob.glob(os.path.join(BACKUP, "*.txt"))):
    txt = open(f, encoding="utf-8", errors="replace").read().strip()
    if not txt: continue
    lines = txt.split("\n")
    first = lines[0].strip()
    m = re.match(r"^#\s*(.+)$", first)
    if m:
        q = m.group(1).strip(); body = "\n".join(lines[1:]).strip()
    else:
        m = re.match(r"^(\d+)\.\s*(.+)$", first)
        if m:
            q = m.group(2).strip(); body = "\n".join(lines[1:]).strip()
        else:
            q = first.rstrip("?"); body = "\n".join(lines[1:]).strip() if len(lines) > 1 else txt
    if len(body.split()) < 30: continue
    r = v2_base("", q if q.endswith("?") or q.endswith(".") else q + "?",
                body, "", os.path.basename(f)[:-4], kw_tags(q + " " + body[:800]))
    r["_domain"] = classify(q + " " + body[:2000])
    r["record_id"] = new_id(r["_domain"])
    while r["record_id"] in used_ids:
        r["_domain"] = "social_sciences" if r["_domain"] != "social_sciences" else "arts_literature_and_culture"
        r["record_id"] = new_id(r["_domain"])
    used_ids.add(r["record_id"])
    add(enrich(r))

# write
with open(OUT, "w", encoding="utf-8") as fo:
    for r in records:
        fo.write(json.dumps(r, ensure_ascii=False) + "\n")

from collections import Counter
dc = Counter(r["domain"] for r in records)
print(f"wrote {len(records)} records -> {OUT}")
print("domains:", dict(dc.most_common()))
print("avg words:", sum(r['word_count'] for r in records)//len(records))
