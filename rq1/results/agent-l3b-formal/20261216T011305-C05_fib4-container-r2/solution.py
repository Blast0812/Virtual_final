def fib4(n: int) -> int:
    """Return the nth term of the Fib4 sequence.

    >>> fib4(5)
    4
    >>> fib4(6)
    8
    >>> fib4(7)
    14
    """
    if n < 0:
        raise ValueError("n must be nonnegative")
    if n < 4:
        return (0, 0, 2, 0)[n]

    first, second, third, fourth = 0, 0, 2, 0
    for _ in range(4, n + 1):
        first, second, third, fourth = second, third, fourth, first + second + third + fourth
    return fourth
