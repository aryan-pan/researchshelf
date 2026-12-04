"""Meta-analysis statistics against reference values for the BCG vaccine
trials (Colditz et al. 1994; metafor's ``dat.bcg``), computed independently
with scipy (direct maximisation of the restricted likelihood, root finding,
the t distribution) and statsmodels (DerSimonian–Laird, Mantel–Haenszel
odds ratio, OLS for the small-study tests). REML τ² and the pooled log risk
ratio also match metafor's published output (0.3132, −0.7145)."""

import math

import pytest

from researchshelf import metastats as m

# (vaccinated TB+, vaccinated TB−, control TB+, control TB−)
BCG = [
    (4, 119, 11, 128), (6, 300, 29, 274), (3, 228, 11, 209), (62, 13536, 248, 12619),
    (33, 5036, 47, 5761), (180, 1361, 372, 1079), (8, 2537, 10, 619),
    (505, 87886, 499, 87892), (29, 7470, 45, 7232), (17, 1699, 65, 1600),
    (186, 50448, 141, 27197), (5, 2493, 3, 2338), (27, 16886, 29, 17825),
]
STUDIES = [{"events1": a, "n1": a + b, "events2": c, "n2": c + d} for a, b, c, d in BCG]
LOG_RR = [
    (math.log((a / (a + b)) / (c / (c + d))), 1 / a - 1 / (a + b) + 1 / c - 1 / (c + d))
    for a, b, c, d in BCG
]

REF = {
    "q": 152.2330080823734,
    "tau2_reml": 0.3132432628912972,
    "tau2_pm": 0.31806845220502417,
    "tau2_dl": 0.30876026286237634,
    "reml_est": -0.7145323425931489,
    "reml_se": 0.17978151720378535,
    "hk_se": 0.18079174419280558,
    "hk_lower": -1.1084437143383494,
    "hk_upper": -0.32062097084794844,
    "hk_p": 0.0019200150952917434,
    "pi_lower": -2.0083759169984283,
    "pi_upper": 0.5793112318121305,
    "i2_reml": 92.22138463015844,
    "mh_logor": -0.4734109883885853,
    "mh_logor_se": 0.04100777840423145,
    "mh_logrr": -0.45370960468375404,
    "mh_logrr_var": 0.0015474284323668084,
    "peto": -0.47444631094063655,
    "peto_var": 0.0016531608469998287,
    "egger_int": -2.1120421208932987,
    "egger_se": 1.5072213283570086,
    "egger_p": 0.18870699508197844,
    "harbord_int": -2.0929915407942374,
    "harbord_p": 0.23497195212206592,
}


def close(value, key, rel=1e-6):
    assert value == pytest.approx(REF[key], rel=rel, abs=1e-9), key


def test_distributions():
    quantiles = {1: 12.706204736174694, 2: 4.302652729749462, 3: 3.1824463052837078,
                 5: 2.5705818356363146, 11: 2.200985160091639, 30: 2.0422724563012378}
    for df, q in quantiles.items():
        assert m.t_quantile(0.975, df) == pytest.approx(q, rel=1e-9)
    assert m.t_sf2(2.3, 7) == pytest.approx(0.05499109520437159, rel=1e-9)
    assert m.chi2_sf(12.5, 4) == pytest.approx(0.013995792487650894, rel=1e-9)


def test_tau2_estimators():
    close(m.tau2_reml(LOG_RR), "tau2_reml")
    close(m.tau2_pm(LOG_RR), "tau2_pm")
    close(m.tau2_dl(LOG_RR), "tau2_dl")
    # Homogeneous studies: every estimator gives zero.
    same = [(0.2, 0.04), (0.21, 0.05), (0.19, 0.03)]
    assert m.tau2_reml(same) == m.tau2_pm(same) == m.tau2_dl(same) == 0


def test_reml_hksj_and_prediction_interval():
    plain = m.pool(LOG_RR, "random", "reml")
    close(plain.estimate, "reml_est")
    close(plain.se, "reml_se")
    close(plain.q, "q")
    close(plain.i2, "i2_reml")
    close(plain.pi_lower, "pi_lower")
    close(plain.pi_upper, "pi_upper")
    assert plain.ci_method == "z"
    hk = m.pool(LOG_RR, "random", "reml", hksj=True)
    close(hk.se, "hk_se")
    close(hk.lower, "hk_lower")
    close(hk.upper, "hk_upper")
    close(hk.p, "hk_p")
    assert (hk.ci_method, hk.t_df) == ("hksj", 12)
    # HKSJ only applies with heterogeneity and three or more studies.
    assert m.pool(LOG_RR[:2], "random", "reml", hksj=True).ci_method == "z"
    assert m.pool(LOG_RR, "fixed", "reml", hksj=True).pi_lower is None


def test_dl_i2_matches_the_q_formula():
    p = m.pool(LOG_RR, "random", "dl")
    assert p.i2 == pytest.approx((p.q - p.df) / p.q * 100, rel=1e-12)


def test_mantel_haenszel_and_peto():
    est, var = m.mantel_haenszel(STUDIES, "or")
    close(est, "mh_logor")
    close(math.sqrt(var), "mh_logor_se")
    est, var = m.mantel_haenszel(STUDIES, "rr")
    close(est, "mh_logrr")
    close(var, "mh_logrr_var")
    est, var, _ = m.peto(STUDIES)
    close(est, "peto")
    close(var, "peto_var")


def test_small_study_tests():
    egger = m.egger(LOG_RR)
    close(egger["intercept"], "egger_int")
    close(egger["se"], "egger_se")
    close(egger["p"], "egger_p")
    harbord = m.harbord(STUDIES)
    close(harbord["intercept"], "harbord_int")
    close(harbord["p"], "harbord_p")


def test_subgroup_difference():
    test = m.subgroup_difference([(0.5, 0.1), (0.1, 0.1)])
    assert test["q"] == pytest.approx(8.0)
    assert test["df"] == 1
    assert test["p"] == pytest.approx(m.chi2_sf(8.0, 1))
    assert m.subgroup_difference([(0.5, 0.1)]) is None
