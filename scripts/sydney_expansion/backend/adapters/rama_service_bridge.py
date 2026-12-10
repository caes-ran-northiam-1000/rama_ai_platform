"""Example bridge between Rama services and Sydney.

This is a template, not a drop-in replacement. The agent must replace the
`TODO` callables with the real Rama service methods after inspecting the live
repository.
"""
from __future__ import annotations

from typing import Any, Mapping

from .retrieval_adapter import SydneyRagService
from .response_pipeline import build_generation_context, validate_generated_answer


class RamaSydneyBridge:
    def __init__(self, rama_retrieval_service: Any, feature_flags: Mapping[str, bool]) -> None:
        self.rama = rama_retrieval_service
        self.flags = dict(feature_flags)
        self.rag = SydneyRagService(
            lexical_search=self._lexical_search,
            vector_search=self._vector_search,
        )

    def _lexical_search(self, query: str, limit: int):
        # TODO: Replace with Rama's actual BM25/lexical search API.
        # Example expected shape:
        # return self.rama.search_lexical(query=query, limit=limit)
        raise NotImplementedError("Connect Rama lexical retrieval service")

    def _vector_search(self, query: str, limit: int):
        if not self.flags.get("sydney_rag_v1"):
            return []
        # TODO: Replace with Rama's actual semantic/vector search API.
        # Example expected shape:
        # return self.rama.search_semantic(query=query, limit=limit)
        raise NotImplementedError("Connect Rama semantic retrieval service")

    def prepare_generation(self, question: str, conversation_context: str = "") -> dict:
        result = self.rag.retrieve(question, conversation_context=conversation_context)
        return {
            **result,
            "generation_context": build_generation_context(
                question=question,
                records=result["records"],
                conversation_context=conversation_context,
            ),
        }

    def finalize_response(self, answer: str, records: list[dict]) -> dict:
        if not self.flags.get("sydney_rag_v1"):
            return {
                "answer": answer,
                "citation_report": {"valid": True, "citations": []},
                "conflicts": [],
                "source_ids": [],
                "delivery_allowed": True,
                "review_required": False,
            }
        return validate_generated_answer(answer, records)
