from __future__ import annotations

from stockticker.settings import PriceLimit
from stockticker.tools.price_limit import check_limit


def L(**k) -> PriceLimit:
    return PriceLimit(id="x", direction=k.get("d", "above"), level=140.0, repeat=k.get("r", False))


def test_above_fires_and_disarms():
    fired, lim = check_limit(L(), 140.0)
    assert fired and not lim.armed


def test_below():
    assert check_limit(L(d="below"), 139.9)[0]


def test_not_fired_inside():
    assert not check_limit(L(), 139.99)[0]


def test_repeat_rearms_only_past_margin():
    _, lim = check_limit(L(r=True), 141.0)
    assert check_limit(lim, 139.5)[1].armed is False  # 139.5 > 140*0.995 = 139.3
    assert check_limit(lim, 139.2)[1].armed is True


def test_repeat_rearms_below_direction():
    _, lim = check_limit(L(d="below", r=True), 139.0)
    assert not lim.armed
    assert check_limit(lim, 140.5)[1].armed is False  # needs > 140*1.005 = 140.7
    assert check_limit(lim, 140.8)[1].armed is True


def test_one_shot_never_rearms():
    _, lim = check_limit(L(), 141.0)
    assert check_limit(lim, 100.0)[1].armed is False


def test_disarmed_does_not_fire_again_while_beyond_level():
    _, lim = check_limit(L(r=True), 141.0)
    fired, lim2 = check_limit(lim, 142.0)
    assert not fired and not lim2.armed
