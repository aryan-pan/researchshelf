"""Meta-analysis statistics in pure Python (review-sized data needs no
numpy): the t distribution, between-study variance estimators
(DerSimonian–Laird, REML, Paule–Mandel), Hartung–Knapp–Sidik–Jonkman
intervals, prediction intervals, Mantel–Haenszel and Peto pooling for
binary outcomes, small-study tests (Egger; Harbord for odds ratios),
subgroup differences and leave-one-out.

Formulas follow the Cochrane Handbook (chapter 10) and metafor; the tests
check them against values computed independently (scipy, statsmodels and
a direct maximisation of the restricted likelihood).
"""

import math
from dataclasses import dataclass, field

Z95 = 1.959963984540054
TAU2_METHODS = ("reml", "pm", "dl")
POOLING_METHODS = ("iv", "mh", "peto")
SMALL_STUDY_MIN_K = 10


# ---------------------------------------------------------------- distributions


def normal_p(z: float) -> float:
    """Two-sided p-value of a standard normal statistic."""
    return math.erfc(abs(z) / math.sqrt(2))


def chi2_sf(x: float, df: int) -> float:
    """P(X > x) for a chi-square variable: the regularized upper gamma
    function Q(df/2, x/2) by series or continued fraction."""
    if x <= 0:
        return 1.0
    a, x = df / 2, x / 2
    lg = math.lgamma(a)
    if x < a + 1:
        term = total = 1 / a
        ap = a
        for _ in range(500):
            ap += 1
            term *= x / ap
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return max(0.0, 1 - total * math.exp(-x + a * math.log(x) - lg))
    b = x + 1 - a
    c = 1 / 1e-300
    d = 1 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return min(1.0, math.exp(-x + a * math.log(x) - lg) * h)


def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (tiny if abs(d) < tiny else d)
    h = d
    for m in range(1, 1000):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1 / (tiny if abs(d) < tiny else d)
        c = 1 + aa / c
        c = tiny if abs(c) < tiny else c
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1 / (tiny if abs(d) < tiny else d)
        c = 1 + aa / c
        c = tiny if abs(c) < tiny else c
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return h


def beta_inc(a: float, b: float, x: float) -> float:
    """The regularized incomplete beta function I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x)
        + b * math.log1p(-x)
    )
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1 - front * _betacf(b, a, 1 - x) / b


def t_sf2(t: float, df: float) -> float:
    """Two-sided p-value of a t statistic."""
    return beta_inc(df / 2, 0.5, df / (df + t * t))


def t_quantile(p: float, df: float) -> float:
    """The t value with P(T <= t) = p (p > 0.5), by bisection."""
    target = 2 * (1 - p)
    lo, hi = 0.0, 1.0
    while t_sf2(hi, df) > target:
        hi *= 2
    for _ in range(200):
        mid = (lo + hi) / 2
        if t_sf2(mid, df) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ---------------------------------------------------------------- τ² estimators


def _fe(effects, tau2=0.0):
    w = [1 / (v + tau2) for _, v in effects]
    sw = sum(w)
    mu = sum(wi * y for wi, (y, _) in zip(w, effects, strict=True)) / sw
    return w, sw, mu


def tau2_dl(effects) -> float:
    w, sw, mu = _fe(effects)
    q = sum(wi * (y - mu) ** 2 for wi, (y, _) in zip(w, effects, strict=True))
    df = len(effects) - 1
    c = sw - sum(wi * wi for wi in w) / sw
    return max(0.0, (q - df) / c) if df > 0 and c > 0 else 0.0


def tau2_reml(effects, tol: float = 1e-10, max_iter: int = 200) -> float:
    """Restricted maximum likelihood by Fisher scoring (as metafor), from
    the DerSimonian–Laird value, with step halving to stay at or above 0."""
    if len(effects) < 2:
        return 0.0
    tau2 = tau2_dl(effects)
    for _ in range(max_iter):
        w, sw, mu = _fe(effects, tau2)
        sw2 = sum(wi * wi for wi in w)
        sw3 = sum(wi ** 3 for wi in w)
        ypp_y = sum((wi * (y - mu)) ** 2 for wi, (y, _) in zip(w, effects, strict=True))
        tr_p = sw - sw2 / sw
        tr_pp = sw2 - 2 * sw3 / sw + (sw2 / sw) ** 2
        step = (ypp_y - tr_p) / tr_pp
        while tau2 + step < 0:
            step /= 2
            if abs(step) < tol:
                return 0.0 if tau2 < tol else tau2
        tau2 += step
        if abs(step) < tol:
            break
    return max(0.0, tau2)


def _q_star(effects, tau2: float) -> float:
    w, _, mu = _fe(effects, tau2)
    return sum(wi * (y - mu) ** 2 for wi, (y, _) in zip(w, effects, strict=True))


def tau2_pm(effects, tol: float = 1e-12) -> float:
    """Paule–Mandel: the τ² at which the generalised Q equals k − 1."""
    df = len(effects) - 1
    if df < 1 or _q_star(effects, 0.0) <= df:
        return 0.0
    lo, hi = 0.0, max(1e-4, tau2_dl(effects) * 2 + 1e-4)
    while _q_star(effects, hi) > df:
        hi *= 2
    while hi - lo > tol * max(1.0, hi):
        mid = (lo + hi) / 2
        if _q_star(effects, mid) > df:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def tau2_of(effects, method: str) -> float:
    return {"reml": tau2_reml, "pm": tau2_pm}.get(method, tau2_dl)(effects)


# ---------------------------------------------------------------- pooling


@dataclass
class Pooled:
    estimate: float
    se: float
    lower: float
    upper: float
    z: float
    p: float
    q: float
    df: int
    q_p: float
    i2: float
    tau2: float
    weights: list[float]
    tau2_method: str = "dl"
    ci_method: str = "z"  # "z" or "hksj"
    t_df: int | None = None
    pi_lower: float | None = None
    pi_upper: float | None = None
    extra: dict = field(default_factory=dict)


def _heterogeneity(effects) -> tuple[float, int, float]:
    w, sw, mu = _fe(effects)
    q = sum(wi * (y - mu) ** 2 for wi, (y, _) in zip(w, effects, strict=True))
    df = len(effects) - 1
    return q, df, chi2_sf(q, df) if df > 0 else 1.0


def i2_from_tau2(effects, tau2: float) -> float:
    """I² = τ² / (τ² + s²), s² the typical within-study variance (Higgins
    and Thompson); with the DerSimonian–Laird τ² it equals (Q − df) / Q."""
    k = len(effects)
    if k < 2 or tau2 <= 0:
        return 0.0
    w = [1 / v for _, v in effects]
    sw, sw2 = sum(w), sum(wi * wi for wi in w)
    s2 = (k - 1) * sw / (sw * sw - sw2)
    return 100 * tau2 / (tau2 + s2)


def pool(
    effects: list[tuple[float, float]], model: str = "random", tau2_method: str = "dl",
    hksj: bool = False,
) -> Pooled | None:
    """Inverse-variance pooling of (y, variance) pairs. The random model
    uses ``tau2_method``; ``hksj`` switches its interval to Hartung–Knapp–
    Sidik–Jonkman (t with k − 1 df) when τ² > 0 and k > 2. Random-effects
    results with k ≥ 3 carry a 95% prediction interval (t with k − 2 df).
    Weights come back as percentages in input order."""
    if not effects:
        return None
    k = len(effects)
    q, df, q_p = _heterogeneity(effects)
    method = tau2_method if tau2_method in TAU2_METHODS else "dl"
    tau2 = tau2_of(effects, method) if k > 1 else 0.0
    if model == "random":
        w, sw, estimate = _fe(effects, tau2)
    else:
        w, sw, estimate = _fe(effects)
    se = math.sqrt(1 / sw)
    result = Pooled(
        estimate=estimate, se=se, lower=estimate - Z95 * se, upper=estimate + Z95 * se,
        z=estimate / se, p=normal_p(estimate / se), q=q, df=df, q_p=q_p,
        i2=i2_from_tau2(effects, tau2), tau2=tau2, weights=[100 * wi / sw for wi in w],
        tau2_method=method,
    )
    if model != "random":
        return result
    if hksj and tau2 > 0 and k > 2:
        scale = sum(wi * (y - estimate) ** 2 for wi, (y, _) in zip(w, effects, strict=True))
        se_hk = math.sqrt(scale / (k - 1) / sw)
        crit = t_quantile(0.975, k - 1)
        result.se = se_hk
        result.lower, result.upper = estimate - crit * se_hk, estimate + crit * se_hk
        result.z = estimate / se_hk
        result.p = t_sf2(result.z, k - 1)
        result.ci_method, result.t_df = "hksj", k - 1
    if k >= 3:
        half = t_quantile(0.975, k - 2) * math.sqrt(tau2 + result.se ** 2)
        result.pi_lower, result.pi_upper = estimate - half, estimate + half
    return result


# ---------------------------------------------------------------- binary: MH and Peto


def _cells(study: dict) -> tuple[float, float, float, float]:
    e1, n1, e2, n2 = (float(study[k]) for k in ("events1", "n1", "events2", "n2"))
    return e1, n1 - e1, e2, n2 - e2


def mantel_haenszel(studies: list[dict], measure: str) -> tuple[float, float]:
    """Pooled log odds or risk ratio and its variance (Robins–Breslow–
    Greenland for OR, Greenland–Robins for RR). Studies are raw 2×2 counts;
    no continuity correction is needed."""
    if measure == "or":
        r = s = sp_r = sps_qr = sq_s = 0.0
        for study in studies:
            a, b, c, d = _cells(study)
            n = a + b + c + d
            ri, si = a * d / n, b * c / n
            pi, qi = (a + d) / n, (b + c) / n
            r, s = r + ri, s + si
            sp_r += pi * ri
            sps_qr += pi * si + qi * ri
            sq_s += qi * si
        if r <= 0 or s <= 0:
            raise ValueError("the Mantel–Haenszel odds ratio is not estimable")
        var = sp_r / (2 * r * r) + sps_qr / (2 * r * s) + sq_s / (2 * s * s)
        return math.log(r / s), var
    r = s = num = 0.0
    for study in studies:
        a, b, c, d = _cells(study)
        n1, n2 = a + b, c + d
        n = n1 + n2
        r += a * n2 / n
        s += c * n1 / n
        num += (n1 * n2 * (a + c) - a * c * n) / (n * n)
    if r <= 0 or s <= 0:
        raise ValueError("the Mantel–Haenszel risk ratio is not estimable")
    return math.log(r / s), num / (r * s)


def peto_parts(study: dict) -> tuple[float, float]:
    """(O − E, V) for one study's 2×2 table."""
    a, b, c, d = _cells(study)
    n1, n2, m1, m2 = a + b, c + d, a + c, b + d
    n = n1 + n2
    return a - n1 * m1 / n, n1 * n2 * m1 * m2 / (n * n * (n - 1))


def peto(studies: list[dict]) -> tuple[float, float, float]:
    """Pooled Peto log odds ratio, its variance, and the heterogeneity Q."""
    parts = [peto_parts(s) for s in studies]
    so = sum(o for o, _ in parts)
    sv = sum(v for _, v in parts)
    if sv <= 0:
        raise ValueError("the Peto odds ratio is not estimable")
    q = sum(o * o / v for o, v in parts if v > 0) - so * so / sv
    return so / sv, 1 / sv, max(0.0, q)


# ---------------------------------------------------------------- small-study tests


def _ols(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    """Intercept, its standard error, and the residual df of y = a + b x."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0 or n < 3:
        raise ValueError("not enough spread to fit a line")
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    a = my - b * mx
    rss = sum((y - a - b * x) ** 2 for x, y in zip(xs, ys, strict=True))
    s2 = rss / (n - 2)
    se_a = math.sqrt(s2 * (1 / n + mx * mx / sxx))
    return a, se_a, n - 2


def egger(effects: list[tuple[float, float]]) -> dict:
    """Egger's regression: standardised effect on precision; the intercept
    measures funnel asymmetry."""
    ses = [math.sqrt(v) for _, v in effects]
    a, se_a, df = _ols([1 / s for s in ses], [y / s for (y, _), s in zip(effects, ses,
                                                                         strict=True)])
    t = a / se_a
    return {"test": "egger", "intercept": a, "se": se_a, "t": t, "df": df, "p": t_sf2(t, df)}


def harbord(studies: list[dict]) -> dict:
    """Harbord's modified test for odds ratios: Z/√V on √V from each 2×2
    table's score statistics."""
    parts = [peto_parts(s) for s in studies]
    xs = [math.sqrt(v) for _, v in parts]
    ys = [o / math.sqrt(v) for o, v in parts]
    a, se_a, df = _ols(xs, ys)
    t = a / se_a
    return {"test": "harbord", "intercept": a, "se": se_a, "t": t, "df": df, "p": t_sf2(t, df)}


# ---------------------------------------------------------------- subgroups


def subgroup_difference(groups: list[tuple[float, float]]) -> dict | None:
    """Test for differences between subgroup estimates given as
    (estimate, se): Q between, its df and p."""
    if len(groups) < 2:
        return None
    w = [1 / (se * se) for _, se in groups]
    sw = sum(w)
    mu = sum(wi * y for wi, (y, _) in zip(w, groups, strict=True)) / sw
    q = sum(wi * (y - mu) ** 2 for wi, (y, _) in zip(w, groups, strict=True))
    df = len(groups) - 1
    i2 = max(0.0, (q - df) / q) * 100 if q > 0 else 0.0
    return {"q": q, "df": df, "p": chi2_sf(q, df), "i2": i2}
