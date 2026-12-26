import logging
import sys


def setup_logging(level: int = logging.INFO):
    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(level)
    if not root.handlers:
        root.addHandler(handler)

    # Specific loggers
    logging.getLogger("homematch").setLevel(level)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


log = logging.getLogger("homematch")
