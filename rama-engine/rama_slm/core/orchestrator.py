from __future__ import annotations

import re
from pathlib import Path

from ..engines.input_processor import process_input
from ..engines.language_policy import check_english_output, is_english_document
from ..engines.perspective import PerspectiveEngine
from ..engines.sentiment_adapter import SentimentAdapter
from ..engines.synthesis import SynthesisEngine
from ..knowledge.retriever import BM25Retriever, FeedbackTSVRetriever
from ..knowledge.store import tokenize
from ..model.checkpoint import load_checkpoint
from ..model.generation import generate
from ..training.common import select_device

class RamaOrchestrator:
    """Coordinates one model and deterministic analysis components; no agent loops."""
    def __init__(self, knowledge_path, checkpoint=None, sentiment_script=None, sentiment_model=None,
                 device="auto", generator_backend="scratch", model_path=None,
                 generation_config=None, adapter_path=None, feedback_path=None,
                 retrieval_config=None, model_precision="auto", trust_remote_code=False,
                 model_revision=None):
        self.retriever = BM25Retriever.from_store(knowledge_path)
        self.feedback_retriever = FeedbackTSVRetriever(feedback_path) if feedback_path else None
        self.perspectives = PerspectiveEngine()
        self.synthesizer = SynthesisEngine()
        self.generation_config = generation_config or {}
        self.retrieval_config = retrieval_config or {}
        self.semantic_index = None
        self.semantic_error = None
        self.generator_backend = generator_backend
        self.model = self.tokenizer = self.device = None
        self.generator = None
        self.model_load_note = None
        if generator_backend == "transformers":
            if model_path:
                from ..model.transformers_generator import TransformersGenerator
                self.generator = TransformersGenerator(
                    model_path,
                    device=device,
                    adapter_path=adapter_path,
                    generation_config=self.generation_config,
                    precision=model_precision,
                    trust_remote_code=trust_remote_code,
                    revision=model_revision,
                )
                self.model, self.tokenizer = self.generator.model, self.generator.tokenizer
                self.device = self.generator.device
            else:
                self.model_load_note = "Transformers is selected but no model reference is configured."
        elif generator_backend == "scratch" and checkpoint:
            self.device = select_device(device)
            self.model, self.tokenizer, _ = load_checkpoint(checkpoint, device=self.device)
        elif generator_backend not in {"scratch", "transformers"}:
            raise ValueError(f"Unsupported generator backend {generator_backend!r}.")
        if bool(sentiment_script) != bool(sentiment_model):
            raise ValueError("Sentiment integration needs both a classifier script and a model path.")
        self.sentiment = SentimentAdapter(sentiment_script, sentiment_model) if sentiment_script and sentiment_model else None

    def _relevant_documents(self, question: str, tags: list[str] | None = None,
                            include_feedback: bool = True) -> list[dict]:
        terms = set(tokenize(question))
        if not terms:
            return []
        query_specs = [question, *(f"{question} {tag}" for tag in (tags or []))]
        retrievers = [(self.retriever, 1.0)]
        if include_feedback and self.feedback_retriever is not None:
            # Feedback examples can guide coverage, while the reviewed corpus keeps
            # the stronger rank weight because feedback is not scholarly authority.
            retrievers.append((self.feedback_retriever, 0.8))
        ranked: dict[str, dict] = {}
        fused_scores: dict[str, float] = {}
        for retriever, source_weight in retrievers:
            for query in query_specs:
                for rank, document in enumerate(retriever.search(query, limit=5), start=1):
                    if not is_english_document(document):
                        continue
                    document_terms = set(tokenize(" ".join(str(document.get(key, "")) for key in
                        ("question", "instruction", "topic", "tags", "perspective", "text"))))
                    if not terms & document_terms:
                        continue
                    identity = document.get("document_id") or document.get("record_id") or str(id(document))
                    fused_scores[identity] = fused_scores.get(identity, 0.0) + source_weight / rank
                    if identity not in ranked or document.get("score", 0) > ranked[identity].get("score", 0):
                        ranked[identity] = dict(document)
        for identity, document in ranked.items():
            document["score"] = fused_scores[identity]
        return sorted(ranked.values(), key=lambda item: -item.get("score", 0))[:8]

    @staticmethod
    def _is_small_talk(question: str) -> bool:
        return bool(re.fullmatch(
            r"\s*(?:hi|hello|hey|hiya|greetings|thanks|thank you|good morning|good afternoon|good evening|how are you(?: doing)?)[!.?,\s]*",
            question,
            re.IGNORECASE,
        ))

    @staticmethod
    def _input_sentence_count(question: str) -> int:
        """Count sentence-ending punctuation, treating an unpunctuated prompt as one sentence."""
        text = str(question).strip()
        if not text:
            return 0
        text = re.sub(r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc)\.", "abbr", text, flags=re.I)
        text = re.sub(r"\b(?:e\.g|i\.e|U\.S|U\.K|a\.m|p\.m)\.", "abbr", text, flags=re.I)
        text = re.sub(r"\b(?:[A-Z]\.){2,}", "abbr", text)
        text = re.sub(r"\d+\.\d+", "number", text)
        endings = re.findall(r"[.!?]+[\"')\]]*(?=\s|$)", text)
        return max(1, len(endings))

    _RETRIEVAL_EXPANSIONS = {
        "certainty": "epistemology knowledge truth justification skepticism",
        "certain": "epistemology knowledge truth justification skepticism",
        "knowledge": "epistemology belief justification truth experience",
        "mathematics": "math numbers mathematical realism platonism formalism constructivism",
        "mathematical": "math numbers mathematical realism platonism formalism constructivism",
        "discover": "discovered discovery mathematical realism platonism abstract objects",
        "discovered": "discover discovery realism platonism independently existing abstract objects",
        "construct": "constructed construction constructivism formalism human conventions",
        "constructed": "construct construction constructivism formalism human conventions",
        "free": "free will agency choice autonomy determinism compatibilism",
        "will": "free will agency choice autonomy determinism compatibilism",
        "decision": "decisions agency free will choice autonomy determinism compatibilism",
        "decisions": "decision agency free will choice autonomy determinism compatibilism",
        "action": "actions agency free will choice autonomy determinism compatibilism",
        "actions": "action agency free will choice autonomy determinism compatibilism",
        "desire": "desires motivation agency free will choice autonomy",
        "desires": "desire motivation agency free will choice autonomy",
        "thought": "thoughts mind agency unconscious cognition",
        "thoughts": "thought mind agency unconscious cognition",
        "own": "ownership agency autonomy free will choice",
        "absolute": "certainty epistemology skepticism knowledge",
        "society": "political philosophy justice equality liberty freedom collective wellbeing common good",
        "good": "justice ethics equality liberty collective wellbeing common good virtue",
        "consciousness": "mind awareness subjective experience physicalism emergence panpsychism",
        "conscious": "mind awareness subjective experience physicalism emergence panpsychism",
    }

    @staticmethod
    def _document_terms(document: dict) -> set[str]:
        return set(tokenize(" ".join(str(document.get(key, "")) for key in
            ("question", "instruction", "topic", "tags", "perspective", "text"))))

    @classmethod
    def _query_variants(cls, question: str, concept: str | None = None) -> list[tuple[str, float]]:
        fillers = {"can", "could", "would", "ever", "something", "human", "humans", "people", "make", "makes",
                   "what", "why", "how", "does", "do", "is", "are", "the", "this", "that", "with", "from",
                   "about", "into", "when", "where", "whether", "extent", "genuinely", "fundamentally"}
        terms = list(dict.fromkeys(tokenize(question)))
        focused = [term for term in terms if term not in fillers]
        expanded: list[str] = []
        for term in focused:
            expanded.extend(cls._RETRIEVAL_EXPANSIONS.get(term, "").split())
        variants: list[tuple[str, float]] = [(question, 1.0)]
        if focused:
            variants.append((" ".join(focused), 0.85))
        if expanded:
            variants.append((" ".join(dict.fromkeys([*focused, *expanded])), 0.75))
        if concept:
            variants.append((f"{concept} definition concepts debates perspectives", 0.8))
        unique: dict[str, float] = {}
        for query, weight in variants:
            key = " ".join(tokenize(query))
            if key:
                unique[key] = max(weight, unique.get(key, 0.0))
        return [(query, weight) for query, weight in list(unique.items())[:4]]

    def _retrieve_related(self, question: str, parsed: dict, history: list[dict]) -> list[dict]:
        """Expand a query, fuse independent BM25 rankings, filter weak matches, then diversify."""
        if self._is_small_talk(question):
            return []
        user_turns = [turn["content"].strip() for turn in history if turn["role"] == "user"]
        followup = len(tokenize(question)) <= 5 or question.casefold().lstrip().startswith(
            ("and ", "what about", "why is that", "how about", "what does that", "why does that", "how does that")
        )
        context_query = f"{user_turns[-1]} {question}" if followup and user_turns else question
        concept = self.synthesizer.concept_from_question(question)
        query_variants = self._query_variants(context_query, concept)
        core_terms = set(tokenize(question)) - {"can", "could", "would", "ever", "something", "human", "humans", "people",
            "make", "makes", "what", "why", "how", "does", "the", "this", "that", "with", "from", "about", "whether", "extent"}
        expanded_core_terms = set(core_terms)
        for term in core_terms:
            expanded_core_terms.update(tokenize(self._RETRIEVAL_EXPANSIONS.get(term, "")))
        ranked: dict[str, dict] = {}
        fused: dict[str, float] = {}
        for query, weight in query_variants:
            for rank, document in enumerate(self.retriever.search(query, limit=20), start=1):
                identity = str(document.get("document_id") or document.get("record_id") or id(document))
                doc_terms = self._document_terms(document)
                doc_blob = " ".join(str(document.get(key, "")) for key in ("question", "topic", "tags", "text")).casefold()
                if re.search(r"\bmathemat(?:ic|ics|ical)\b", question, re.I):
                    math_markers = ("mathemat", "abstract object", "numbers", "platon", "nominal", "formalism", "constructiv", "mathematical truth")
                    if not any(marker in doc_blob for marker in math_markers):
                        continue
                if re.search(r"\b(?:society|social order|good government)\b", question, re.I):
                    civic_markers = ("political", "government", "justice", "equality", "liberty", "freedom", "rights", "common good", "social responsibility")
                    if not any(marker in doc_blob for marker in civic_markers):
                        continue
                if re.search(r"\b(?:decisions?|actions?|desires?|thoughts?|our own|agency|free will)\b", question, re.I):
                    agency_markers = ("free will", "agency", "freedom", "choice", "autonomy", "determinism", "fate", "desire", "ziran", "self-control")
                    if not any(marker in doc_blob for marker in agency_markers):
                        continue
                if re.search(r"\b(?:certainty|knowledge|know something|skepticism|skeptic)\b", question, re.I):
                    epistemic_markers = ("certainty", "knowledge", "know something", "skeptic", "belief", "justification", "fallible", "epistemology", "truth")
                    if not any(marker in doc_blob for marker in epistemic_markers):
                        continue
                doc_terms = self._document_terms(document)
                direct_overlap = core_terms & doc_terms
                alias_overlap = (expanded_core_terms - core_terms) & doc_terms
                if len(core_terms) <= 2:
                    if not direct_overlap and not alias_overlap:
                        continue
                elif len(direct_overlap) < 2 and len(alias_overlap) < 2 and not (direct_overlap and alias_overlap):
                    continue
                coverage = min(1.0, len(direct_overlap) / max(1, min(5, len(core_terms))))
                coverage += 0.35 * min(1.0, len(alias_overlap) / 3)
                fused[identity] = fused.get(identity, 0.0) + weight / (30 + rank) + 0.18 * coverage
                if identity not in ranked or document.get("score", 0) > ranked[identity].get("score", 0):
                    ranked[identity] = dict(document)
        if self.retrieval_config.get("semantic_enabled"):
            try:
                if self.semantic_index is None:
                    from ..knowledge.semantic import TransformersEmbeddingIndex

                    self.semantic_index = TransformersEmbeddingIndex(
                        self.retrieval_config["embedding_model"],
                        self.retrieval_config["semantic_index"],
                        device=self.retrieval_config.get("semantic_device", "cpu"),
                        chunk_tokens=int(self.retrieval_config.get("chunk_tokens", 180)),
                        overlap_tokens=int(self.retrieval_config.get("chunk_overlap_tokens", 35)),
                        max_sequence_tokens=int(self.retrieval_config.get("max_sequence_tokens", 256)),
                        batch_size=int(self.retrieval_config.get("embedding_batch_size", 32)),
                        pooling=self.retrieval_config.get("pooling", "auto"),
                        query_prefix=self.retrieval_config.get("query_prefix", ""),
                        document_prefix=self.retrieval_config.get("document_prefix", ""),
                        revision=self.retrieval_config.get("revision"),
                        trust_remote_code=bool(self.retrieval_config.get("trust_remote_code", False)),
                        precision=self.retrieval_config.get("precision", "auto"),
                    )
                    documents = getattr(self.retriever, "documents", None)
                    if documents is None:
                        raise ValueError("Semantic retrieval requires source documents; SQLite-only indexes support BM25 search.")
                    self.semantic_index.ensure_index(documents)
                semantic_results = self.semantic_index.search(context_query, limit=20)
                for rank, document in enumerate(semantic_results, start=1):
                    identity = str(document.get("document_id") or document.get("record_id") or id(document))
                    fused[identity] = fused.get(identity, 0.0) + 0.8 / (30 + rank)
                    if identity not in ranked:
                        ranked[identity] = dict(document)
            except Exception as exc:
                self.semantic_error = str(exc)
        for identity, document in ranked.items():
            document["score"] = fused[identity]
        candidates = sorted(ranked.values(), key=lambda item: -item.get("score", 0))
        if not candidates:
            return []
        selected: list[dict] = []
        selected_terms: list[set[str]] = []
        topic_counts: dict[str, int] = {}
        for document in candidates:
            terms = self._document_terms(document)
            if any(len(terms & previous) / max(1, len(terms | previous)) > 0.88 for previous in selected_terms):
                continue
            topic = str(document.get("topic") or document.get("tags") or "").casefold().strip()
            if topic and topic_counts.get(topic, 0) >= 3 and len(candidates) - len(selected) > 1:
                continue
            selected.append(document)
            selected_terms.append(terms)
            if topic:
                topic_counts[topic] = topic_counts.get(topic, 0) + 1
            if len(selected) >= 5:
                break
        if parsed["tags"]:
            requested = {name.casefold() for name in parsed["tags"]}
            tagged = [doc for doc in selected if requested & set(tokenize(str(doc.get("tags", "")) + " " + str(doc.get("text", ""))))]
            if tagged:
                selected = tagged
        return selected

    def _generate_messages(self, messages: list[dict[str, str]], max_new_tokens: int, do_sample: bool,
                           temperature: float, top_k: int, top_p: float,
                           repetition_penalty: float) -> tuple[str, str]:
        if self.generator is not None:
            return self.generator.generate(
                messages, max_new_tokens=max_new_tokens, do_sample=do_sample, temperature=temperature,
                top_k=top_k, top_p=top_p, repetition_penalty=repetition_penalty,
            ).strip(), "transformers_independent"
        prompt = "\n\n".join(message["content"] for message in messages)
        return generate(
            self.model, self.tokenizer, prompt, max_new_tokens=max_new_tokens,
            temperature=temperature, top_k=top_k, device=self.device,
            do_sample=do_sample, top_p=top_p,
            repetition_penalty=repetition_penalty,
        ).strip(), "scratch_model_independent"

    def _generate_checked(self, messages: list[dict[str, str]], max_new_tokens: int, do_sample: bool,
                          temperature: float, top_k: int, top_p: float, repetition_penalty: float,
                          allowed_citations: set[str] | None = None,
                          require_citations: bool = False, question: str = "",
                          citation_sources: list[dict] | None = None) -> tuple[str, list[str], bool, str, dict]:
        answer, mode = self._generate_messages(
            messages, max_new_tokens, do_sample, temperature, top_k, top_p,
            repetition_penalty,
        )
        generation_info = dict(getattr(self.generator, "last_generation_info", {})) if self.generator is not None else {}
        if require_citations and citation_sources:
            answer = self.synthesizer.attach_matching_source_citations(answer, citation_sources)
        flags = self.synthesizer.response_quality_flags(answer, allowed_citations, require_citations, question)
        repairable = {"empty_response", "empty_section", "duplicate_paragraph", "near_duplicate_paragraphs", "duplicate_sentence", "repeated_phrases",
                      "possibly_incomplete_ending", "weak_question_relevance", "missing_citations", "invalid_citations", "non_english_output"}
        if flags and set(flags) & repairable and (answer or "empty_response" in flags):
            allowed = ", ".join(sorted(allowed_citations or set())) or "none"
            repair_messages = [*messages,
                {"role": "assistant", "content": answer},
                {"role": "user", "content": (
                    ("The prior generation returned no usable answer. Produce a direct, complete answer to the original question. "
                     if not answer else
                     "Make one targeted repair to the draft below. Preserve its useful reasoning and answer to the original question. ")
                    + "Fix only these diagnosed issues: " + ", ".join(flags) + ". Make the opening answer the original question directly. "
                    + ("Write the entire answer in English only. " if "non_english_output" in flags else "")
                    + "Remove repeated claims or phrases, complete any unfinished thought, "
                    + "and use only these citation IDs for source claims: " + allowed + ". Do not add unsupported claims or expand merely for length. "
                    + "Return the corrected answer only."
                )},
            ]
            repaired, _ = self._generate_messages(repair_messages, min(max_new_tokens, 500), False,
                temperature, 1, top_p, repetition_penalty)
            repair_info = dict(getattr(self.generator, "last_generation_info", {})) if self.generator is not None else {}
            if require_citations and citation_sources:
                repaired = self.synthesizer.attach_matching_source_citations(repaired, citation_sources)
            repaired_flags = self.synthesizer.response_quality_flags(repaired, allowed_citations, require_citations, question)
            language_issue_fixed = "non_english_output" in flags and "non_english_output" not in repaired_flags
            if repaired and "non_english_output" not in repaired_flags and (language_issue_fixed or "empty_response" in flags or len(repaired_flags) < len(flags)):
                return repaired, repaired_flags, True, mode, {"draft": generation_info, "repair": repair_info, "final": repair_info}
            if repair_info:
                generation_info = {"draft": generation_info, "repair": repair_info, "final": generation_info}
        if "non_english_output" in flags:
            safe_answer = "I could not produce a reliable English-only answer this time. Please try again with the same question."
            return safe_answer, list(dict.fromkeys([*flags, "language_retry_failed"])), False, mode, generation_info
        return answer, flags, False, mode, generation_info

    def answer(self, question: str, max_new_tokens: int | None = None, include_sentiment: bool = True,
               history: list[dict] | None = None, conversation_mode: bool = False,
               user_feedback: dict | str | None = None, do_sample: bool | None = None,
               temperature: float | None = None, top_k: int | None = None,
               system_prompt: str | None = None, stage: str = "both",
               response_profile: str = "automatic", independent_answer: str | None = None,
               top_p: float | None = None,
               repetition_penalty: float | None = None) -> dict:
        """Generate a model draft and a final answer enriched by relevant Rama records."""
        if stage not in {"both", "independent", "corpus"}:
            raise ValueError("stage must be 'both', 'independent', or 'corpus'.")
        if response_profile not in {"automatic", "concise", "standard", "deep", "comprehensive"}:
            raise ValueError("response_profile must be automatic, concise, standard, deep, or comprehensive.")
        parsed = process_input(question)
        history = [turn for turn in (history or [])
                   if isinstance(turn, dict) and turn.get("role") in {"user", "assistant"}
                   and isinstance(turn.get("content"), str) and turn["content"].strip()]
        small_talk = self._is_small_talk(question)
        sentence_count = self._input_sentence_count(question)
        automatic_depth = "concise" if small_talk else self.synthesizer.answer_depth(
            question, parsed, [], conversation_mode or bool(history)
        )
        generation_options = self.generation_config
        token_budgets = generation_options.get("token_budgets", {})
        defaults = {"concise": 32768, "standard": 32768, "in_depth": 32768, "comprehensive": 32768}
        depth_alias = {"deep": "in_depth"}
        answer_depth = automatic_depth if response_profile == "automatic" else depth_alias.get(response_profile, response_profile)
        if response_profile == "automatic" and self.generator is None and generation_options.get("sentence_token_budgets"):
            sentence_budgets = generation_options["sentence_token_budgets"]
            budget_key = "5_or_more" if sentence_count >= 5 else str(sentence_count)
            token_budget = int(sentence_budgets.get(budget_key, defaults.get(answer_depth, 900)))
        else:
            budget_key = "deep" if response_profile == "deep" else answer_depth
            configured = generation_options.get("response_profiles", {})
            token_budget = int(configured.get(budget_key, token_budgets.get(answer_depth, defaults.get(answer_depth, 900))))
        if max_new_tokens is not None:
            if max_new_tokens < 1:
                raise ValueError("A maximum-token override must be positive.")
            token_budget = int(max_new_tokens)
        do_sample = bool(generation_options.get("do_sample", True)) if do_sample is None else do_sample
        temperature = float(generation_options.get("temperature", 0.7)) if temperature is None else temperature
        top_k = int(generation_options.get("top_k", 64)) if top_k is None else top_k
        top_p = float(generation_options.get("top_p", 0.95)) if top_p is None else top_p
        repetition_penalty = (
            float(generation_options.get("repetition_penalty", 1.08))
            if repetition_penalty is None else repetition_penalty
        )
        if token_budget < 1 or temperature <= 0 or top_k < 0 or not 0 < top_p <= 1 or repetition_penalty <= 0:
            raise ValueError("Generation needs a positive token budget and valid sampling settings.")

        feedback_document = user_feedback if isinstance(user_feedback, dict) else None
        if user_feedback is None and self.feedback_retriever is not None:
            feedback_document = self.feedback_retriever.find_exact(question)
        if isinstance(feedback_document, dict) and not is_english_document(feedback_document):
            feedback_document = None
        if isinstance(user_feedback, str) and user_feedback.strip():
            feedback_text = user_feedback.strip() if check_english_output(user_feedback)[0] else ""
        elif isinstance(feedback_document, dict):
            candidate_feedback = str(feedback_document.get("output", "")).strip()
            feedback_text = candidate_feedback if check_english_output(candidate_feedback)[0] else ""
        else:
            feedback_text = ""

        answer = ""
        mode = "transformers_independent" if self.generator is not None else "scratch_model_independent"
        independent_status = "not_requested" if stage == "corpus" else "pending"
        independent_flags: list[str] = []
        independent_repaired = False
        independent_generation = None
        retrieved: list[dict] = []
        retrieval_error = ""
        if stage in {"both", "corpus"}:
            try:
                retrieved = self._retrieve_related(question, parsed, history)
            except Exception as exc:
                retrieval_error = str(exc)

        if stage in {"both", "independent"}:
            independent_messages = self.synthesizer.build_independent_messages(
                parsed, history, system_prompt, user_feedback=feedback_text or None,
                answer_depth=answer_depth,
            )
            answer, independent_flags, independent_repaired, mode, independent_generation = self._generate_checked(
                independent_messages, token_budget, do_sample, temperature, top_k, top_p, repetition_penalty,
                question=question,
            )
            independent_status = "complete" if answer and "language_retry_failed" not in independent_flags else "error"

        corpus_response = ""
        corpus_sources: list[dict] = []
        corpus_status = "not_requested" if stage == "independent" else "pending"
        corpus_flags: list[str] = []
        corpus_repaired = False
        corpus_generation = None
        if stage in {"both", "corpus"}:
            try:
                draft = answer if stage == "both" else str(independent_answer or "")
                corpus_messages = self.synthesizer.build_corpus_messages(
                    parsed, retrieved, history, independent_answer=draft, answer_depth=answer_depth,
                    system_prompt=system_prompt,
                    user_feedback=feedback_text or None,
                )
                allowed_citations = {
                    str(doc.get("record_id") or doc.get("document_id"))
                    for doc in retrieved if doc.get("record_id") or doc.get("document_id")
                }
                corpus_response, corpus_flags, corpus_repaired, _, corpus_generation = self._generate_checked(
                    corpus_messages, token_budget, do_sample, temperature, top_k, top_p, repetition_penalty,
                    allowed_citations if retrieved else None, bool(retrieved), question, retrieved,
                )
                corpus_status = "error" if "language_retry_failed" in corpus_flags else (
                    "complete" if retrieved and corpus_response else (
                    "no_relevant_records" if not retrieved and corpus_response else "error"
                ))
                if retrieval_error:
                    corpus_status = "error"
                    corpus_flags.append("retrieval_error")
                corpus_sources = [
                    {key: doc.get(key) for key in ("record_id", "document_id", "source_location", "score", "question", "topic", "tags", "language", "text")
                     if doc.get(key) is not None}
                    for doc in retrieved[:8]
                ]
            except Exception as exc:
                corpus_status = "error"
                corpus_response = f"The corpus-grounded response could not be generated: {exc}"
                if retrieval_error:
                    corpus_flags.append("retrieval_error")

        if self.generator is not None:
            self.device = self.generator.device
        model_name = "Transformers model" if self.generator is not None else "The configured scratch model"
        if "language_retry_failed" in independent_flags:
            generation_note = f"{model_name} could not produce an English-only answer; the non-English draft was withheld."
        elif stage == "independent":
            generation_note = f"{model_name} prepared an initial answer draft."
        elif corpus_status == "error":
            generation_note = f"{model_name} produced an answer, but Rama retrieval or source checking reported an error."
        elif corpus_status == "no_relevant_records":
            generation_note = f"{model_name} answered from learned knowledge; no directly relevant Rama records were found."
        else:
            generation_note = f"{model_name} synthesized the answer using relevant Rama records where available."
        fallback_note = getattr(self.generator, "device_fallback_note", None)
        if "language_retry_failed" in corpus_flags and "language_retry_failed" not in independent_flags:
            generation_note = f"{model_name} could not produce an English-only source-grounded answer; the non-English draft was withheld."
        if fallback_note:
            generation_note += " " + fallback_note
        feedback_record_id = (feedback_document.get("record_id") or feedback_document.get("document_id")
                              if isinstance(feedback_document, dict) else None)
        if feedback_text:
            generation_note += " A saved correction for this exact question was supplied as optional guidance."
        final_answer = corpus_response if corpus_response else answer
        final_answer, follow_up_questions = self.synthesizer.split_follow_up_questions(final_answer, question)
        answer, _independent_followups = self.synthesizer.split_follow_up_questions(answer)
        result = {
            "answer": answer if stage == "independent" else final_answer,
            "independent_answer": answer if stage in {"both", "independent"} else (independent_answer or ""),
            "final_answer": answer if stage == "independent" else final_answer,
            "corpus_response": corpus_response,
            "follow_up_questions": [{"question": item} for item in follow_up_questions],
            "mode": mode, "topic": parsed["topic"], "reasoning_mode": parsed["reasoning_mode"],
            "response_depth": answer_depth, "response_profile": response_profile,
            "input_sentence_count": sentence_count,
            "generation_token_budget": token_budget, "independent_status": independent_status,
            "corpus_status": corpus_status, "independent_generation": independent_generation,
            "corpus_generation": corpus_generation, "quality_metric_status": None,
            "corpus_available": bool(corpus_sources), "sources": corpus_sources, "corpus_sources": corpus_sources,
            "feedback_guidance_used": bool(feedback_text),
            "feedback_record_id": feedback_record_id, "generation_note": generation_note,
            "evaluation": {
                "flags": sorted(set(independent_flags + corpus_flags)),
                "independent_flags": independent_flags, "corpus_flags": corpus_flags,
                "language_policy": "english_by_default",
                "language_retry_failed": "language_retry_failed" in independent_flags or "language_retry_failed" in corpus_flags,
                "independent_repaired": independent_repaired, "corpus_repaired": corpus_repaired,
                "source_count": len(corpus_sources), "answer_characters": len(answer),
                "corpus_answer_characters": len(corpus_response),
                "scope_note": "The web chat retrieves Rama records before generation; the final answer uses relevant records where available and falls back to model knowledge when none are found.",
            },
        }
        result["generation_device"] = (
            (corpus_generation or {}).get("device") if stage in {"both", "corpus"}
            else (independent_generation or {}).get("device")
        ) or self.device

        if self.sentiment is not None and include_sentiment:
            result["sentiment"] = self.sentiment.analyze(question)
        return result
