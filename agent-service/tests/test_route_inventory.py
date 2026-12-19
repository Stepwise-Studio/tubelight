from scripts.route_inventory import TARGET, inventory


def test_route_inventory_matches_service():
    assert TARGET.read_text(encoding="utf-8") == inventory(), "Run python -m scripts.route_inventory"
