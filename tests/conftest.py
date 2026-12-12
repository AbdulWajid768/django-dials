import pytest


@pytest.fixture(autouse=True)
def fresh_store(request):
    from django.core.cache import cache

    from django_dials.store import store

    if request.node.get_closest_marker('keep_dials_state'):
        yield
        return
    cache.clear()
    store.clear_local()
    yield
    store.clear_local()
