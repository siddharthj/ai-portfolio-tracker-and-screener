"""Guard against edits that break config/settings.yaml structure."""
import yaml

def test_sections_and_key_values():
    s = yaml.safe_load(open("config/settings.yaml"))
    for k in ("report", "universe", "momentum", "allocation", "classification", "positions"):
        assert isinstance(s.get(k), dict), f"missing section: {k}"
    assert s["classification"]["blue_chip"]["max_pe"] == 50
    assert s["positions"]["speculative"]["trailing_stop_pct"] == 5
    assert "blue_chip" not in s["allocation"] and "sector_buckets" not in s["classification"]
    assert s["momentum"]["streak_days"] == 7 and s["momentum"]["strong_score"] == 3

if __name__ == "__main__":
    test_sections_and_key_values(); print("settings test passed")
