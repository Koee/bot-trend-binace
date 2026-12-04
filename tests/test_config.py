from pathlib import Path
import pytest
from trading_bot.config import load_config

BASE = Path(__file__).resolve().parents[1] / 'config/settings.toml'

def test_default():
    assert load_config(BASE)['bot']['execution_enabled'] is False

@pytest.mark.parametrize('old,new', [
    ('mode = "demo"','mode = "live"'),
    ('execution_enabled = false','execution_enabled = true'),
    ('approved = false','approved = true'),
    ('max_exposure = "80"','max_exposure = "101"'),
    ('max_dca = 5','max_dca = 6'),
    ('campaign_loss = "2"','campaign_loss = "4"'),
    ('budget = "100"','budget = "NaN"'),
    ('timeout_hours = 48','timeout_hours = 0'),
    ('"25"]','"50"]'),
])
def test_reject_invalid(tmp_path, old, new):
    p = tmp_path / 'settings.toml'
    p.write_text(BASE.read_text().replace(old,new), encoding='utf-8')
    with pytest.raises(ValueError):
        load_config(p)
