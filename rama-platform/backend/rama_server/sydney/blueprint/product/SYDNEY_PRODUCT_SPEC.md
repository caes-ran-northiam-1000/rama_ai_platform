# Sydney product specification

## Vision

Sydney is Rama’s local-first research and thinking workspace: a place where a
person can explore questions, organize projects, analyze documents, inspect
evidence, converse across threads, and produce trustworthy exports.

Sydney is not a chatbot wrapper. It is an evidence-first workbench.

## Primary users

| User | Primary need |
|---|---|
| Individual researcher | Organize research, analyze documents, inspect sources |
| Student | Understand difficult material with transparent evidence |
| Professional | Analyze policies, contracts, reports, and technical documents |
| Developer | Extend Rama through tools, plugins, APIs, and local automations |
| Administrator | Manage users, knowledge, feedback, jobs, security, and operations |

## Core jobs to be done

1. Ask a question and receive a clear, source-aware answer.
2. Organize related chats and documents into one project.
3. Upload and analyze a document without losing provenance.
4. Compare sources and identify disagreement.
5. Produce a summary, briefing, outline, or export.
6. Listen to an answer or dictate a message.
7. Extend Rama safely with tools and plugins.
8. Understand what the system knows, retrieved, inferred, and cannot verify.

## Product principles

1. **Evidence before assertion.** Sources, citations, and uncertainty are first-class.
2. **Local first.** Core functionality works without mandatory cloud services.
3. **User ownership.** Users control their projects, documents, chats, memory, and exports.
4. **Transparent provenance.** Every answer shows what was retrieved and what remains uncertain.
5. **Safe extensibility.** Tools and plugins have explicit permissions and audit trails.
6. **Progressive complexity.** Simple chat remains simple; advanced research tools are discoverable, not overwhelming.
7. **Reversible change.** Features ship behind flags and can be disabled safely.
8. **Honest intelligence.** The system distinguishes facts, interpretations, disagreements, and speculation.

## Primary user journeys

### Research project

1. User creates “Climate Policy Research.”
2. User adds three chats: background, policy analysis, drafting.
3. User uploads PDFs, Markdown notes, and a treaty.
4. User asks a question across project documents.
5. Sydney retrieves relevant passages, identifies conflicts, and cites sources.
6. User inspects sources and saves a useful answer to project notes.
7. User exports the project as a ZIP.

### Treaty review

1. User uploads a treaty PDF.
2. Sydney extracts text and detects that it is a structured legal/policy document.
3. User requests treaty analysis.
4. Sydney identifies parties, dates, definitions, obligations, dispute mechanisms, and ambiguities.
5. Sydney clearly states that this is analytical review, not legal advice.
6. User asks follow-up questions with clause-level provenance.

### Voice research

1. User dictates a question.
2. Sydney transcribes it locally where browser support is available.
3. User reviews and edits the transcript.
4. Sydney answers with sources.
5. User listens to the answer aloud with sentence highlighting.

## Non-goals

Sydney does not:

- Replace human judgment.
- Provide legal, medical, financial, or safety-critical advice as authoritative.
- Automatically trust feedback.
- Send private data to external services.
- Train models without explicit consent and configuration.
- Replace Rama’s daemon, account system, or canonical data contracts.
- Claim that automated evaluation proves factual correctness.

## Success metrics

| Metric | Target |
|---|---|
| Task completion | Users can complete a project workflow without support |
| Retrieval quality | Recall@5 and MRR improve over legacy retrieval |
| Citation integrity | Zero accepted citations to unsupplied source IDs |
| Answer transparency | Every grounded answer exposes sources and uncertainty |
| Reliability | Background jobs survive restart and duplicate submission |
| Performance | Chat remains responsive during background work |
| Adoption | Users return to projects and documents rather than using isolated chats |
| Safety | No unauthorized tool execution, data leakage, or cross-user access |
