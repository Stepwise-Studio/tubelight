from scripts.client_contract import artifacts, contract


def test_generated_client_matches_v1_service():
    for path, expected in artifacts().items():
        assert path.read_text(encoding="utf-8") == expected, "Run python -m scripts.client_contract"
    paths = contract()["paths"]
    assert "/v1/workspace" in paths
    assert all(path.startswith("/v1/") for path in paths)
