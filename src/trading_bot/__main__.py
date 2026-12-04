import argparse
import logging
from pathlib import Path
from .config import load_config


def main() -> int:
    parser = argparse.ArgumentParser(description='Offline foundation only')
    parser.add_argument('command', choices=['check-config'])
    parser.add_argument('--config', type=Path, default=Path('config/settings.toml'))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    try:
        cfg = load_config(args.config)
    except (OSError, ValueError, KeyError, TypeError):
        logging.error('CONFIG_INVALID: inspect settings schema locally')
        return 1
    logging.info('OFFLINE_CONFIG_PASS: %s %s; execution LOCKED; risk approval PENDING; no API calls', cfg['bot']['mode'], cfg['bot']['symbol'])
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
