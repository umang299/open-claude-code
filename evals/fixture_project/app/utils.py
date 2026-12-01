"""Small helpers."""


def slugify(text):
    return "-".join(text.lower().split())


def cached_lookup(key, cache):
    # TODO: add caching
    return cache.get(key)
