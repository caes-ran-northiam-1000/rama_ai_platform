import unittest
from unittest.mock import patch

from rama_slm.core.orchestrator import RamaOrchestrator
from rama_slm.engines.synthesis import SynthesisEngine


class FollowUpOnlyRepairTests(unittest.TestCase):
    def test_follow_up_only_draft_is_repaired_before_returning(self):
        orchestrator = object.__new__(RamaOrchestrator)
        orchestrator.generator = None
        orchestrator.synthesizer = SynthesisEngine()
        messages = [{"role": "user", "content": "What are the Four Noble Truths?"}]
        drafts = [
            "### Where would you like to explore next?\n- How do they relate to suffering?\n- What is the Eightfold Path?",
            "The Four Noble Truths explain suffering, its origin, its cessation, and the path leading to its cessation.",
        ]

        with patch.object(
            RamaOrchestrator,
            "_generate_messages",
            side_effect=[(drafts[0], "qwen3_shared"), (drafts[1], "qwen3_shared")],
        ) as generate:
            answer, flags, repaired, mode, _ = orchestrator._generate_checked(
                messages, 128, True, 0.7, 20, 0.8, 1.05, question=messages[-1]["content"],
            )

        self.assertIn("Four Noble Truths", answer)
        self.assertNotIn("Where would you like to explore next?", answer)
        self.assertTrue(repaired)
        self.assertNotIn("empty_response", flags)
        self.assertEqual(mode, "qwen3_shared")
        self.assertEqual(generate.call_count, 2)


if __name__ == "__main__":
    unittest.main()
