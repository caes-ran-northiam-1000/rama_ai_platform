import unittest

from webapp.communication import (
    build_revision_instruction,
    derive_answer_tags,
    evaluate_response,
    plan_response,
)


class CommunicationPlanningTests(unittest.TestCase):
    def test_answer_labels_follow_content_and_response_settings(self):
        question = "What did Aristotle say about virtue?"
        plan = plan_response(question, format_preference="report")
        tags = derive_answer_tags(
            question,
            "Aristotle's account is distinct from Hinduism, Buddhism, and Christianity.",
            plan,
        )
        labels = {item["label"] for item in tags}
        self.assertIn("Ethics", labels)
        self.assertIn("Open question", labels)
        self.assertIn("Aristotle", labels)
        self.assertIn("Hinduism", labels)
        self.assertIn("Buddhism", labels)
        self.assertIn("Christianity", labels)
        self.assertIn("Standard", labels)
        self.assertIn("Report", labels)

    def test_combines_explanation_comparison_critical_and_history_intents(self):
        plan = plan_response(
            "Elucidate Buddhism's view of emptiness, compare it with Advaita, and critically examine their differences."
        )
        self.assertIn("explanation", plan.intents)
        self.assertIn("comparison", plan.intents)
        self.assertIn("critical_evaluation", plan.intents)
        self.assertEqual(plan.depth, "advanced")
        self.assertEqual(plan.response_format, "comparative")
        self.assertTrue(plan.include_counterarguments)

    def test_explicit_word_count_overrides_inferred_depth(self):
        plan = plan_response("Explain this comprehensively in 100 words.")
        self.assertEqual(plan.minimum_words, 100)
        self.assertEqual(plan.maximum_words, 100)
        self.assertTrue(plan.hard_minimum_words)
        self.assertTrue(plan.hard_maximum_words)
        self.assertEqual(plan.depth, "comprehensive")

    def test_minimum_word_contract_and_quality_validation(self):
        plan = plan_response("Give me a comprehensive answer of at least 300 words.")
        short = evaluate_response(plan, "Too short.")
        enough = evaluate_response(plan, " ".join(f"word{index}" for index in range(300)) + ".")
        self.assertFalse(short["passed"])
        self.assertEqual(short["hard_failures"], ["minimum_words"])
        self.assertTrue(enough["passed"])

    def test_explicit_maximum_word_limit_is_enforced(self):
        from webapp.communication import format_response_contract

        plan = plan_response("Explain this in no more than 100 words.")
        prompt = format_response_contract(plan)
        self.assertTrue(plan.hard_maximum_words)
        self.assertIn("Write no more than 100 words", prompt)
        too_long = evaluate_response(plan, " ".join(f"word{index}" for index in range(101)))
        self.assertIn("maximum_words", too_long["hard_failures"])

    def test_negated_and_quoted_intents_do_not_activate(self):
        plan = plan_response('Do not analyze this; just define the word "elaborate".')
        self.assertNotIn("analysis", plan.intents)
        self.assertIn("explanation", plan.intents)
        self.assertEqual(plan.depth, "standard")

    def test_brief_instruction_and_explicit_length_conflict_resolve_to_word_count(self):
        plan = plan_response("Briefly explain this in 1,000 words.")
        self.assertEqual(plan.depth, "brief")
        self.assertEqual(plan.minimum_words, 1000)
        self.assertEqual(plan.maximum_words, 1000)

    def test_simple_language_sets_a_beginner_level_without_reducing_depth(self):
        plan = plan_response("Explain this in detail using simple language.")
        self.assertEqual(plan.depth, "detailed")
        self.assertEqual(plan.user_level, "beginner")

    def test_no_examples_and_no_tables_are_hard_constraints(self):
        plan = plan_response("Analyze the issue without examples and do not use tables.")
        self.assertFalse(plan.include_examples)
        self.assertIn("Do not include examples.", plan.constraints)
        self.assertIn("Do not use a table.", plan.constraints)
        invalid = evaluate_response(plan, "For example, consider this case.\n| A | B |")
        self.assertIn("no_examples", invalid["hard_failures"])
        self.assertIn("no_table", invalid["hard_failures"])

    def test_repair_and_follow_up_resolve_from_recent_context(self):
        history = [
            {"role": "user", "content": "Compare compatibilism and libertarian free will."},
            {"role": "assistant", "content": "Compatibilism reconciles freedom with determinism. Libertarian views reject that compatibility."},
        ]
        follow_up = plan_response("Explain the second position again.", history)
        self.assertTrue(follow_up.follow_up)
        self.assertIn("Earlier question:", follow_up.context_summary)
        self.assertIn("libertarian", follow_up.context_summary)

        repair = plan_response("That's not what I meant; compare their account of responsibility.", history)
        self.assertTrue(repair.repair)
        self.assertIn("conversational_repair", repair.intents)

    def test_context_selector_prefers_matching_older_topic_over_recent_unrelated_turns(self):
        history = [
            {"role": "user", "content": "Explain wu wei in Daoism."},
            {"role": "assistant", "content": "Wu wei is responsive, non-forcing action."},
            {"role": "user", "content": "What is the capital of Japan?"},
            {"role": "assistant", "content": "Tokyo is the capital of Japan."},
        ]

        plan = plan_response("How does wu wei shape leadership?", history)

        self.assertIn("wu wei", plan.context_summary.casefold())
        self.assertNotIn("Tokyo", plan.context_summary)

    def test_ambiguous_recommendation_is_flagged_for_one_clarification(self):
        plan = plan_response("What is the best framework?")
        self.assertEqual(plan.ambiguity, "high-impact")
        self.assertIn("Ask one concise question", plan.clarification_hint)

    def test_default_questions_remain_standard_and_token_budget_is_bounded(self):
        ordinary = plan_response("What is consciousness?")
        self.assertEqual(ordinary.depth, "standard")
        self.assertEqual(ordinary.execution_mode, "fast")
        self.assertEqual(ordinary.sophistication, "intermediate")
        self.assertEqual(ordinary.token_budget, 1000)

        detailed = plan_response(
            "Give me a comprehensive explanation.",
            max_new_tokens=1000,
            max_tokens_is_default=True,
        )
        self.assertGreater(detailed.token_budget, 1000)
        self.assertLessEqual(detailed.token_budget, 7000)

        explicit_cap = plan_response(
            "Give me a comprehensive explanation.",
            max_new_tokens=1000,
            max_tokens_is_default=False,
        )
        self.assertEqual(explicit_cap.token_budget, 1000)

    def test_execution_mode_tracks_question_complexity_not_only_depth(self):
        comparison = plan_response(
            "Compare Buddhist emptiness with Advaita and critically evaluate their differences."
        )
        simple_detailed = plan_response("Explain consciousness in detail.")
        beginner = plan_response("Explain consciousness in detail for beginners.")

        self.assertEqual(comparison.execution_mode, "deep")
        self.assertIn("compare", comparison.operations)
        self.assertIn("evaluate", comparison.operations)
        self.assertEqual(simple_detailed.execution_mode, "standard")
        self.assertEqual(beginner.sophistication, "introductory")

    def test_user_selected_format_is_respected_when_request_has_no_format(self):
        plan = plan_response("Explain the idea.", format_preference="bullets")
        self.assertEqual(plan.response_format, "bullets")

    def test_non_instruction_use_of_elaborate_does_not_raise_depth(self):
        plan = plan_response('Explain the word "elaborate" in grammar.')
        self.assertEqual(plan.depth, "standard")

    def test_instruction_vocabulary_maps_to_progressive_depths(self):
        examples = {
            "Explain consciousness.": "detailed",
            "Describe consciousness.": "detailed",
            "Elaborate on consciousness.": "expanded",
            "Illustrate consciousness.": "expanded",
            "Elucidate consciousness.": "expanded",
            "Investigate consciousness.": "comprehensive",
            "Give me a full report on consciousness.": "comprehensive",
            "What is consciousness?": "standard",
        }
        for request, expected_depth in examples.items():
            with self.subTest(request=request):
                self.assertEqual(plan_response(request).depth, expected_depth)

    def test_instruction_synonyms_reconstruct_combined_intents(self):
        plan = plan_response(
            "Articulate the origins of the idea, assess its implications, "
            "and identify similarities with the rival view."
        )
        self.assertIn("explanation", plan.intents)
        self.assertIn("historical_context", plan.intents)
        self.assertIn("analysis", plan.intents)
        self.assertIn("synthesis", plan.intents)
        self.assertIn("comparison", plan.intents)
        self.assertEqual(plan.depth, "expanded")

    def test_explicit_constraints_are_not_confused_with_negated_requests(self):
        negated = plan_response("I don't want a detailed explanation.")
        self.assertEqual(negated.depth, "standard")
        no_examples = plan_response("Elaborate without examples.")
        self.assertEqual(no_examples.depth, "expanded")
        self.assertIn("Do not include examples.", no_examples.constraints)
        contrast = plan_response("Not brief, but detailed analysis.")
        self.assertEqual(contrast.depth, "detailed")

    def test_configured_word_targets_are_validated(self):
        with self.assertRaisesRegex(ValueError, "word target"):
            plan_response("Explain this.", policy={"word_targets": {"brief": [10, 5]}})

    def test_revision_instruction_includes_the_actual_draft(self):
        plan = plan_response("Explain this in exactly 100 words.")
        prompt = build_revision_instruction(plan, "This is the actual draft.", ["minimum_words"])
        self.assertIn("This is the actual draft.", prompt)
        self.assertNotIn("{draft}", prompt)

    def test_output_integrity_is_a_hard_failure(self):
        plan = plan_response("Answer directly.")
        result = evaluate_response(plan, "[RAMA_DATA_NOT_FOUND]")

        self.assertIn("output_integrity", result["hard_failures"])
        self.assertFalse(result["checks"]["clean_output"])

    def test_compound_evidence_dimensions_are_reported_separately(self):
        plan = plan_response("Explain emptiness and its implications for personal identity.")
        result = evaluate_response(
            plan,
            "Buddhist emptiness describes the lack of independent existence.",
            {"emptiness": True, "personal identity": False},
        )

        self.assertTrue(result["checks"]["coverage:emptiness"])
        self.assertFalse(result["checks"]["coverage:personal identity"])
        self.assertIn("personal identity", result["coverage_failures"])

    def test_citation_ids_are_checked_against_supplied_sources(self):
        plan = plan_response("What is justice?")
        invalid = evaluate_response(
            plan,
            "Justice concerns fair treatment. [MADE_UP]",
            allowed_source_ids={"RAMA_01"},
            source_texts={"RAMA_01": "Justice concerns fair treatment."},
        )
        valid = evaluate_response(
            plan,
            "Justice concerns fair treatment. [RAMA_01]",
            allowed_source_ids={"RAMA_01"},
            source_texts={"RAMA_01": "Justice concerns fair treatment."},
        )

        self.assertFalse(invalid["checks"]["citation_ids_valid"])
        self.assertIn("citation_ids_valid", invalid["revision_failures"])
        self.assertTrue(valid["checks"]["citation_ids_valid"])

    def test_long_answer_without_sentence_ending_is_flagged_for_repair(self):
        plan = plan_response("Explain the meaning of life.")
        answer = " ".join(f"concept{index}" for index in range(60)) + " because"

        result = evaluate_response(plan, answer)

        self.assertFalse(result["checks"]["complete_ending"])
        self.assertIn("complete_ending", result["revision_failures"])

    def test_trailing_valid_citation_does_not_look_like_truncation(self):
        plan = plan_response("Explain a philosophical idea.")
        answer = " ".join(f"concept{index}" for index in range(60)) + ". [RAMA_01]"

        result = evaluate_response(plan, answer)

        self.assertTrue(result["checks"]["complete_ending"])


if __name__ == "__main__":
    unittest.main()
