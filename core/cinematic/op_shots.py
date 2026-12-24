"""Camera keyframes on a 480×270 design grid. The final handoff is at 27.14s.

The positions below suit one set of stills. `aimed` moves them to the subject of the picture in use.
"""

from typing import NamedTuple


class Shot(NamedTuple):
    start: float
    slot: int
    initial: tuple  # focus x, y, visible fraction, roll in radians
    final: tuple
    mode: int = 0
    parallax: float = 0
    particles: float = 0.1
    cool: float = 0.36
    accelerate: int = 0


OP1 = (
    Shot(0, 23, (317, 96, 0.076, 0.11), (315, 96, 0.143, 0.02), 0, 0, 0, 0.72),
    Shot(1.24, 23, (307, 99, 0.226, 0.015), (293, 101, 0.35, -0.02), 0, 0, 0.28, 0.67),
    Shot(2.085, 17, (183, 104, 0.32, -0.05), (205, 116, 0.54, 0), 0, 0, 0.25, 0.31),
    Shot(2.925, 2, (199, 116, 0.55, 0), (173, 99, 0.19, 0.095), 0, 0.012, 0.34, 0.84, 1),
    Shot(3.56, 2, (172, 99, 0.18, 0.095), (173, 98, 0.153, 0.09), 1),
    Shot(3.77, 16, (155, 172, 0.36, -0.12), (171, 168, 0.4, -0.07), 0, 0, 0.42, 0.91),
    Shot(3.98, 16, (203, 191, 0.219, 0.08), (232, 128, 0.753, -0.01), 0, 0.015, 0.58, 0.66),
    Shot(4.825, 23, (249, 176, 0.31, -0.04), (216, 163, 0.388, 0.03), 0, 0, 0.37, 0.7),
    Shot(5.665, 10, (160, 145, 0.32, 0.18), (282, 159, 0.58, 0.08), 0, 0.011, 0.58, 0.81),
    Shot(6.515, 10, (279, 70, 0.324, -0.12), (310, 68, 0.15, -0.025), 0, 0, 0.35, 0.35, 1),
    Shot(6.93, 4, (250, 58, 0.28, -0.02), (241, 126, 0.955, 0), 0, 0.014, 0.62, 0.87),
    Shot(8.605, 11, (254, 112, 0.84, -0.022), (240, 128, 0.983, 0), 0, -0.019, 0.58, 0.29),
    Shot(10.49, 12, (265, 126, 0.86, 0), (269, 94, 0.55, -0.022), 0, 0.013, 1.2, 0.9),
    Shot(11.115, 6, (307, 75, 0.192, 0.11), (278, 106, 0.604, -0.07), 0, 0.01, 0.54, 0.69),
    Shot(11.95, 5, (96, 66, 0.38, -0.07), (289, 92, 0.59, 0.05), 0, 0.012, 0.87, 0.69),
    Shot(12.795, 8, (237, 80, 0.36, -0.12), (321, 61, 0.34, 0), 0, 0, 0.41, 0.5),
    Shot(13., 8, (319, 58, 0.31, 0), (322, 55, 0.21, 0.04), 1),
    Shot(13.21, 8, (318, 55, 0.225, 0.04), (322, 55, 0.16, 0.09), 2),
    Shot(13.425, 8, (315, 56, 0.24, 0.11), (251, 117, 0.73, 0), 0, 0.009, 1.26, 0.62),
    Shot(14.25, 7, (297, 129, 0.586, 0.061), (241, 134, 0.956, -0.02), 0, -0.018, 1.2, 0.33),
    Shot(15.085, 20, (127, 78, 0.39, 0.09), (133, 103, 0.53, 0), 0, 0, 1, 0.66),
    Shot(15.925, 20, (342, 103, 0.53, 0), (345, 79, 0.37, -0.06), 0, 0, 0.26, 0.12),
    Shot(16.765, 20, (241, 109, 0.73, 0), (240, 135, 1., 0), 0, 0, 0.66, 0.42),
    Shot(17.605, 6, (300, 101, 0.49, 0.031), (284, 109, 0.58, -0.015), 1),
    Shot(18.03, 5, (252, 115, 0.77, -0.08), (271, 105, 0.573, 0), 2),
    Shot(18.45, 4, (256, 74, 0.386, 0.055), (242, 132, 0.968, 0), 3, 0.014, 0.4, 0.7),
    Shot(18.865, 7, (224, 128, 0.74, 0.14), (240, 135, 0.96, 0), 4, 0, 0.67),
    Shot(20.125, 8, (230, 89, 0.57, 0.06), (240, 120, 0.89, 0), 4, 0, 0.94),
    Shot(21.8, 4, (245, 127, 0.904, 0.03), (240, 135, 0.985, 0), 5, 0.013, 0.52, 0.86),
    Shot(24.6, 4, (240, 135, 0.985, 0), (240, 135, 1, 0), 5, 0, 0.22, 0.94),
)

OP2 = (
    Shot(0, 7, (282, 61, 0.26, -0.18), (254, 101, 0.59, -0.105), 5),
    Shot(0.39, 7, (251, 99, 0.63, -0.085), (240, 135, 0.99, 0), 1, -0.009),
    Shot(1.24, 5, (298, 65, 0.369, 0.03), (265, 115, 0.69, 0.02), 0, 0.018),
    Shot(2.085, 8, (223, 79, 0.35, 0.11), (247, 127, 0.808, 0.01), 6),
    Shot(2.925, 8, (275, 97, 0.69, 0.015), (320, 54, 0.18, 0), 0, 0, 0, 0, 1),
    Shot(3.56, 10, (310, 70, 0.16, -0.07), (310, 70, 0.26, 0), 2),
    Shot(3.77, 10, (310, 70, 0.26, 0), (310, 70, 0.31, 0.06), 6),
    Shot(3.98, 23, (313, 99, 0.28, 0), (290, 127, 0.58, -0.06), 3),
    Shot(5.665, 2, (172, 95, 0.26, -0.05), (231, 133, 0.92, 0), 5, 0.011),
    Shot(6.93, 4, (232, 77, 0.42, 0.14), (240, 135, 0.97, 0), 0, 0.012),
    Shot(8.605, 11, (277, 122, 0.778, -0.046), (240, 134, 0.95, 0), 1, -0.009),
    Shot(9.445, 12, (250, 122, 0.9, 0), (267, 73, 0.35, 0.06), 6, 0.014),
    Shot(10.49, 10, (246, 126, 0.916, 0), (257, 87, 0.553, 0.09), 2),
    Shot(11.115, 17, (222, 127, 0.87, 0), (182, 107, 0.397, 0), 2),
    Shot(11.95, 6, (277, 117, 0.74, -0.15), (326, 80, 0.288, 0), 2),
    Shot(12.795, 6, (311, 81, 0.223, 0), (308, 76, 0.132, -0.05), 5),
    Shot(13.425, 6, (251, 120, 0.816, -0.06), (241, 131, 0.97, 0), 0, 0.015),
    Shot(14.25, 7, (255, 119, 0.62, 0.06), (238, 135, 0.972, 0), 1, 0.015),
    Shot(15.085, 10, (242, 136, 0.97, 0), (308, 79, 0.41, 0.1), 4, 0.01),
    Shot(16.765, 20, (232, 127, 0.922, 0), (241, 135, 0.992, 0), 0),
    Shot(17.605, 8, (234, 122, 0.872, 0.08), (250, 102, 0.6, -0.09), 6),
    Shot(18.45, 8, (247, 120, 0.82, -0.065), (240, 135, 0.994, 0), 0),
    Shot(20.125, 5, (259, 121, 0.836, 0), (243, 135, 0.948, 0)),
    Shot(21.8, 6, (270, 109, 0.664, 0), (240, 135, 0.985, 0)),
    Shot(24.25, 6, (240, 135, 0.985, 0), (240, 135, 1, 0)),
)

TITLE = 18.45  # From here on the song's name is on screen.
ASIDE = 0.19  # How far the name and the subject each move away from the middle, in screen heights.


def title_side(subject):
    """1 puts the name below the subject, -1 above it, 0 in the middle of a picture without one."""
    if not subject.trust:
        return 0
    return -1 if subject.y > 0.62 else 1


def _beside(subject, side):
    """The view that keeps most of the subject clear of the name without cutting off its far edge."""
    best, reach = 0.8, 9
    for step in range(13):
        zoom = 0.8 - 0.025 * step
        middle = min(1 - zoom / 2, max(zoom / 2, subject.y + ASIDE * side * zoom))
        at, half = side * (subject.y - middle) / zoom, 0.6 * subject.size / zoom
        if half - at <= 0.45 and at + half < reach - 0.005:
            best, reach = zoom, at + half
    return best


def aimed(shot, subject, side=0):
    """The same move, ending or starting on the subject and never leaving the picture."""
    titled = shot.start >= TITLE
    # An uncertain guess gets a wider view, so a near miss still shows the subject.
    widest = 0.55 * subject.size if subject.trust >= 0.75 else 0.3 if subject.trust else 0.5
    ratio = min(2.2, max(0.6, subject.size / 0.25))
    tight = min(shot.initial, shot.final, key=lambda pose: pose[2])

    def pose(x, y, zoom, roll):
        zoom = min(1, zoom * ratio ** (1 - zoom))
        zoom = widest + (1 - widest) * zoom
        dx = dy = 0
        if titled and side:
            zoom = _beside(subject, side) * (0.92 + 0.08 * zoom)
            dy = ASIDE * side * zoom
        elif not titled:
            split = shot.mode in (3, 4)
            if split:  # Panels cover both sides, so the subject has to stay in the middle.
                zoom = min(zoom, max(0.3, 1.5 * subject.size, 2 * min(subject.x, 1 - subject.x)))
            dx = 0 if split else min(0.24, max(-0.24, (x - tight[0]) / 480 / zoom)) * zoom
            dy = min(0.2, max(-0.2, (y - tight[1]) / 270 / zoom)) * zoom
        half = zoom / 2
        return (480 * min(1 - half, max(half, subject.x + dx)),
                270 * min(1 - half, max(half, subject.y + dy)), zoom, roll)

    return shot._replace(initial=pose(*shot.initial), final=pose(*shot.final))
