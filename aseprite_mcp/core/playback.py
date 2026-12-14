"""Resolve animation tag directions into playback frame indexes."""


def playback_indices(count: int, direction: str) -> list[int]:
    order = list(range(count))
    if direction in ("reverse", "pingpong_reverse"):
        order.reverse()
    if direction in ("pingpong", "pingpong_reverse"):
        order += order[-2:0:-1]
    return order
