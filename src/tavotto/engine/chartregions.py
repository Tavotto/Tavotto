"""Data-space regions and prediction ellipses derived from worksheet observations."""


def shared_x_edits(groups, edits):
    """Replay the last horizontal scale edit on every panel sharing that range."""
    updates = []
    for group in groups:
        gids = [axis.get_gid() for axis in group]
        latest = {}
        for edit in edits:
            if edit["gid"] in gids and edit["prop"] in ("xlim", "invert_x", "xscale"):
                latest[edit["prop"]] = edit
        for edit in latest.values():
            updates.extend({**edit, "gid": gid} for gid in gids if gid != edit["gid"])
    return updates
