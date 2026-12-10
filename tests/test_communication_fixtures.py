"""Golden-fixture tests for the communication intent layer.

Each case pins a question (plus optional history/settings) to expected plan
fields — actual current behavior, so regressions surface immediately.
Comments mark places where the pinned value looks like a coverage gap worth
revisiting (e.g. word-numbers, story/code formats, audience levels).
"""
import json
import unittest

from webapp.communication import evaluate_response, plan_response

HIST_TWO_TURNS = [
    {"role": "user", "text": "What is the libertarian view of free will?"},
    {"role": "assistant", "text": "Libertarians emphasize individual choice."},
]


class PlanFixtures(unittest.TestCase):
    # (question, kwargs, {field: expected}) — tuple fields assert containment.
    CASES = [
        # --- depth / word targets -------------------------------------------
        ("Explain this.", {}, {"depth": "detailed", "execution_mode": "standard"}),
        ("Briefly explain consciousness.", {}, {"depth": "brief"}),
        ("Explain this in detail.", {}, {"depth": "detailed"}),
        ("Explain this comprehensively.", {}, {"depth": "comprehensive"}),
        ("Give me a comprehensive answer of at least 300 words.", {},
         {"minimum_words": 300, "hard_minimum_words": True}),
        ("Explain this in no more than 100 words.", {},
         {"maximum_words": 100, "hard_maximum_words": True}),
        ("Explain this comprehensively in 100 words.", {},
         {"minimum_words": 100, "maximum_words": 100}),
        ("Write 250 words about ethics.", {}, {"minimum_words": 250}),
        ("Keep it under 50 words.", {}, {"maximum_words": 49}),
        # GAP: spelled-out numbers ("fifty") are not parsed — falls back to band.
        ("About 2,000 words on the self.", {},
         {"minimum_words": 1800, "maximum_words": 2200, "execution_mode": "fast"}),
        # --- negation / quoting ----------------------------------------------
        ('Do not analyze this; just define the word "elaborate".', {},
         {"depth": "standard"}),
        ("Don't compare them; explain each.", {}, {}),
        ('He said "compare and contrast" sarcastically.', {}, {}),
        # --- formats -----------------------------------------------------------
        ("Explain this as a table.", {}, {"response_format": "table"}),
        ("Give me bullet points on wu wei.", {}, {"response_format": "bullets"}),
        ("Write a report on Buddhist ethics.", {}, {"response_format": "report"}),
        # GAP: narrative/code formats are not detected — falls back to prose.
        ("Explain this like a story.", {}, {"response_format": "prose"}),
        ("Write python code for this.", {}, {"response_format": "prose"}),
        # --- intents ------------------------------------------------------------
        ("Compare Aristotle and Buddha on the self.", {},
         {"intents": ("comparison",)}),
        ("Critically evaluate the Buddhist account of no-self.", {},
         {"intents": ("critical_evaluation",)}),
        # GAP: no dedicated causal intent — causal questions get direct_answer.
        ("What caused the French Revolution?", {}, {"intents": ("direct_answer",)}),
        ("Define wu wei.", {}, {"intents": ("explanation",), "operations": ("explain",)}),
        ("How does wu wei shape leadership?", {},
         {"intents": ("reasoning",), "operations": ("explain_reasoning",)}),
        ("Give me three examples of stoic practice.", {}, {"intents": ("examples",)}),
        # GAP: pros/cons phrasing is not detected as evaluation intent.
        ("What are the pros and cons of determinism?", {}, {"intents": ("direct_answer",)}),
        # --- operations ---------------------------------------------------------
        ("Compare X and Y.", {}, {"operations": ("compare",)}),
        ("Evaluate this claim.", {}, {"operations": ("evaluate",)}),
        # --- user level / teaching ----------------------------------------------
        ("Explain this in detail using simple language.", {}, {"user_level": "beginner"}),
        # GAP: explicit audience phrases ("five-year-old", "expert") are not parsed.
        ("Explain this for a five-year-old.", {}, {"user_level": "adaptive"}),
        ("Explain this for an expert audience.", {}, {"user_level": "adaptive"}),
        ("Teach me this from first principles.", {}, {"first_principles": True}),
        # --- constraints ---------------------------------------------------------
        ("Analyze this issue without examples and do not use tables.", {},
         {"constraints": ("Do not include examples.", "Do not use a table.")}),
        ("No examples please.", {}, {"constraints": ("Do not include examples.",)}),
        # GAP: "Avoid jargon" maps to simplification intent, not a constraint.
        ("Avoid jargon.", {}, {"intents": ("simplification",)}),
        # --- include flags --------------------------------------------------------
        ("Give a balanced view with counterarguments.", {},
         {"include_counterarguments": True}),
        ("Give historical context.", {}, {"include_historical_context": True}),
        # --- follow-up / repair ---------------------------------------------------
        ("Explain the second position again.", {"history": HIST_TWO_TURNS},
         {"follow_up": True}),
        ("What about the first one?", {"history": HIST_TWO_TURNS},
         {"follow_up": True}),
        ("That's not what I meant; compare their account of responsibility.",
         {"history": HIST_TWO_TURNS}, {"repair": True, "intents": ("conversational_repair",)}),
        ("You misunderstood — try again.", {"history": HIST_TWO_TURNS},
         {"repair": True}),
        # --- ambiguity --------------------------------------------------------------
        ("What is the best framework?", {}, {"ambiguity": "high-impact"}),
        # GAP: decision-shaped questions without "best/framework" stay low.
        ("Should I do it?", {}, {"ambiguity": "low"}),
        ("What is consciousness?", {}, {"ambiguity": "low"}),
        # --- execution mode ---------------------------------------------------------
        ("Compare the trolley problem and the fat man variant in depth.", {},
         {"execution_mode": "deep"}),
        ("Hi.", {}, {"execution_mode": "fast"}),
        # --- depth preference override -----------------------------------------------
        ("Explain this.", {"depth_preference": "detailed"}, {"depth": "detailed"}),
        ("Explain this.", {"depth_preference": "brief"}, {"depth": "brief"}),
        ("Explain this.", {"depth_preference": "comprehensive"}, {"depth": "comprehensive"}),
        ("Explain this.", {"depth_preference": "auto"}, {"depth": "detailed"}),
        # --- format preference override -------------------------------------------------
        ("Explain this.", {"format_preference": "report"}, {"response_format": "report"}),
        ("Explain this.", {"format_preference": "table"}, {"response_format": "table"}),
        ("Explain this.", {"format_preference": "bullets"}, {"response_format": "bullets"}),
        ("Explain this.", {"format_preference": "auto"}, {"response_format": "prose"}),
        # --- token budget --------------------------------------------------------------
        ("Explain this.", {"max_new_tokens": 500}, {"token_budget": 500}),
        ("Explain this comprehensively.", {"max_new_tokens": 2000},
         {"token_budget": 2000}),
        # --- serializability -------------------------------------------------------------
        ("Explain this.", {}, {"serializable": True}),
    ]

    def test_golden_cases(self):
        for i, (question, kwargs, expected) in enumerate(self.CASES):
            with self.subTest(case=i, question=question):
                plan = plan_response(question, **kwargs)
                for field, want in expected.items():
                    if field == "serializable":
                        d = plan.to_dict()
                        self.assertIsInstance(d, dict)
                        self.assertNotIn("context_summary", d)
                        self.assertNotIn("clarification_hint", d)
                        continue
                    got = getattr(plan, field)
                    if field in ("intents", "operations", "constraints"):
                        self.assertTrue(all(w in got for w in want),
                                        f"{field}: missing {want} in {got}")
                    else:
                        self.assertEqual(got, want, f"{field}: {got!r} != {want!r}")

    def test_plan_is_immutable_and_json_safe(self):
        plan = plan_response("Compare X and Y critically.")
        json.dumps(plan.to_dict())  # must not raise
        with self.assertRaises(Exception):
            plan.depth = "hacked"  # frozen dataclass

    def test_word_target_validation(self):
        with self.assertRaises(ValueError):
            plan_response("hi", policy={"word_targets": {"bogus": (1, 2)}})
        with self.assertRaises(ValueError):
            plan_response("hi", policy={"word_targets": {"brief": (5, 1)}})
        with self.assertRaises(ValueError):
            plan_response("hi", policy={"word_targets": {"brief": (True, 2)}})


class EvaluateFixtures(unittest.TestCase):
    # (question, answer, expected hard_failures subset, expected revision_failures subset)
    CASES = [
        ("Explain this in no more than 100 words.",
         " ".join(f"w{i}" for i in range(101)),
         {"maximum_words"}, set()),
        ("Explain this in no more than 100 words.",
         " ".join(f"w{i}" for i in range(100)),
         set(), set()),
        ("Give me a comprehensive answer of at least 300 words.",
         "Too short.", {"minimum_words"}, set()),
        ("Give me a comprehensive answer of at least 300 words.",
         " ".join(f"word{i}" for i in range(300)) + ".",
         set(), set()),
        ("Analyze this issue without examples and do not use tables.",
         "For example, consider this case.\n| A | B |",
         {"no_examples", "no_table"}, {"no_examples", "no_table"}),
        ("Analyze this issue without examples and do not use tables.",
         "A clean analysis with no illustrations and no tabular data.",
         set(), set()),
        ("Compare X and Y in detail.",
         "X only.", set(), {"comparative_treatment"}),
        ("Compare X and Y in detail.",
         "X is one thing. Y is another, and they differ because ...",
         set(), set()),
    ]

    def test_evaluate_cases(self):
        for i, (question, answer, hard, revision) in enumerate(self.CASES):
            with self.subTest(case=i, question=question):
                plan = plan_response(question)
                result = evaluate_response(plan, answer)
                self.assertTrue(hard <= set(result["hard_failures"]),
                                f"{result['hard_failures']} missing {hard}")
                self.assertTrue(revision <= set(result.get("revision_failures", [])),
                                f"{result.get('revision_failures')} missing {revision}")
                # invariant: passed iff no hard and no revision failures
                self.assertEqual(result["passed"],
                                 not result["hard_failures"]
                                 and not result.get("revision_failures"))


if __name__ == "__main__":
    unittest.main()
