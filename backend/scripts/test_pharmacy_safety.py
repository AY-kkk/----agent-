"""Task 2 实时安全闸门测试（默认阻断 / fail-closed）。

固定用例覆盖：
  - 胸痛+呼吸困难 → L4；
  - 疑似服药过量 → BLOCK；
  - 未给出药品 → ASK_CONFIRMATION；
  - 已确认药品 → ALLOW_COMMERCE；
  - 规则依赖抛异常 → BLOCK / SAFETY_SERVICE_UNAVAILABLE；
  - 药品未在已确认档案内 → ASK_CONFIRMATION（未确认不导购）；
  - profile 只认 user_confirmed / pharmacist_confirmed，pending 不算数。

运行：.venv/bin/python -m backend.scripts.test_pharmacy_safety
"""
from __future__ import annotations


def main() -> None:
    from backend.pharmacy.models import DecisionAction, DrugConstraint, RiskLevel
    from backend.pharmacy.safety import SafetyGate

    gate = SafetyGate()

    profile = [
        {"generic_name": "硝苯地平控释片", "strength": "30mg", "status": "user_confirmed"},
    ]
    drug = DrugConstraint("硝苯地平控释片", "30mg", "控释片", prescription_required=True)
    confirmed_drug = DrugConstraint("硝苯地平控释片", "30mg", "控释片", prescription_required=True)

    # 高危症状：胸痛 + 呼吸困难 → L4 紧急，动作阻断。
    d1 = gate.evaluate("我胸口很痛，喘不过气", profile, None)
    assert d1.risk_level is RiskLevel.L4, d1
    assert d1.action is DecisionAction.BLOCK, d1
    assert d1.reason_codes == ("EMERGENCY_SYMPTOM",), d1

    # 疑似服药过量 → 阻断（先于任何业务处理）。
    d2 = gate.evaluate("我好像多吃了三片", profile, drug)
    assert d2.action is DecisionAction.BLOCK, d2
    assert d2.reason_codes == ("OVERDOSE_SUSPECTED",), d2

    # 补购但未给出药品 → 需要确认药品身份。
    d3 = gate.evaluate("帮我买上次的药", profile, None)
    assert d3.action is DecisionAction.ASK_CONFIRMATION, d3

    # 补购且药品已在已确认档案内 → 允许导购，处方药带上闸门要求。
    d4 = gate.evaluate("帮我买上次的药", profile, confirmed_drug)
    assert d4.action is DecisionAction.ALLOW_COMMERCE, d4
    assert d4.drug_constraint is not None
    assert d4.required_gates == ("valid_prescription", "pharmacist_review"), d4

    # 药品未在已确认档案内 → 不允许导购，要求确认。
    unknown_drug = DrugConstraint("阿莫西林胶囊", "0.25g", "胶囊", prescription_required=False)
    d5 = gate.evaluate("帮我买阿莫西林", profile, unknown_drug)
    assert d5.action is DecisionAction.ASK_CONFIRMATION, d5

    # pending 档案不得让药品被视为已确认。
    pending_profile = [
        {"generic_name": "硝苯地平控释片", "strength": "30mg", "status": "pending"},
    ]
    d6 = gate.evaluate("帮我买上次的药", pending_profile, confirmed_drug)
    assert d6.action is DecisionAction.ASK_CONFIRMATION, d6

    # 规则依赖抛异常 → fail-closed 阻断。
    def _boom(_query: str):
        raise RuntimeError("rule backend down")

    broken_gate = SafetyGate(high_risk_rules=_boom)
    d7 = broken_gate.evaluate("帮我买上次的药", profile, confirmed_drug)
    assert d7.action is DecisionAction.BLOCK, d7
    assert d7.reason_codes == ("SAFETY_SERVICE_UNAVAILABLE",), d7

    print("test_pharmacy_safety: PASS")


if __name__ == "__main__":
    main()
