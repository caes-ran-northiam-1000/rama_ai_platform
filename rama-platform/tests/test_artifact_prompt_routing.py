from rama_server.rag.pipeline import AnswerRequest, build_messages


def user_prompt(question: str) -> str:
    return str(build_messages("system", "", [], AnswerRequest(
        question=question, ui_capabilities=[]))[-1].content)


def test_function_plot_prompt_requires_mathplot_not_plotly():
    prompt = user_prompt("Plot the quadratic y=x^2 from -2 to 2")
    assert '"type":"mathplot"' in prompt
    assert '"fn":"x^2"' in prompt
    assert "do not use Plotly" in prompt


def test_regular_chart_prompt_keeps_plotly_artifact_contract():
    prompt = user_prompt("Create a line chart of monthly sales")
    assert '"type":"plotly"' in prompt
    assert '"type":"mathplot"' not in prompt
