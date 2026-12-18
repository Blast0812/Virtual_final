def fib4(n: int) -> int:
    """Return the nth Fib4 number, starting with 0, 0, 2, 0."""
    if n < 0:
        raise ValueError("n must be nonnegative")
    if n < 4:
        return (0, 0, 2, 0)[n]

    a, b, c, d = 0, 0, 2, 0
    for _ in range(4, n + 1):
        a, b, c, d = b, c, d, a + b + c + d
    return d
