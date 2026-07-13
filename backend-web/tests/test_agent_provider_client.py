from common.services.agent_provider_client import classify_provider_error


def test_provider_error_mapping_is_specific_and_does_not_expose_body():
    assert classify_provider_error(401, {"error": {"message": "secret"}}) == "provider_auth_failed"
    assert classify_provider_error(404, {"error": {"message": "model not found"}}) == "provider_model_not_supported"
    assert classify_provider_error(400, {"error": {"message": "invalid tools schema"}}) == "provider_schema_invalid"
    assert classify_provider_error(400, {"error": {"message": "bad model"}}) == "provider_model_not_supported"
    assert classify_provider_error(429, {}) == "provider_rate_limited"
    assert classify_provider_error(503, {}) == "provider_unavailable"
