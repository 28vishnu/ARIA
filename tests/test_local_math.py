import time

import pytest

from brain.math_engine.local_math import solve_text as s


@pytest.mark.parametrize("q,expected", [
    ("2+2*5", "12"), ("What is 2+2*5?", "12"), ("(1+2)^3", "27"), ("2^3^2", "512"), ("-3+10", "7"),
    ("10/4", "5/2"), ("0.1+0.2", "3/10"), ("5!", "120"), ("what is 5!", "120"), ("3(4+1)", "15"),
    ("sqrt(144)", "12"), ("abs(-7)", "7"), ("gcd(12,18)", "GCD(12, 18) = 6"), ("200*15%", "30"),
])
def test_arithmetic(q, expected):
    assert s(q).split(" ≈")[0] == expected


def test_irrational_has_exact_and_decimal():
    out = s("sqrt(2)")
    assert out.startswith("sqrt(2)") and "1.41421356" in out


def test_matrices():
    assert s("determinant of [[1,2],[3,4]]") == "det = -2"
    assert "[3/2, -1/2]" in s("inverse of [[1,2],[3,4]]")
    assert "[1, 3]" in s("transpose of [[1,2],[3,4]]")
    assert s("rank of [[1,2],[2,4]]") == "rank = 1"
    assert "[19, 22]" in s("[[1,2],[3,4]] * [[5,6],[7,8]]")
    assert "singular" in s("inverse of [[1,2],[2,4]]")
    assert "square" in s("determinant of [[1,2,3],[4,5,6]]")


def test_matrix_rejects_junk():
    assert "plain numbers" in s('determinant of [["a","b"],["c","d"]]')
    assert "rectangular" in s("determinant of [[1,2],[3]]")


def test_algebra_and_calculus():
    assert s("solve x^2-5x+6=0") == "Solutions: x = 2, x = 3"
    assert s("solve 2x+3=11") == "Solutions: x = 4"
    assert s("derivative of x^3+2x").endswith("3*x^2 + 2")
    assert "x^3/3 + C" in s("integrate x^2")
    assert s("integrate x^2 from 0 to 3").endswith("= 9")
    assert s("limit of 1/x as x -> oo").endswith("= 0")


def test_statistics():
    assert s("mean of 1,2,3,4") == "mean = 5/2"
    assert s("median of 5, 1, 3") == "median = 3"
    assert s("mode of 1,2,2,3") == "mode = 2"
    assert "sample std dev" in s("standard deviation of 2,4,4,4,5,5,7,9")


def test_units():
    assert s("convert 10 km to mi").startswith("10 km = 6.2137")
    assert s("100 c to f") == "100 °C = 212 °F"
    assert s("5 lb to kg").startswith("5 lb = 2.26796")
    assert s("convert 5 parsecs to bananas") is None


def test_number_theory_and_logic():
    assert s("is 97 prime") == "97 is prime."
    assert s("is 91 prime") == "91 is not prime."
    assert s("prime factors of 360") == "360 = 2^3 × 3^2 × 5"
    assert s("lcm of 4 and 6") == "LCM(4, 6) = 12"
    assert s("17 mod 5") == "17 mod 5 = 2"
    out = s("truth table for p and (q or not p)")
    assert "p | q | result" in out and "(contingent)" in out
    assert "(tautology)" in s("truth table for p or not p")
    assert "(contradiction)" in s("truth table for p and not p")


@pytest.mark.parametrize("q", [
    "hello jarvis", "What is binary search?", "tell me a story", "2 apples", "what is love",
    "", "   ", "who are you?", "42",
])
def test_non_math_text_is_left_alone(q):
    assert s(q) is None


@pytest.mark.parametrize("q", [
    "__import__('os').system('echo pwned')", "().__class__.__bases__[0].__subclasses__()",
    "open('/etc/passwd').read()", "exec('print(1)')", "eval('1+1')", "2+2; import os",
    "determinant of [[__import__('os')]]", "solve x=__import__('os')",
    "derivative of __import__('os').getcwd()", "1 if True else 2", "lambda: 1",
])
def test_injection_strings_are_never_executed(q):
    out = s(q)
    assert out is None or "pwned" not in out
    assert out is None or "root:" not in out and "<module" not in out


def test_hostile_sizes_are_refused_quickly():
    t0 = time.time()
    for q in ("2**99999999", "9**9**9", "factorial(10**9)", "100000!", "(" * 500 + "1" + ")" * 500,
              "x" * 1000, "9999999999^9999999999"):
        out = s(q)
        assert out is None or any(w in out for w in ("too large", "astronomically", "nested", "Factorial",
                                                      "couldn't", "incomplete"))
    assert time.time() - t0 < 5


def test_errors_are_gentle():
    assert s("10/0") == "Division by zero is undefined."
    assert "incomplete" in s("2+") or "couldn't" in s("2+")
    assert s("5 mod 0") == "Modulo by zero is undefined."
