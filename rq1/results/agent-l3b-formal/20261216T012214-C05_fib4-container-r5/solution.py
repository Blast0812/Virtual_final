def fib4(n: int) -> int:
    """Return the nth term of the Fib4 sequence.

    The sequence starts with 0, 0, 2, 0. Each subsequent term is
    the sum of the preceding four terms.

    >>> fib4(5)
    4
    >>> fib4(6)
    8
    >>> fib4(7)
    14
    """
    if n < 0:
        raise ValueError("n must be nonnegative")

    terms = (0, 0, 2, 0)
    if n < len(terms):
        return terms[n]

    a, b, c, d = terms
    for _ in range(3, n):
        a, b, c, d = b, c, d, a + b + c + d
    return d
