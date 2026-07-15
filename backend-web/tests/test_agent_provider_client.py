from common.services.agent_provider_client import classify_provider_error, normalize_provider_message


def test_provider_error_mapping_is_specific_and_does_not_expose_body():
    assert classify_provider_error(401, {"error": {"message": "secret"}}) == "provider_auth_failed"
    assert classify_provider_error(404, {"error": {"message": "model not found"}}) == "provider_model_not_found"
    assert classify_provider_error(400, {"error": {"message": "invalid tools schema"}}) == "provider_schema_incompatible"
    assert classify_provider_error(400, {"error": {"message": "bad model"}}) == "provider_model_not_found"
    assert classify_provider_error(429, {}) == "provider_rate_limited"
    assert classify_provider_error(503, {}) == "provider_upstream_5xx"


def test_textual_dsml_tool_envelope_becomes_protocol_calls() -> None:
    message = normalize_provider_message({
        "role": "assistant",
        "content": '<｜｜DSML｜｜tool_calls><｜｜DSML｜｜invoke name="pricing_propose_quote"><｜｜DSML｜｜parameter name="product_id" string="true">P1</｜｜DSML｜｜parameter></｜｜DSML｜｜invoke></｜｜DSML｜｜tool_calls>',
    })
    assert message["content"] == ""
    assert message["tool_calls"][0]["function"]["name"] == "pricing_propose_quote"
    assert message["tool_calls"][0]["function"]["arguments"] == '{"product_id": "P1"}'


def test_malformed_dsml_remains_content_for_fail_closed_validation() -> None:
    message = {"role": "assistant", "content": '<｜｜DSML｜｜tool_calls>broken</｜｜DSML｜｜tool_calls>'}
    assert normalize_provider_message(message) == message
