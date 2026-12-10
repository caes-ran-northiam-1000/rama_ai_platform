# The Great Plan — Expanding `rama_data_room` into a World Knowledge Corpus

**Status:** planning document · **Date:** 2026-12-02 · **Corpus baseline:** 11,729 files, ~298 MB, 15 `complete_fields` collections + `figures/`, `main/`, `topics/`, `the_book_of_names_by_ran/`, `rich/`, `default/master_qnas_de_rama.jsonl` (6,047 QA pairs).

---

## 1. Where the corpus stands today

| Layer | Contents | Coverage |
|---|---|---|
| `complete_fields/` | 15 domain collections (~10,900 files) | Strong: medicine (100 domains), physics (50), animals (100), plants, CS, AI, astronomy, chemistry, economics, quantitative finance, psychology, microbiology, evolutionary biology, earth science, statistics |
| `figures/` | 536 biographies / treatises | People-centric history of ideas |
| `main/` | ~70 major works (events, papers, treatises) | Canonical documents |
| `topics/` | 10 broad syntheses | Philosophy, cosmology, brain, civilization |
| `the_book_of_names_by_ran/` | 56 entries | Places, figures, concepts |
| `default/` | 6,047 canonical-topic QA pairs | ~130 topics, uniform 27-field schema |

**Verdict:** deep on medicine/physics/biology/CS; thin-to-absent on humanities, social sciences, engineering, and most of the world's languages and regions.

---

## 2. Expansion areas

### A. Humanities & social sciences (biggest gap)

1. **History** — `history_world/` collection: ancient civilizations (Mesopotamia, Egypt, Indus, China, Americas), classical Greece/Rome, medieval world, early modern, 19th–21st century; organized by region AND period.
2. **Philosophy** — `philosophy/` collection: western (ancient→contemporary), Indian (six darshanas, Buddhist, Jain), Chinese (Confucian, Daoist, Legalist), Islamic, African, comparative ethics/metaethics.
3. **Religion & theology** — `religious_studies/`: comparative religion, scripture traditions, theology, religious history, secularism.
4. **Linguistics** — `linguistics/`: historical linguistics, language families, typology, sociolinguistics, psycholinguistics, computational linguistics.
5. **Anthropology & archaeology** — `anthropology/`: cultural anthropology, biological anthropology, archaeology methods, prehistory.
6. **Sociology & demography** — `sociology/`: social theory, stratification, urban studies, demography, migration.
7. **Political science & law** — `political_science/`, `law/`: political theory, IR, constitutions, legal systems by tradition (common/civil/religious/customary), jurisprudence.
8. **Education & pedagogy** — `education/`: learning sciences, curriculum, literacy, higher-ed systems.
9. **Media, communication & semiotics** — `communication/`: journalism, film studies, rhetoric, propaganda analysis.
10. **Art, music & architecture history** — `arts_humanities/`: art movements, music history/theory, architectural history, design history.

### B. STEM gaps

11. **Pure mathematics** — the old `mathematics_one` slot is now medicine; create `mathematics/` proper: algebra, analysis, topology, number theory, geometry, logic, set theory, category theory. (`statistics_probability_full` covers only stats.)
12. **Engineering disciplines** — `engineering/`: mechanical, electrical/electronics, civil/structural, chemical, aerospace, industrial, biomedical, materials.
13. **Earth & environmental depth** — extend `earth_science/`: oceanography, atmospheric science detail, paleontology (currently thin), soil science, natural hazards.
14. **Agriculture & food science** — `agricultural_science/`: agronomy, horticulture, soil science, food chemistry, nutrition science.
15. **Veterinary & animal agriculture** — `veterinary/`: animal health, livestock science, wildlife veterinary.

### C. Social & applied

16. **Business & management** — `business/`: management theory, marketing, organizational behavior, entrepreneurship, operations, supply chain, accounting depth.
17. **Geography (human)** — `human_geography/`: economic geography, urban geography, political geography, cartography history.
18. **Sports & kinesiology** — `sports_science/`: exercise physiology, sports medicine, biomechanics.
19. **Library & information science** — `information_science/`: cataloging, metadata, digital humanities, archives.

### D. Life & health breadth

20. **Nursing & allied health** — `nursing/`: clinical nursing, midwifery, public health nursing.
21. **Public health & epidemiology depth** — extend medicine corpus: epidemiological methods, outbreak investigation, health economics detail.
22. **Dentistry, optometry, pharmacy practice** — `clinical_specialties/` sub-collections.
23. **Nutrition & dietetics** — `nutrition/`: clinical nutrition, food science, dietetics.

### E. Organisms & biodiversity

24. **Expand species coverage** — `rama_animals_100`/`rama_plants_100` are 100-species pilots: scale toward 1,000+ species per kingdom using the proven `UNIVERSAL_PROFILE_TEMPLATE`.
25. **New life-science collections** — `mycology/` (fungi), `protistology/` (protists), deeper `marine_biology/` and `entomology/`.
26. **Genomics & bioinformatics** — `genomics/`: sequencing tech, genome annotation, pangenomics, metagenomics.

### F. Knowledge infrastructure (make it *powerful*, not just big)

27. **Multilingual layer** — currently English-dominant: add parallel corpora in Arabic, Hindi/Sanskrit, Chinese, Spanish, French, Russian, Japanese, German, Portuguese, Turkish, Persian, Swahili — starting with high-value domains (medicine, law, history).
28. **Structured data** — `datasets/` collection: CSV/JSON knowledge bases (species traits, country indicators, element properties, drug databases) complementing prose.
29. **Code & computation** — `code_corpus/`: runnable examples per domain (the `generated/` convention already exists — extend corpus-wide).
30. **Citation & provenance graph** — every document gets `sources:` with real references; build a `citation_graph.jsonl` linking claims → sources → documents.
31. **Temporal versioning** — `last_reviewed` is already uniform; add `supersedes`/`deprecated_by` links so stale content is tracked, not silently wrong.
32. **Cross-reference completion** — `cross_references.json` currently lists 161 shared-title groups; convert the top groups into real `see_also`/`related_record_ids` frontmatter links.
33. **Q&A expansion** — `master_qnas` covers ~130 topics; extend to every new domain and add multilingual Q&A.
34. **Multimodal assets** — extend the `assets/` + `images.jsonl` convention to all new collections (charts, diagrams, maps, spectra).

### G. Quality & governance

35. **Evidence grading everywhere** — the medicine corpus' `evidence_type`/`confidence` convention should become corpus-wide standard.
36. **Style guide unification** — one `AUTHORING_STANDARD.md` (the animals/plants style guides differ); lint in `validate.py`.
37. **Dedup pipeline** — periodic near-duplicate detection (title + embedding similarity) across all collections.
38. **Coverage matrix** — a living `COVERAGE.md` per collection showing depth per subdomain (medicine's `DIVISION_COVERAGE_MATRIX.md` is the model).
39. **Freshness reviews** — quarterly `last_reviewed` sweep for time-sensitive domains (medicine, finance, climate, tech).

---

## 3. Suggested phasing

- **Phase 1 — Fill the biggest holes:** `mathematics/`, `history_world/`, `philosophy/`, `linguistics/`, `law/`, `engineering/` skeletons with the proven blueprint→domain→installment pipeline.
- **Phase 2 — Scale what works:** species expansion (100→1,000), business/management, agriculture, nursing, arts/humanities.
- **Phase 3 — Infrastructure:** multilingual layer, datasets, citation graph, cross-reference completion, Q&A expansion.
- **Phase 4 — Hardening:** evidence grading, dedup pipeline, coverage matrices, freshness reviews.

## 4. Non-negotiables for every addition

- YAML frontmatter canonical core (`title`, `corpus_id`, `corpus_path`, `document_type`, `last_reviewed`) — enforced by `validate.py`.
- `manifest.json` + `index.tsv` per section, regenerated after each batch.
- Asset embeds only inside source boundaries (`<!-- asset:KEY -->` + `images.jsonl`).
- No fabricated citations — `evidence_type` honesty labels.
- `python3 validate.py` must pass with 0 issues before every commit.
