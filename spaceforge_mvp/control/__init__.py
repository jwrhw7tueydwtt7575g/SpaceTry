"""Guidance laws for the SpaceForge MVP.

Two deterministic controllers:

- ``glideslope_action``  : velocity tracking toward the target on an exponential
                          glideslope, with the natural CW drift cancelled in
                          feed-forward. Also the v2 filter's backup controller.
- ``hot_approach_action``: the "direct" law, full thrust at the target with no
                          braking. The worst case for testing the safety filters.

Both are pure functions of the state, so they can be replayed frame by frame for
visualisation without any training.
"""

from spaceforge_mvp.control.glideslope import (
    glideslope_action,
    glideslope_controller,
    hot_approach_action,
)

__all__ = ["glideslope_action", "glideslope_controller", "hot_approach_action"]
