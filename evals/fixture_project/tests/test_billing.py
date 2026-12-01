from app.billing import compute_tax


def test_tax():
    assert compute_tax(100) == 20.0
