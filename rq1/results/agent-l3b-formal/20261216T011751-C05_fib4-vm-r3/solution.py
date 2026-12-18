def fib4(n: int):
    """Return the nth Fib4 number for a nonnegative index.

    >>> fib4(5)
    4
    >>> fib4(6)
    8
    >>> fib4(7)
    14
    """
    if n < 0:
        raise ValueError("n must be nonnegative")

    a, b, c, d = 0, 0, 2, 0
    if n < 4:
        return (a, b, c, d)[n]

    for _ in range(3, n):
        a, b, c, d = b, c, d, a + b + c + d
    return d
