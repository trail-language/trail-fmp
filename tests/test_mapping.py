from trail_fmp import mapping
from trail_fmp.schema_fields import SCHEMA_FIELDS


def test_provided_fields_span_core_and_plugin():
    assert "income.revenue" in mapping.PROVIDED_FIELDS
    assert "price.adj_close" in mapping.PROVIDED_FIELDS
    assert "meta.country" in mapping.PROVIDED_FIELDS
    assert "fmp.roe" in mapping.PROVIDED_FIELDS


def test_statements_needed_only_pulls_required():
    assert mapping.statements_needed({"income.revenue"}) == {"income"}
    assert mapping.statements_needed({"balance.total_assets", "cash.cfo"}) == {"balance", "cash"}
    assert mapping.statements_needed({"meta.sector"}) == set()


def test_ratio_endpoints_needed():
    assert mapping.ratio_endpoints_needed({"fmp.gross_margin"}) == {"ratios"}
    assert mapping.ratio_endpoints_needed({"fmp.roic"}) == {"metrics"}
    assert mapping.ratio_endpoints_needed({"fmp.piotroski"}) == {"scores"}


def test_plugin_schema_registers_fmp_namespace():
    assert SCHEMA_FIELDS["fmp.roe"] == "ratio"
    assert SCHEMA_FIELDS["fmp.piotroski"] == "level"
    assert all(k.startswith("fmp.") for k in SCHEMA_FIELDS)


def test_unavailable_fields_declared():
    # every core field is either provided or explicitly declared unavailable (edgar's pattern)
    assert "price.dividends" in mapping.UNAVAILABLE_FIELDS
    assert not (mapping.UNAVAILABLE_FIELDS & mapping.PROVIDED_FIELDS)
