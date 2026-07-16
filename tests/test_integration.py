"""End-to-end: frequency-qualified fields flow through the Trail engine with the FMP source."""

from trail import ast
from trail.compiler import compile_model
from trail.deps import extract
from trail.pipeline import prepare
from trail.sources import load_panel_for


def test_frequency_qualified_model_runs(fmp_config):
    prog = prepare(
        "model m at quarterly {\n"
        "  export q_rev = quarterly.income.revenue\n"
        "  export a_rev = annual.income.revenue\n"
        "  export roe = fmp.roe\n"
        "}"
    )
    model = next(d for d in prog.decls if isinstance(d, ast.ModelDecl))
    panel = load_panel_for(fmp_config, set(extract(prog).fields), target_freq="quarterly")
    result = compile_model(model, {}).run(panel).sort("time")

    assert {"q_rev", "a_rev", "roe"} <= set(result.columns)
    # quarterly grid (2023 Q2, Q3): native quarterly revenue present
    assert 260.0 in result["q_rev"].to_list()
    # annual revenue as-of onto the quarterly grid: FY2023 is not knowable until its year-end
    # (after both quarters), so the value in effect is FY2022 = 900 - PIT-safe by construction.
    assert set(result["a_rev"].to_list()) == {900.0}
