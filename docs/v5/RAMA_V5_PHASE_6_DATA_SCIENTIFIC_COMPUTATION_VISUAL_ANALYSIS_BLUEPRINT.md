# RAMA V5 — Phase 6 Blueprint
## Data, Scientific Computation & Visual Analysis Studios

**Document ID:** RAMA-V5-PHASE-6-BLUEPRINT  
**Version:** 0.1 — preparation draft  
**Status:** Planning-only; not an implementation authorization  
**Prepared:** 2026-11-26  
**Parent:** `rama_v5.md` (authoritative product and roadmap plan)  
**Companions:** `RAMA_V5_FUTURE_PHASE_PREPARATION_PACK.md`, `RAMA_V5_INTEGRATION_ACCEPTANCE_FRAMEWORK.md`, and the Phase 5 Durable Missions blueprint

---

## 0. Executive decision

Phase 6 gives Rama a rigorous environment for working with data, computation, mathematical models, simulations, and visual analysis. It turns Rama from a system that can discuss analytical work into one that can carry out bounded, reproducible analytical work and present its results clearly.

The architectural direction is to build **composable analytical capabilities on top of existing V4 services and the Phase 5 durable mission/runtime layer**, not to create a second execution platform or a monolithic “data science engine.” The actual repository, dependency inventory, runtime boundaries, and accepted Phase 1–5 contracts must determine the implementation shape.

The central principle is:

> Every analytical result should be traceable to its inputs, transformations, execution environment, parameters, and validation—not merely to the answer that Rama generated.

Phase 6 must support both approachable everyday analysis and advanced technical work. A user should be able to ask “what does this spreadsheet show?” and receive a useful explanation, while an advanced user can inspect the dataset, transformation steps, formulas, code, statistical assumptions, chart configuration, and reproducibility record.

### 0.1 Outcomes

By Phase 6 completion, users can:

1. Upload or select supported datasets and understand their structure before analysis.
2. Ask natural-language questions about data while seeing which columns, rows, filters, and assumptions were used.
3. Run deterministic transformations and statistical analyses in a controlled environment.
4. Produce charts, tables, summaries, and analytical reports linked to their underlying data.
5. Build and inspect multi-step analysis workflows.
6. Use supported mathematical and numerical computation with explicit units, precision, and assumptions.
7. Run bounded simulations and repeat them with recorded parameters and random seeds.
8. Save analytical projects and artifacts with provenance and version history.
9. Reopen and reproduce prior analyses, subject to environment and source availability.
10. Send long-running computation through Phase 5 durable missions, with cancellation, checkpoints where feasible, resource limits, and honest progress.
11. Export results and source artifacts in portable formats.
12. Distinguish exact computation from model interpretation, approximation, inference, and speculation.

### 0.2 Non-goals

Phase 6 does not:

- Build a general-purpose cloud notebook platform or arbitrary hosted compute marketplace.
- Permit unrestricted execution of user or model-generated code on the host.
- Treat an LLM's mental arithmetic or generated code as proof of a numerical result.
- Promise bit-for-bit reproducibility for workloads whose underlying libraries, hardware, providers, or nondeterministic algorithms cannot guarantee it.
- Replace specialist statistical, CAD, GIS, engineering, or scientific software where those tools remain necessary.
- Add every possible file format, database connector, plotting library, or machine-learning framework.
- Silently upload local datasets to external providers.
- Treat charts as evidence independent of their underlying data and transformations.
- Automatically promote computed findings into Shelf Notes or the knowledge index.
- Introduce a separate job queue or orchestration framework.
- Make GPU support, distributed compute, or large-scale model training a prerequisite for useful Phase 6 capability.

---

## 1. Governing principles

### P6-P01 — Computation must be real

When Rama presents a numerical result as computed, it must originate from an actual deterministic or explicitly characterized computational operation. The model may formulate the analysis and interpret results; it must not fabricate execution or imply that code ran when it did not.

### P6-P02 — Inputs and transformations are first-class

Every analysis records its source references, selected data version, transformations, filters, parameters, and output lineage. A final chart or number without traceable input lineage is incomplete.

### P6-P03 — Separate data, code, execution and interpretation

A dataset is not a script. A script is not an execution. An execution is not an interpretation. The product and data model must preserve these distinctions.

### P6-P04 — Local-first, explicit external processing

Use local computation where practical. If an operation requires an external provider or remote compute, disclose what data leaves the local boundary, why it is required, and what provider receives it. Require user consent under the relevant privacy policy.

### P6-P05 — Safe execution by isolation

Untrusted code must not execute in the main application process or inherit broad host access. In-process Python restrictions are not a security boundary. Use an independently reviewed isolation mechanism or keep arbitrary code execution disabled.

### P6-P06 — Reproducibility is a recorded property, not a slogan

Record enough environment and execution metadata to assess whether a result can be reproduced. State limitations where exact reproducibility is not guaranteed.

### P6-P07 — Validate assumptions before interpretation

Rama should inspect schema, missingness, types, units, ranges, duplicates, sample size, and data quality before drawing conclusions. It should not silently repair or coerce data in ways that materially change results.

### P6-P08 — Units and dimensions matter

Mathematical and scientific operations must preserve units and dimensional consistency where unit-aware operations are supported. Ambiguous units must be surfaced rather than guessed.

### P6-P09 — Visuals must be faithful

Charts must use the actual result data, disclose transformations and scales where relevant, avoid misleading defaults, and remain linked to the analysis that produced them.

### P6-P10 — Resource limits are product behavior

Memory, CPU, runtime, disk, output size, concurrency, and network access must be bounded and visible. Large workloads should fail safely or be routed to an explicitly approved execution tier.

### P6-P11 — Artifacts are not automatically trusted knowledge

A notebook, chart, table, or report is a produced artifact. It is not automatically a verified claim, user-authored note, or indexed knowledge source.

### P6-P12 — Graceful degradation

If an optional library, provider, GPU, or visualization feature is unavailable, Rama should explain the limitation and offer a valid reduced capability rather than pretending success.

### P6-P13 — Preserve V4 capabilities

Inventory and protect existing document processing, retrieval, research, export, and computation-related behavior. Extend existing services when appropriate.

---

## 2. Product model: analytical workspace

Phase 6 should provide an analytical workspace that can be entered from a conversation, a source file, a mission, or an existing project. It should not force every user into a notebook interface.

### 2.1 Progressive experience

**Default experience**
- Ask a question about a dataset.
- Rama previews the data and explains what it can analyze.
- Rama proposes a concise analysis.
- The user receives a result with linked tables/charts and a short explanation.
- The user can inspect assumptions or request changes.

**Advanced experience**
- Dataset and schema browser.
- Transformation pipeline.
- Query/formula editor.
- Code or notebook view where supported.
- Execution history and environment metadata.
- Chart specification and data view.
- Reproducibility and validation report.

### 2.2 Core workspace regions

The layout should remain consistent with the universal Rama shell and theme system:

1. **Source panel:** datasets, tables, files, source versions and provenance.
2. **Analysis canvas:** natural-language analysis, structured steps, formulas, code, or notebook cells.
3. **Results panel:** charts, tables, metrics, warnings, and interpretation.
4. **Run history:** execution status, inputs, parameters, logs and reproducibility details.
5. **Inspector:** schema, units, transformations, validation and environment.

These regions may collapse or expand. The default should prioritize the question and result, not expose all engineering details at once.

### 2.3 Workspace object

An analytical workspace is a user-facing container for related datasets, analyses, executions, and artifacts. It may map to an existing Project concept if the repository supports it; do not create a competing project system.

Workspace metadata should include owner/scope, title, description, source references, analysis references, artifact references, and revision history. It must not duplicate the underlying source files unnecessarily.

---

## 3. Data intake and dataset model

### 3.1 Supported initial formats

Candidate first-class formats, subject to existing parser and dependency support:

- CSV and TSV.
- XLSX.
- JSON and JSON Lines.
- Parquet where a safe, maintained library is available.
- SQLite read-only data sources.
- Plain text tables where structure can be parsed with confidence.

Other formats should be added only where there is a clear user need and a safe parser path. Do not add unsupported formats merely to create a long compatibility list.

### 3.2 Intake lifecycle

The lifecycle should be explicit:

1. Source selected or uploaded.
2. File type and size validated.
3. File quarantined or staged.
4. Parser selected from an allowlisted registry.
5. Structural preview generated.
6. Schema and quality profile computed.
7. User confirms import/selection.
8. Dataset version registered.
9. Analysis may reference that version.

Importing a file into an analytical workspace must not automatically index all of its contents into general knowledge. Phase 2 source-intake rules and Phase 4 knowledge-promotion rules continue to apply.

### 3.3 Dataset identity and versioning

A dataset reference should identify:
- Stable dataset ID.
- Owner and scope.
- Source resource reference.
- Source file/version or content digest.
- Parser and parser version.
- Schema fingerprint.
- Row/column counts where known.
- Import time and source timestamp where available.
- Data classification and sensitivity metadata.
- Retention/deletion policy.
- Quality-profile reference.

A changed source creates a new version or snapshot. Do not silently mutate the dataset version used by a previous analysis.

### 3.4 Schema and type inference

Type inference is advisory until validated. Preserve raw values and record inferred types separately. Handle:
- Numeric values and locale-specific separators.
- Dates/times and time zones.
- Boolean encodings.
- Categorical/text columns.
- Mixed types.
- Null and sentinel values.
- Nested JSON structures.
- Identifiers that look numeric but should remain strings.

When ambiguity materially affects analysis, ask the user or show a reversible assumption.

### 3.5 Data quality profile

A default profile should include, where relevant:
- Row/column count.
- Missing-value count and proportion.
- Duplicate rows and candidate duplicate keys.
- Type inference and parse failures.
- Numeric min/max/mean/median and quantiles.
- Category cardinality and common values.
- Outlier indicators, clearly labeled as heuristics.
- Date/time coverage and gaps.
- Unit and currency detection confidence.
- Potentially sensitive columns.

Do not automatically delete outliers, impute missing values, normalize categories, or drop duplicate records. Recommend transformations and require an explicit step.

### 3.6 Large data behavior

Use streaming/chunked parsing where feasible. Establish safe thresholds for in-memory operations. For larger data, prefer query pushdown, columnar formats, or bounded sampling with explicit disclosure. Never present a sample-derived result as a full-dataset result.

---

## 4. Analysis specification and transformation pipeline

### 4.1 Analysis as a versioned specification

A saved analysis should have:
- Stable analysis ID and revision.
- Objective/question.
- Dataset references and exact versions.
- Transformation steps.
- Query/formula/code references.
- Parameters and assumptions.
- Expected output schema.
- Validation checks.
- Execution environment requirements.
- Owner/scope and timestamps.

Natural language is a useful authoring interface, but the executable analysis must resolve into a structured, inspectable specification.

### 4.2 Transformation graph

Represent an analysis as an ordered or directed acyclic graph of typed steps. Candidate operations include:
- Select/rename columns.
- Filter rows.
- Sort and group.
- Join/merge.
- Aggregate.
- Pivot/unpivot.
- Parse/cast.
- Derive columns.
- Normalize/standardize.
- Handle missing values.
- Sample.
- Statistical transformation.
- Chart preparation.

Each step records inputs, outputs, parameters, implementation/version, and validation result. Cycles are disallowed unless a specialized iterative algorithm explicitly supports them.

### 4.3 No hidden transformation

Every material transformation must be visible in the analysis record. If Rama cleans data, it must say exactly what it changed and preserve the original source version. A result should allow the user to inspect or reproduce the transformation chain.

### 4.4 Query interface

For tabular data, use a safe query layer with parameter binding and read-only defaults. If SQL is supported:
- Use read-only connections by default.
- Enforce table/resource scope.
- Disable dangerous statements and extension loading.
- Apply row, time, memory and result-size limits.
- Avoid string concatenation for untrusted values.
- Record normalized query and parameter metadata.
- Keep database credentials outside model-visible context.

### 4.5 Formula and expression language

A restricted expression language may support arithmetic, comparisons, boolean logic, null handling, and a small allowlist of pure functions. It should not expose arbitrary imports, filesystem access, network access, reflection, dynamic evaluation, or process execution.

---

## 5. Computation runtime and execution safety

### 5.1 Execution architecture

The intended separation:

- **Analysis service:** validates specifications and constructs execution plans.
- **Execution adapter:** submits bounded work to the approved runtime.
- **Worker environment:** performs computation under isolation and resource limits.
- **Artifact service:** stores outputs and metadata.
- **Validation layer:** checks result schema, invariants, and expected properties.
- **Presentation layer:** renders results and explains them.

Long-running jobs should use Phase 5 durable missions/tasks and the existing SydneyJobRuntime. Short, safe operations may use a synchronous path only if repository architecture and resource limits support it. There must not be a competing background queue.

### 5.2 Code execution policy

Different execution levels should be explicitly distinguished:

1. **Built-in operations:** trusted, typed, allowlisted operations; no arbitrary user code.
2. **Restricted expressions/queries:** sandboxed, bounded, no arbitrary host access.
3. **User-provided code:** isolated execution with explicit file/network/package policy.
4. **External compute:** disclosed provider, data transfer and cost; explicit consent.

The default should be level 1, then level 2. Level 3 remains disabled until a real OS/container isolation boundary is independently reviewed. Level 4 is opt-in.

### 5.3 Isolation requirements

If arbitrary code is eventually enabled, the design must address:
- Separate process/container/VM boundary appropriate to threat model.
- Non-root execution.
- Read-only base image and scoped writable workspace.
- No host socket or unrestricted filesystem mount.
- Network disabled by default; controlled egress only if approved.
- No inherited user session or service secrets.
- CPU, memory, disk, process, wall-clock and output quotas.
- Package allowlist or immutable environment image.
- Cleanup after completion and crash.
- Resource exhaustion and escape testing.
- Audit of code digest, environment, actor, permissions and outputs.

An in-process Python “restricted mode” is not sufficient.

### 5.4 Runtime admission and quotas

Admission checks should consider:
- User and global concurrency.
- Estimated memory and CPU.
- Dataset size and operation type.
- Expected duration.
- Output size.
- Available disk.
- Provider limits and cost.
- Current system health.

Reject, queue, or request confirmation when limits are exceeded. Never silently downgrade a full computation to a sample.

### 5.5 Cancellation

Cancellation should stop future work and request cooperative termination. If the worker cannot be stopped safely, mark the execution as stopping/uncertain and reconcile its outputs. A cancelled computation must not publish partial results as complete.

---

## 6. Mathematical and scientific computation

### 6.1 Exact versus approximate operations

The UI and result metadata should distinguish:
- Exact symbolic result.
- Floating-point numerical result.
- Approximation with tolerance.
- Statistical estimate.
- Simulation estimate.
- Model-generated interpretation.

Record precision, tolerance, numerical method, convergence status, and warnings where applicable.

### 6.2 Units and dimensions

Where a unit library is adopted, record:
- Value.
- Unit symbol and canonical dimension.
- Conversion applied.
- Source/assumption of unit.
- Precision/rounding.

Dimensional checks should reject invalid operations such as adding incompatible units. Currency conversion is time-dependent and requires a dated, sourced rate; never treat currencies as dimensionless values.

### 6.3 Statistical analysis

Initial supported methods should be selected based on reliability and test coverage. Candidate categories:
- Descriptive statistics.
- Distribution summaries and visual diagnostics.
- Correlation with assumptions and caveats.
- Linear/logistic regression where justified.
- Hypothesis tests with test assumptions.
- Confidence intervals and effect sizes.
- Time-series decomposition/forecasting only with validation and uncertainty.
- Sampling and bootstrap procedures with seed/replication metadata.

The system must avoid “p-value as truth,” correlation-as-causation, unreported multiple comparisons, and unsupported causal claims. Explain sample size, assumptions, missingness, uncertainty, and limitations.

### 6.4 Numerical methods

Candidate capabilities:
- Linear algebra.
- Root finding.
- Optimization.
- Numerical integration/differentiation.
- Ordinary differential equations.
- Basic symbolic algebra where a verified library supports it.
- Matrix decompositions and condition diagnostics.

For each operation, define input domain, algorithm, tolerances, failure modes, and validation tests. Ill-conditioned or non-convergent problems must produce warnings or explicit failure, not confident-looking output.

### 6.5 Simulation

Simulation specifications should record:
- Model definition/version.
- Parameters and units.
- Initial conditions.
- Random generator and seed.
- Number of runs/iterations.
- Time step and horizon where relevant.
- Boundary conditions.
- Numerical method.
- Convergence/stability diagnostics.
- Environment version.
- Output summaries and uncertainty.

Use deterministic seeds by default when reproducibility is expected. If the user asks for fresh stochastic exploration, make that choice explicit and record the seed.

### 6.6 Machine learning boundary

Phase 6 may support carefully selected local inference or classical ML operations only when there is a clear use case and evaluation. It should not become an unbounded model-training platform. Any predictive model must include:
- Dataset/version and feature lineage.
- Train/validation/test split methodology.
- Leakage checks.
- Metrics appropriate to the task.
- Baseline comparison.
- Calibration and uncertainty where relevant.
- Model artifact and dependency versions.
- Limitations and intended-use statement.

No model should be described as validated merely because training completed.

---

## 7. Visualization and visual analysis

### 7.1 Visualization principles

A chart is an analytical artifact, not decoration. It must:
- Use actual computed data.
- Match chart type to analytical question.
- Label axes, units, series and time range.
- Disclose filters, aggregations, sampling and transformations.
- Use appropriate scales and zero baselines where relevant.
- Show uncertainty bands/error bars when meaningful and supported.
- Avoid misleading truncation or dual-axis misuse.
- Remain accessible with text alternatives and readable labels.
- Preserve an exact link to the source analysis and dataset version.

### 7.2 Initial chart families

Start with a limited, well-tested set:
- Line/time series.
- Bar/column.
- Scatter.
- Histogram.
- Box/violin where library support is reliable.
- Heatmap.
- Pie/donut only where composition and category count make them appropriate.
- Table and summary metric cards.

Specialized maps, network graphs, 3D plots, and interactive scientific renderers should be later additions based on actual demand.

### 7.3 Chart specification

Store a declarative chart specification with:
- Dataset/result reference.
- Chart type.
- Field/column mappings.
- Aggregation and filtering.
- Axis labels and units.
- Scale and domain settings.
- Series and legend metadata.
- Tooltip/accessibility configuration.
- Sampling/decimation policy.
- Renderer/version.
- Creation timestamp.

Do not store only a screenshot when the chart can be represented as structured data and specification.

### 7.4 Interaction

Useful interactions include:
- Filter and highlight.
- Zoom/pan for dense time series.
- Select a point/region and inspect underlying rows.
- Toggle series.
- Sort/search tables.
- Export image/data.
- Compare analysis revisions.

Interactions must not mutate source datasets. Any changed analysis parameters create a new run/revision or a clearly identified unsaved state.

### 7.5 Visual integrity tests

Test chart data against computed output, axis/scale correctness, null handling, aggregation, sampling disclosure, unit labels, accessibility text, and export fidelity. A chart must never silently drop data without recording the rule.

---

## 8. Result validation and analytical integrity

### 8.1 Validation layers

1. **Input validation:** file/schema/type/size checks.
2. **Plan validation:** operation compatibility, resource estimate, permission.
3. **Execution validation:** worker status, exit code, resource limits.
4. **Output validation:** schema, row counts, finite values, expected ranges.
5. **Domain validation:** invariants, dimensional consistency, statistical assumptions.
6. **Presentation validation:** chart/table mappings and units.
7. **Interpretation validation:** ensure prose matches computed outputs and caveats.

### 8.2 Numerical invariants

Where appropriate, verify:
- Aggregation reconciliation.
- Row-count changes expected from filters/joins.
- Join cardinality and unmatched keys.
- Sum/mean/variance relationships within tolerance.
- Matrix dimensions and residuals.
- Conservation constraints.
- Probability bounds and normalization.
- Simulation stability/convergence diagnostics.

Validation rules should be tied to the operation and domain, not invented after observing the result.

### 8.3 Interpretation contract

Rama's natural-language interpretation must be grounded in a result object, not free-form guesses. A claim in the explanation should reference the relevant metric, table, chart, or validation result. Separate:
- Observed result.
- Derived interpretation.
- Hypothesis.
- Recommendation.
- Unknown or untested proposition.

The system should explicitly state when the data cannot answer the user's question.

### 8.4 Reproducibility record

An execution record should include:
- Analysis ID and revision.
- Dataset IDs and exact versions/digests.
- Transformation graph version.
- Code/query digest.
- Runtime and library versions.
- OS/architecture and relevant hardware where needed.
- Parameters, seeds, tolerances.
- Start/end time and duration.
- Resource usage.
- Worker image/environment ID.
- Validation outcomes.
- Artifact digests.
- Reproducibility classification.

Suggested classifications:
- **Reproducible:** same inputs/environment and deterministic method expected to produce equivalent output.
- **Numerically reproducible:** output expected within declared tolerance.
- **Environment-dependent:** relies on hardware/provider/library behavior that may vary.
- **Not reproducible:** required inputs/environment are unavailable or method is nondeterministic without adequate seed/control.

Do not promise bitwise equality unless it is tested and guaranteed for the relevant stack.

---

## 9. Artifact and project lifecycle

### 9.1 Artifact types

Candidate artifacts:
- Tables and filtered datasets.
- Charts and chart specifications.
- Analysis reports.
- Notebook or script files.
- Model outputs.
- Simulation traces and summaries.
- Export bundles.
- Validation/reproducibility reports.

Each artifact must have owner/scope, stable ID, media type, content digest, creation source, analysis/run reference, dataset lineage, retention class, and version metadata.

### 9.2 Source preservation

Never overwrite original user uploads. Derived datasets are new versioned artifacts with explicit parent lineage. Exporting a result should preserve a manifest describing its source and transformation history.

### 9.3 Portability

Define a portable analysis bundle containing:
- Analysis specification.
- Transformation/query/code assets.
- Dataset references or included data when permitted.
- Environment manifest.
- Parameters and seeds.
- Result metadata.
- Chart specs.
- Validation and provenance manifest.

Import must validate paths, schemas, package requirements, and execution policy. A bundle must not auto-execute code on import.

### 9.4 Retention and deletion

Align with Phase 4 and Phase 5 retention semantics. Deleting a workspace must address derived artifacts, cached data, temporary files, and mission references. Shared source objects must not be deleted merely because one analysis is removed. Explain retention of audit metadata and any legally/security-required records.

---

## 10. Integration with other V5 phases

### Phase 1 — Trust, resources and storage

Use accepted PolicyEnvelope, ApprovalRequest, resource resolver, storage manifest/migration and feature-flag contracts. Dataset/artifact resource access must be owner-scoped and fail closed. Storage concurrency choices must be informed by the completed DB assessment; do not independently change SQLite pragmas.

### Phase 2 — Intake and browser

Reuse quarantine, parser allowlists, source lifecycle, provenance, SSRF protections, and explicit import/index distinction. Browser-derived tables and downloaded files remain untrusted inputs.

### Phase 3 — Research integrity

Research may use computation to validate claims, summarize datasets, or generate evidence. Numerical outputs must have execution provenance; external source claims must retain source evidence. Computed correlation or model output is not automatically causal evidence.

### Phase 4 — Shelf Notes

Users may capture an analysis or promote a conclusion into a note through an explicit action. Preserve generated output, user edits, source datasets, analysis revision, and promotion history. Do not silently make every result part of personal knowledge.

### Phase 5 — Durable missions

Long-running analysis and simulations run as bounded mission tasks. Use durable job lifecycle, cancellation, checkpoints, retry classification, and resource budgets. An interrupted simulation must resume only from a validated checkpoint or restart safely.

### Phase 7 — Software engineering

Analysis scripts and computational environments may be developed or inspected in the engineering workspace, but code execution boundaries remain separate. Repository operations and deployment actions follow Phase 7 authorization rules.

### Phase 8 — Learning and personalization

Personalization may improve defaults and explainers, but must not change data, units, statistical thresholds, or scientific assumptions invisibly. User preferences are distinct from analytical facts.

### Phase 9 — Graduation

Integrated acceptance includes computation integrity, security isolation, portability, reproducibility, performance, accessibility, and V4 compatibility.

---

## 11. Candidate implementation work packages

All packages are candidates until repository evidence confirms boundaries and dependencies. Avoid parallel changes to shared runtime, storage, artifact, or resource contracts without explicit file ownership.

### P6-WP01 — Repository capability and dependency inventory

**Goal:** Map existing data handling, computation, visualization, file parsing, export, and runtime capabilities.

**Deliverables:**
- Code/service/route/UI inventory.
- Dependency and license inventory.
- Existing execution pathways and isolation assessment.
- Current storage/artifact ownership map.
- V4 regression baseline.
- Gap analysis against this blueprint.

**Acceptance:**
- Every capability classified as reuse, extend, adapt, defer, or reject.
- Actual execution security boundary documented.
- No new engine proposed without evidence.

### P6-WP02 — Dataset identity, intake and profiling

**Goal:** Register versioned datasets and produce safe, inspectable structural profiles.

**Deliverables:**
- Dataset/source contracts.
- Parser registry and supported format matrix.
- Version/digest strategy.
- Schema inference and quality profile.
- Size/streaming limits.
- Integration with Phase 2 source lifecycle.

**Acceptance:**
- Original uploads preserved.
- Changed input creates a new version.
- Type ambiguity and parse errors surfaced.
- No silent knowledge indexing.
- Malformed/oversized inputs safely rejected.

### P6-WP03 — Typed analysis specification and transformation engine

**Goal:** Turn natural-language analysis requests into typed, inspectable plans.

**Deliverables:**
- Analysis spec and revision contracts.
- Typed transformation graph.
- Safe expression/query layer.
- Plan validator and resource estimator.
- Step-level lineage.

**Acceptance:**
- Invalid graph and unsupported operations rejected.
- All material transformations visible.
- Queries are scoped, parameterized and read-only by default.
- Same analysis spec can be reviewed before execution.

### P6-WP04 — Safe computation runtime adapter

**Goal:** Execute supported computations through approved bounded workers and Phase 5 durable runtime.

**Deliverables:**
- Execution adapter.
- Worker contract and environment manifest.
- Resource admission and quota enforcement.
- Isolation threat model and verification.
- Cancellation and failure semantics.

**Acceptance:**
- No arbitrary code in main app process.
- No broad host credentials or filesystem/network access.
- Resource limits enforced and tested.
- Long jobs use Phase 5 runtime.
- Unavailable isolation keeps arbitrary execution disabled.

### P6-WP05 — Statistical and numerical operations

**Goal:** Deliver a curated, validated set of numerical/statistical functions.

**Deliverables:**
- Operation catalog and typed contracts.
- Units/precision/tolerance handling where supported.
- Statistical assumptions and diagnostics.
- Numerical validation suite.
- Result schemas.

**Acceptance:**
- Known reference datasets and numerical answers tested.
- Failure/non-convergence is explicit.
- Statistical caveats are machine-readable and user-visible.
- No unsupported method presented as validated.

### P6-WP06 — Visualization and result renderer

**Goal:** Render faithful, accessible, interactive analytical outputs.

**Deliverables:**
- Declarative chart schema.
- Supported chart catalog.
- Table/result renderer.
- Underlying-row inspection.
- Export and accessibility support.

**Acceptance:**
- Rendered values reconcile with source results.
- Units, labels, filters and sampling disclosed.
- No silent row/series loss.
- Chart export preserves fidelity.

### P6-WP07 — Reproducibility, provenance and validation

**Goal:** Make every result auditable and reproducible to a declared level.

**Deliverables:**
- Execution manifest.
- Artifact digest and lineage.
- Validation framework.
- Reproducibility classification.
- Re-run/compare workflow.

**Acceptance:**
- Inputs, code/spec, environment, parameters and outputs traceable.
- Re-run reports differences honestly.
- Validation failure blocks publication of a result as complete.
- No false claim of bitwise reproducibility.

### P6-WP08 — Analytical workspace UX

**Goal:** Provide a simple default analysis flow and advanced inspectable workspace.

**Deliverables:**
- Dataset preview and schema panel.
- Natural-language analysis flow.
- Analysis canvas and result panel.
- Run history and inspector.
- Empty/loading/error/limit states.

**Acceptance:**
- Beginner can complete a basic analysis without seeing code.
- Advanced user can inspect steps and assumptions.
- User can correct or reject inferred types/transformations.
- UI reflects actual execution state and does not invent progress.

### P6-WP09 — Artifact lifecycle and portability

**Goal:** Preserve analysis projects and outputs across sessions and exports.

**Deliverables:**
- Artifact registry integration.
- Versioned analysis bundle.
- Export/import validation.
- Retention/deletion matrix.
- Cleanup and recovery procedures.

**Acceptance:**
- Export contains provenance and environment metadata.
- Import never auto-executes code.
- Source and derived artifacts remain distinct.
- Deletion and retention rules are enforced.

### P6-WP10 — Performance, security and V4 regression

**Goal:** Validate behavior under realistic data sizes, failures and adversarial inputs.

**Deliverables:**
- Performance profile and safe size thresholds.
- Isolation/security tests.
- Parser fuzzing and malformed input tests.
- Concurrency/storage tests.
- V4 compatibility report.
- Operational runbook.

**Acceptance:**
- No critical/high security issue remains in scope.
- Resource exhaustion is bounded.
- No data leakage across owners.
- V4 regression suite passes.
- Known limits are documented.

### P6-WP11 — Integrated Phase 6 acceptance

**Goal:** Demonstrate end-to-end analytical workflows and verify all universal gates.

**Deliverables:**
- End-to-end scenarios.
- Independent review report.
- Reproducibility demonstration.
- Failure/recovery demonstration.
- Final acceptance matrix.

**Acceptance:**
- All in-scope WPs accepted.
- Computed results trace to real execution.
- Security, privacy, portability and V4 gates pass.
- No merge/release implied by WP completion alone.

---

## 12. Required test matrix

| Area | Required scenarios |
|---|---|
| Intake | Malformed files, oversized files, wrong extension, parser errors, compressed bombs where relevant |
| Schema | Mixed types, locale-specific numbers, ambiguous dates, nulls, identifiers, nested data |
| Quality | Duplicates, missingness, outliers, empty data, high cardinality |
| Versioning | Same file reimport, changed content, changed schema, deleted source |
| Transformations | Filter, join, aggregate, pivot, type cast, null handling, invalid graph |
| Query | Injection attempts, unauthorized tables, read-only enforcement, timeout, result cap |
| Runtime | Worker crash, timeout, cancellation, memory exhaustion, stale worker |
| Security | Sandbox escape attempts, filesystem/network denial, secret leakage, malicious notebook/code |
| Statistics | Reference outputs, assumption violations, small sample, missing data, multiple comparisons |
| Numerics | Precision, tolerance, ill-conditioning, non-convergence, invalid dimensions |
| Simulation | Seed repeatability, parameter boundaries, stability, checkpoint/restart |
| Visualization | Axis scales, aggregation, units, missing values, sampling, export fidelity |
| Provenance | Dataset version, transformation lineage, code digest, environment capture |
| Reproducibility | Re-run same environment, changed dependency, changed source, nondeterministic method |
| Artifacts | Export/import, tampering, path traversal, retention, deletion, orphan cleanup |
| UX | Inferred assumption correction, no-data state, failure state, accessibility, responsive layout |
| Multi-user | Cross-owner access, artifact URL guessing, shared-source scope |
| V4 | Existing upload, document, retrieval, research, export and workspace behavior |

### 12.1 Reference corpus

Build a versioned test corpus with:
- Small clean CSV.
- Messy CSV with mixed types and missing values.
- XLSX with multiple sheets and formulas.
- JSON Lines with nested objects.
- Dataset with duplicate keys and join traps.
- Time series with gaps and time-zone boundaries.
- Unit-bearing physical measurements.
- Known statistical reference datasets.
- Numerically ill-conditioned examples.
- Deterministic simulation fixture.
- Malformed and adversarial files.

The corpus must be synthetic or appropriately licensed and contain no real user private data.

---

## 13. Acceptance gates and exit criteria

### Gate A — Repository and architecture evidence
- Existing capabilities inventoried.
- Execution boundary and dependencies verified.
- No competing runtime/queue.
- Contracts aligned with accepted earlier phases.

### Gate B — Data integrity and provenance
- Dataset versioning and source lineage.
- Explicit schema/quality profile.
- No silent mutation or promotion.
- Owner/scope enforcement.

### Gate C — Computation safety
- Isolation independently reviewed.
- Resource limits enforced.
- Arbitrary execution disabled where isolation is insufficient.
- Secrets and host access protected.

### Gate D — Analytical correctness
- Reference outputs pass.
- Transformations inspectable.
- Statistical assumptions and numerical tolerances explicit.
- Validation failures block false success.

### Gate E — Reproducibility
- Execution manifest complete.
- Re-run and comparison behavior demonstrated.
- Reproducibility class honest.
- Artifact digests validated.

### Gate F — Visualization integrity
- Charts reflect actual result data.
- Scales, units, filters and sampling disclosed.
- Accessibility and export fidelity tested.

### Gate G — Durability and lifecycle
- Long-running jobs use Phase 5.
- Cancellation/recovery safe.
- Artifacts versioned and portable.
- Retention/deletion enforced.

### Gate H — V4 and integrated acceptance
- V4 behavior preserved.
- Security, performance and regression suites pass.
- Operational runbook and limitations complete.
- Universal Integration & Acceptance Framework gates pass.

Phase 6 is not accepted because a spreadsheet was successfully plotted once. It is accepted when analytical outputs are trustworthy, traceable, reproducible to a declared standard, safely executed, and understandable.

---

## 14. Required engineering report

For each WP, Devin should report:

1. Branch and exact base commit.
2. Implementation commit(s).
3. Changed files and ownership.
4. Repository evidence supporting design choices.
5. Supported formats/operations and explicit exclusions.
6. Execution boundary and security controls.
7. Exact test commands, counts and outcomes.
8. Reference corpus coverage.
9. Performance and resource-limit measurements.
10. Provenance and reproducibility evidence.
11. Migration, retention, rollback and portability implications.
12. V4 regression results.
13. Deviations, risks, disabled features and unresolved questions.
14. Explicit self-assessment against universal acceptance gates.

The orchestrator independently reviews critical execution paths, schemas, validation logic, isolation, tests and real end-to-end behavior. Engineer-reported green tests are not automatic acceptance.

---

## 15. Preparation sequence and dependencies

Recommended sequence after the relevant earlier phases and contracts are accepted:

1. **P6-WP01 inventory** — establish actual capabilities and execution boundaries.
2. **P6-WP02 dataset model/intake** — align with Phase 2 source lifecycle.
3. **P6-WP03 analysis specification** — freeze typed plan and lineage contracts.
4. **P6-WP04 safe runtime adapter** — prove isolation and Phase 5 integration before arbitrary code.
5. **P6-WP05 numerical/statistical catalog** — build only validated operations.
6. **P6-WP06 visualization** — consume stable result contracts.
7. **P6-WP07 provenance/reproducibility** — can begin early and is required for final acceptance.
8. **P6-WP08 workspace UX** — prototype early, integrate against stable contracts.
9. **P6-WP09 artifact lifecycle** — align with Phase 4/5 ownership and retention.
10. **P6-WP10 security/performance/V4** — continuous and final.
11. **P6-WP11 integrated acceptance** — final.

### 15.1 Safe preparation before implementation authorization

- Repository and dependency inventory template.
- Supported-format prioritization.
- Threat model and isolation requirements.
- Reference test corpus design.
- Typed analysis/transform schema review.
- Visualization integrity checklist.
- Reproducibility manifest draft.
- UX wireframe and accessibility checklist.
- Performance benchmark plan.

### 15.2 Must wait

- New worker execution pathways.
- Arbitrary user/model code execution.
- New package installation or dependency expansion.
- Production data migrations.
- Database journal/pragma changes.
- External compute/data transfers.
- Enabling GPU or distributed workloads.
- Automatic indexing or knowledge promotion.
- Merge/release.

---

## 16. Repository questions to resolve

Devin should answer these from the live repository and tests, marking unknowns explicitly:

1. What data-analysis, spreadsheet, document-table, numerical, or visualization services already exist?
2. Which parsers and libraries are already installed, and what are their versions/licenses?
3. What is the current file quarantine and upload boundary?
4. What artifact/resource registry can be reused?
5. Is there any actual isolated execution environment today? What host permissions does it have?
6. Which operations currently run synchronously, in threads, subprocesses, or durable jobs?
7. How does SydneyJobRuntime represent long-running work and cancellation?
8. What databases own files, projects, artifacts, jobs, and user data?
9. What are actual storage/concurrency constraints from Phase 1 assessment?
10. What frontend visualization/table components are already available?
11. What export/import and retention contracts exist?
12. Which V4 workflows must remain unchanged?
13. What are practical CPU, memory, disk and dataset-size limits in supported deployment modes?
14. Which operations can be deterministic and which are environment-dependent?

No capability should be described as supported until its implementation and tests establish that fact.

---

## 17. Final architectural position

Phase 6 should make Rama analytically capable without making it careless with data or computation.

It should be able to inspect a dataset, propose a meaningful analysis, execute the work in a bounded environment, validate the output, visualize it faithfully, explain what the result does and does not establish, and preserve enough provenance for the user to inspect or reproduce it.

A number is not trustworthy because it looks precise. A chart is not trustworthy because it looks polished. A simulation is not reproducible because a seed was written down. Trust comes from the complete chain: source, transformation, execution, validation, environment, and interpretation.

**Phase 6 is the analytical engine room of Rama V5: real computation, faithful visualization, and reproducible results.**

Preparation only. The live repository, accepted contracts, and Integration & Acceptance Framework govern implementation.
