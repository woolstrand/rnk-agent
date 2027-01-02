"""Hunt decision rules: lunge planning and tagging."""

from rnk_agent.hunt.controller import HuntConfig, is_tag, plan


def test_lunges_reach_past_the_feet():
    cfg = HuntConfig()
    assert plan(0, 100, cfg) == (0, 110)
    # close feet: still at least the minimum lunge, which now goes past them
    assert plan(0, 19, cfg) == (0, 29)
    assert plan(0, 5, cfg) == (0, 20)
    assert plan(0, 500, cfg) == (0, 120)


def test_turn_and_lunge_or_turn_only():
    cfg = HuntConfig()
    turn, lunge = plan(30, 50, cfg)
    assert turn == 30 and lunge > 50
    assert plan(80, 50, cfg) == (80, None)


def test_tag_needs_close_feet_roughly_ahead():
    cfg = HuntConfig()
    assert is_tag(20, 10, cfg)
    assert not is_tag(30, 0, cfg)   # got away
    assert not is_tag(20, 40, cfg)  # off to the side
    assert not is_tag(None, 0, cfg)
