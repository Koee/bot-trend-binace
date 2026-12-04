from decimal import Decimal, InvalidOperation
from pathlib import Path
import tomllib


def load_config(path: Path) -> dict:
    with path.open('rb') as stream:
        cfg = tomllib.load(stream)
    b, r = cfg['bot'], cfg['risk']
    if b['mode'] != 'demo' or b['symbol'] != 'BTCUSDT' or b['execution_enabled'] is not False:
        raise ValueError('Foundation permits BTCUSDT demo configuration only; execution locked')
    if b['capital_policy'] != 'conservative' or b['max_dca'] != 5 or (b['min_tp'], b['max_tp']) != (2, 5):
        raise ValueError('Unsupported MVP policy')
    if r['approved'] is not False:
        raise ValueError('Risk approval is not supported by foundation')
    try:
        budget, exposure, campaign, daily, weekly = map(Decimal, [b['budget'], r['max_exposure'], r['campaign_loss'], r['daily_loss'], r['weekly_loss']])
        allocations = list(map(Decimal, r['allocation']))
        if not all(x.is_finite() and x > 0 for x in [budget, exposure, campaign, daily, weekly, *allocations]):
            raise ValueError('Amounts must be finite and positive')
        if budget != 100 or exposure >= budget or sum(allocations) > exposure or not 1 <= len(allocations) <= b['max_dca']:
            raise ValueError('Invalid budget or allocation')
        if not campaign <= daily <= weekly <= budget or type(r['timeout_hours']) is not int or r['timeout_hours'] <= 0:
            raise ValueError('Invalid risk limits')
    except InvalidOperation as exc:
        raise ValueError('Invalid decimal') from exc
    return cfg
