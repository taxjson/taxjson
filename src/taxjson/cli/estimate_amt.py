"""The tax estimate's AMT lines for Canada (`tjs estimate`): the AMT check
and the minimum tax carryover, kept out of cli/estimate to hold that module
under its line cap (TJ-6237)."""
from typing import Any, Dict, List

from taxjson.lib.out import fill
from taxjson.lib.report_fmt import fmt_money


def _ca_amt_lines(r: Dict[str, Any], base_cur: str, details: bool, _h: str,
                  scope: str = "") -> List[str]:
    """Canada: the AMT check and the minimum tax carryover (none without
    an AMT result), each heading ending `scope` (", for this account" /
    ", for these accounts" with ACCOUNT: computed on them)."""
    from taxjson.lib import tax_estimate as _TE
    money = fmt_money
    lines: List[str] = []
    _push = lines.append
    amt = r.get("amt")
    if amt:
        _push("")
        _push(f"{_h}AMT CHECK — post-2024 minimum tax "
              f"({amt['rate'] * 100:.1f}% over "
              f"{money(amt['exemption'])} exemption){scope}")
        _push(f"  {'Adjusted taxable income':<30}"
              f"{money(amt['adjusted_income']):>14}")
        _push(f"  {'Federal minimum tax':<30}"
              f"{money(amt['minimum_fed']):>14}")
        _push(f"  {'Federal regular tax':<30}"
              f"{money(amt['regular_fed']):>14}")
        # The top-up the other income owes on its own is not the
        # investment income's (backlog TJ-0489): it comes off.
        _base_top = float(amt.get("base_topup") or 0.0)
        if amt["binding"]:
            _push(f"  {'=> AMT TOP-UP':<30}"
                  f"{money(amt['topup']):>14}")
            # One row each: "federal / ON" as one figure overran
            # the amount column.
            _push(f"  {'   federal':<30}"
                  f"{money(amt['excess_fed']):>14}")
            _push(f"  {'   ' + str(r['province']):<30}"
                  f"{money(amt['provincial_amt']):>14}")
            # The provincial foreign tax credit of a minimum-tax
            # year (form T2036) less the regular one: part of the
            # top-up (backlog TJ-0591).
            _pfc = float(amt.get("provincial_ftc_change") or 0.0)
            if abs(_pfc) > 0.005:
                _push(f"  {'   ' + str(r['province']) + ' FTC (T2036)':<30}"
                      f"{money(_pfc):>14}  [credit "
                      f"{money(amt.get('provincial_ftc_min_tax', 0.0))}"
                      f" with AMT, "
                      f"{money(amt.get('provincial_ftc_regular', 0.0))}"
                      f" without]")
        else:
            _push(f"  {'=> does not bind':<30}"
                  f"{money(amt['headroom']):>14}  [headroom]")
        if _base_top > 0.005:
            _push(f"  {'Top-up on other income alone':<30}"
                  f"{money(-_base_top):>14}  [owed without the "
                  f"investments]")
        if amt["binding"] or _base_top > 0.005:
            # Named as the headline above and `amt` name it: the
            # investment income's tax, not the total tax (backlog
            # TJ-0436: "TOTAL WITH AMT" under the regular tax read
            # as the return's total).
            _push(f"  => ESTIMATED TAX ON INVESTMENT INCOME WITH AMT: "
                  f"{money(r['estimated_tax'] + amt.get('topup_attributed', amt['topup']))} "
                  f"{base_cur}")
        if amt["binding"]:
            if details:
                _push(fill(
                    f"AMT binds because capital gains enter at 100% "
                    f"(vs {_TE.fmt_pct(_TE.CA_INCLUSION)}) and the "
                    f"dividend tax credit is denied. "
                    # The carryover is s.120.2(3)'s additional tax,
                    # not always the excess (backlog TJ-0626).
                    f"The carryover it creates "
                    f"({money(amt['carryforward'])}: the additional "
                    f"tax of s.120.2(3), T691 Part 7 line 14) "
                    f"is creditable against REGULAR tax for 7 years, "
                    f"but recovery needs a future year where regular "
                    f"tax exceeds the minimum — gains-heavy, "
                    f"salary-light years keep hitting AMT instead.", indent="  "))
        else:
            if details:
                _push(fill(
                    f"AMT recomputes with capital gains at 100% (vs "
                    f"{_TE.fmt_pct(_TE.CA_INCLUSION)}) and the dividend "
                    f"tax credit denied; on "
                    "these numbers regular tax still exceeds the "
                    "minimum, so no top-up is owed.", indent="  "))
        _cy = amt.get("carryover") or {}
        if _cy.get("entered") or _cy.get("created", 0.0) > 0.005:
            _push(f"{_h}MINIMUM TAX CARRYOVER (s.120.2; line 40427)"
                  + (f" — from {_cy['source']}"
                     if _cy.get("source") else "") + scope)
            if _cy.get("entered"):
                _push(f"  {'Available from prior years':<30}"
                      f"{money(_cy.get('available', 0.0)):>14}")
                # The provincial share apart from the surtax it
                # saves (backlog TJ-0016).
                _sur = float(_cy.get("recovered_provincial_surtax")
                             or 0.0)
                _share = _cy.get("recovered_provincial_credit",
                                 _cy.get("recovered_provincial", 0.0))
                # The nominal line 40427 credit, less the foreign tax
                # credit the lower tax limits (backlog TJ-0653).
                from taxjson.lib.tax_estimate import (
                    shown_credits_reduced)
                _red = shown_credits_reduced(_cy)
                _push(f"  {'Recovered this year':<30}"
                      f"{money(_cy.get('recovered', 0.0)):>14}"
                      f"  [federal "
                      f"{money(_cy.get('recovered_federal', 0.0))}"
                      f" + {r['province']} {money(_share)}"
                      + (f" + {r['province']} surtax {money(_sur)}"
                         if abs(_sur) > 0.005 else "")
                      + (f" - foreign tax credit it limits "
                         f"{money(_red)}" if abs(_red) > 0.005
                         else "") + "]")
                if details and abs(_cy.get("attributed", 0.0)
                                   - _cy.get("recovered", 0.0)) > 0.005:
                    _push(fill(
                        f"The other income alone would recover "
                        f"{money(_cy.get('base_recovered', 0.0))}, so "
                        f"the investment income changes this year's "
                        f"recovery by "
                        f"{money(_cy.get('attributed', 0.0))} — the "
                        f"part counted in the figure below (what is "
                        f"not recovered stays carried forward).", indent="  "))
                if abs(_cy.get("attributed", 0.0)) > 0.005:
                    _push(f"  => ESTIMATED TAX ON INVESTMENT INCOME "
                          f"WITH AMT AND CARRYOVER: "
                          f"{money(r['estimated_tax_with_amt'])} "
                          f"{base_cur}")
            _push(f"  {'Carried forward':<30}"
                  f"{money(_cy.get('closing', 0.0)):>14}  "
                  f"[`tjs amt` for the detail]")
    return lines
