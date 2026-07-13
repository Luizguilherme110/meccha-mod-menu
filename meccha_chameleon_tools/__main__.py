import os
import logging
import traceback
from logging.handlers import RotatingFileHandler

from meccha_chameleon_tools import main

# Crash log: qualquer erro fatal vai para %LOCALAPPDATA%\MecchaCamouflage\esp.log
_LOG_PATH = os.path.join(os.environ.get("LOCALAPPDATA", "."), "MecchaCamouflage", "esp.log")


def _crash_logger():
    lg = logging.getLogger("meccha")
    if lg.handlers:
        return lg
    lg.setLevel(logging.INFO)
    try:
        os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
        fh = RotatingFileHandler(_LOG_PATH, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        lg.addHandler(fh)
    except Exception:
        lg.addHandler(logging.StreamHandler())
    lg.propagate = False
    return lg


if __name__ == "__main__":
    log = _crash_logger()
    log.info("Meccha Chameleon Tools iniciando")
    try:
        main()
    except Exception:
        log.error("Erro fatal:\n%s", traceback.format_exc())
        raise
