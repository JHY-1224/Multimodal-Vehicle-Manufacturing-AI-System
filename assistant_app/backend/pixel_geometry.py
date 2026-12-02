"""Integer pixel reflection in an explicitly declared coordinate system."""


def reflect_pixel(size, origin, coordinate):
    if any(type(value) is not int for value in (size, origin, coordinate)):
        raise ValueError('Pixel geometry requires integers')
    if origin not in (0, 1) or not origin <= coordinate < origin + size:
        raise ValueError('Coordinate outside the declared image')
    return 2 * origin + size - 1 - coordinate
