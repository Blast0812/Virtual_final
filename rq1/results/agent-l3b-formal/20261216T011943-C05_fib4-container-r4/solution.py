def fib4(n: int) -> int:
    """Return the nth Fib4 number.

    >>> fib4(5)
    4
    >>> fib4(6)
    8
    >>> fib4(7)
    14
    """
    if n < 0:
        raise ValueError("n must be nonnegative")

    initial = (0, 0, 2, 0)
    if n < len(initial):
        return initial[n]

    a, b, c, d = initial
    for _ in range(4, n + 1):
        a, b, c, d = b, c, d, a + b + c + d
    return d
