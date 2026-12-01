"""Settings for the shop app."""

DEBUG = True
PORT = 8731


def load_settings(path="config/app.json"):
    # TODO: move to env
    import json

    with open(path, encoding="utf-8") as handle:
        return json.load(handle)
