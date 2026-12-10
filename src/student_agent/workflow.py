"""L3A multi-agent workflow: coordinator, specialist agents, policy agent and verifier.

Rules only (no LLM). The coordinator reads the claim family from the customer's words; every
conclusion comes from MCP evidence of this case, and refund, responsibility and actions follow
the text of ``get_policy``. Each agent calls only the tools it owns (``AGENT_OF_TOOL``).
"""

from __future__ import annotations

import asyncio
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .contracts import ContractError
from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter

COORDINATOR, VERIFIER = "coordinator", "verifier"
ORDER, PAYMENT, SHIPMENT, REFUND, POLICY = (
    "order-agent", "payment-agent", "shipment-agent", "refund-agent", "policy-agent")

# Tool permissions: every MCP tool belongs to exactly one agent.
AGENT_OF_TOOL = {
    "get_order": ORDER, "get_order_items": ORDER, "get_seller": ORDER,
    "get_payments": PAYMENT, "get_shipment": SHIPMENT, "get_refunds": REFUND,
    "get_policy": POLICY,
}
TOOL_DOMAIN = {
    "get_order": "order", "get_order_items": "item", "get_seller": "seller",
    "get_payments": "payment", "get_shipment": "shipment", "get_refunds": "refund",
    "get_policy": "policy",
}
ARGUMENT_NAME = {"get_policy": "topic", "get_seller": "seller_id"}  # others take order_id
TASK_CODE = {ORDER: "LOOKUP_ORDER", PAYMENT: "CHECK_PAYMENTS", SHIPMENT: "CHECK_SHIPMENT",
             REFUND: "CHECK_REFUNDS", POLICY: "LOOKUP_POLICY"}
FOUND_PREFIX = {ORDER: "ORDER", PAYMENT: "PAYMENTS", SHIPMENT: "SHIPMENT", REFUND: "REFUNDS",
                POLICY: "POLICY"}

# Claim family from the customer's words. Order matters: a refund-status message also says
# "canceled", so it is tested first. No match -> "general".
CLAIM_FAMILIES = (
    ("refund", re.compile(r"(?:haven't|have not|never|not) received (?:my|the) refund"
                          r"|where is (?:my|the) refund")),
    ("canceled", re.compile(r"cancel+ed\b.*\b(?:charged|money|card)\b")),
    ("unavailable", re.compile(r"out of stock|unavailable")),
    ("delivery", re.compile(r"\blate\b|promised date|never received|never arrived")),
    ("payment", re.compile(r"charged (?:twice|more)|double charge|same charge|more than one charge"
                           r"|does not match|wrong with the payment|several payments")),
)
# Evidence the coordinator asks for first, per claim family (one parallel round).
FIRST_SOURCES = {
    "canceled": ("get_order", "get_payments"),
    "unavailable": ("get_order", "get_order_items", "get_payments"),
    "delivery": ("get_order", "get_shipment"),
    "payment": ("get_payments",),
    "refund": ("get_refunds",),
    "general": ("get_order",),
}
POLICY_TOPIC = {"canceled": "refund", "unavailable": "refund", "delivery": "late_delivery",
                "payment": "payments", "refund": "refund_sla"}
# primary_issue -> (policy topic, rule key that must exist in that policy).
POLICY_RULE = {
    "canceled_order_paid": ("refund", "canceled_or_unavailable_after_payment"),
    "unavailable_order_paid": ("refund", "canceled_or_unavailable_after_payment"),
    "late_delivery_seller": ("late_delivery", "compensation"),
    "late_delivery_logistics": ("late_delivery", "compensation"),
    "unsupported_claim": ("late_delivery", "definition"),
    "valid_split_payment": ("payments", "split_payment"),
    "payment_mismatch": ("payments", "overcharge"),
    "duplicate_charge": ("payments", "duplicate_capture"),
    "refund_pending": ("refund_sla", "pending_within_sla"),
    "refund_failed": ("refund_sla", "failed_refund"),
}
# Evidence each conclusion rests on (GUIDE section 2); the policy of the issue is cited on top.
CITED_SOURCES = {
    "canceled_order_paid": ("get_order", "get_payments"),
    "unavailable_order_paid": ("get_order", "get_order_items", "get_payments"),
    "late_delivery_seller": ("get_order", "get_order_items", "get_shipment"),
    "late_delivery_logistics": ("get_order", "get_order_items", "get_shipment"),
    "unsupported_claim": ("get_order", "get_shipment"),
    "valid_split_payment": ("get_payments", "get_order_items"),
    "payment_mismatch": ("get_payments", "get_order_items"),
    "duplicate_charge": ("get_payments",),
    "refund_pending": ("get_refunds",),
    "refund_failed": ("get_refunds",),
}
REQUIRED_DOMAINS = {issue: {TOOL_DOMAIN[key] for key in keys} | {"policy"}
                    for issue, keys in CITED_SOURCES.items()}
DELIVERY_FIELD = {"order": ("get_order", "order_delivered_customer_date"),
                  "shipment": ("get_shipment", "delivered_at")}

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
MONEY_EPS = 0.005
MAX_ROUNDS = 4
CONFIDENCE = 0.9
CONFIDENCE_INDIRECT = 0.85  # one more inference step: resolved source conflict / contradicted claim
INSUFFICIENT_MAX_CONFIDENCE = 0.3
PLATFORM = ({"party_type": "platform", "party_id": None},)


# --- pure helpers ----------------------------------------------------------------------
def _time(value: str | None) -> datetime | None:
    return datetime.strptime(value, TIME_FORMAT) if value else None


def _money(value: float) -> float:
    return round(value, 2)


def _code(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", text.upper()).strip("_")[:60] or "UNKNOWN"


def _need(d: dict[str, Any], *keys: str) -> list[str]:
    return [key for key in keys if key not in d]


def _captures(d: dict[str, Any]) -> list[dict[str, Any]]:
    payments = d["get_payments"]["payments"]
    return sorted((p for p in payments if p["status"] == "captured"),
                  key=lambda p: p["payment_sequential"])


def _paid(captures: list[dict[str, Any]]) -> float:
    return _money(sum(p["payment_value"] for p in captures))


def _goods(items: list[dict[str, Any]]) -> float:
    return _money(sum(i["price"] + i["freight_value"] for i in items))


def _seller_ids(items: list[dict[str, Any]]) -> list[str]:
    return list(dict.fromkeys(i["seller_id"] for i in items))


def _duplicate_groups(captures: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Captures sharing one authorization_id with the same amount (first one is legitimate)."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for payment in captures:
        groups.setdefault(payment["authorization_id"], []).append(payment)
    return [group for group in groups.values() if len(group) > 1 and all(
        abs(p["payment_value"] - group[0]["payment_value"]) <= MONEY_EPS for p in group)]


def _delivery_conflict(d: dict[str, Any]) -> bool:
    return d["get_order"].get("order_delivered_customer_date") != d["get_shipment"]["delivered_at"]


def _trusted_source(d: dict[str, Any]) -> str | None:
    """Record the data_sources policy trusts for the delivery date (None: no such rule)."""
    rule = d.get("get_policy:data_sources", {}).get("delivery_date")
    if not rule:
        return None
    return "shipment" if "shipment" in rule.lower() else "order"


def _late_by(d: dict[str, Any], source: str) -> bool | None:
    """Late by calendar day against order_estimated_delivery_date (late_delivery policy)."""
    key, field = DELIVERY_FIELD[source]
    delivered = _time(d[key].get(field))
    estimated = _time(d["get_order"].get("order_estimated_delivery_date"))
    if delivered is None or estimated is None:
        return None
    return delivered.date() > estimated.date()


def _within_sla(refund: dict[str, Any], policy: dict[str, Any], received_at: str) -> bool:
    days = policy.get("processing_days")
    requested = _time(refund.get("requested_at"))
    if not isinstance(days, int) or requested is None:
        return False
    received = datetime.fromisoformat(received_at).replace(tzinfo=None)
    return received <= requested + timedelta(days=days)


def classify_claim(message: str) -> str:
    text = message.lower()
    return next((family for family, pattern in CLAIM_FAMILIES if pattern.search(text)), "general")


# --- coordinator rule: primary_issue ---------------------------------------------------
def decide(family: str, d: dict[str, Any], received_at: str) -> tuple[str | None, list[str]]:
    """The primary_issue rule, a pure function of the evidence received so far.

    Returns ``(issue, missing)``: ``missing`` lists the sources still needed; ``(None, [])``
    means no business rule fits the evidence, so the case goes to manual review.
    """
    first = FIRST_SOURCES[family]
    missing = _need(d, *first)
    if missing:
        return None, missing
    if not all(d[key].get("found", True) for key in first):  # found=false: evidence of absence
        return ("insufficient_evidence", []) if "get_order" in d else (None, ["get_order"])
    if family == "general":
        return None, []
    policy = "get_policy:" + POLICY_TOPIC[family]

    if family in ("canceled", "unavailable"):  # the family names the order_status it expects
        if d["get_order"]["order_status"] != family or _paid(_captures(d)) <= 0:
            return None, []
        items = d.get("get_order_items", {}).get("items", [])
        sellers = [f"get_seller:{seller}" for seller in _seller_ids(items)]
        issue = "canceled_order_paid" if family == "canceled" else "unavailable_order_paid"
        return issue, _need(d, policy, *sellers)

    if family == "payment":
        captures = _captures(d)
        if _duplicate_groups(captures):  # same authorization_id and same amount
            return "duplicate_charge", _need(d, policy)
        missing = _need(d, policy, "get_order_items")
        if missing:
            return None, missing
        paid, goods = _paid(captures), _goods(d["get_order_items"]["items"])
        if paid > goods + MONEY_EPS:
            return "payment_mismatch", []
        if len(captures) > 1 and abs(paid - goods) <= MONEY_EPS:
            return "valid_split_payment", []
        return None, []

    if family == "refund":
        missing = _need(d, policy)
        if missing:
            return None, missing
        refunds = d["get_refunds"]["refunds"]
        if any(r["status"] == "failed" for r in refunds):
            return "refund_failed", []
        pending = [r for r in refunds if r["status"] == "pending"]
        if pending and all(_within_sla(r, d[policy], received_at) for r in pending):
            return "refund_pending", []
        return None, []

    # family == "delivery": late, never received
    shipment = d["get_shipment"]
    if not shipment.get("delivered_at"):
        return None, []
    sources = [policy] + (["get_policy:data_sources"] if _delivery_conflict(d) else [])
    late_order, late_shipment = _late_by(d, "order"), _late_by(d, "shipment")
    if late_order == late_shipment:  # both records give the same verdict
        late = late_shipment
    else:  # they disagree: the data_sources policy decides which one to trust
        missing = _need(d, *sources)
        if missing:
            return None, missing
        trusted = _trusted_source(d)
        late = _late_by(d, trusted) if trusted else None
    if late is None:
        return None, []
    if not late:
        return "unsupported_claim", _need(d, *sources)
    missing = _need(d, *sources, "get_order_items")
    if missing:
        return None, missing
    items = d["get_order_items"]["items"]
    handed = _time(shipment.get("handed_to_carrier_at"))
    if not items or handed is None:
        return None, []
    carrier_date = d["get_order"].get("order_delivered_carrier_date")
    if (shipment.get("shipping_limit_date") != max(i["shipping_limit_date"] for i in items)
            or carrier_date != shipment["handed_to_carrier_at"]):
        return None, []  # a source conflict the data_sources policy has no rule for
    latest_limit = max(_time(i["shipping_limit_date"]) for i in items)
    # Responsibility by full timestamp (date and hour), not by calendar day.
    return ("late_delivery_seller" if handed > latest_limit else "late_delivery_logistics"), []


# --- policy agent: refund, responsibility, actions -------------------------------------
def resolve(issue: str, d: dict[str, Any]) -> dict[str, Any] | None:
    """Apply the policy text to the decided issue; None when the policy has no such rule."""
    topic, rule = POLICY_RULE[issue]
    policy_key = "get_policy:" + topic
    policy = d[policy_key]
    if rule not in policy:
        return None
    sources = CITED_SOURCES[issue]
    order_id = d[sources[0]]["order_id"]
    items = d["get_order_items"]["items"] if "get_order_items" in sources else []
    captures = _captures(d) if "get_payments" in sources else []
    entities: dict[str, list[str]] = {
        "order_ids": [order_id], "item_ids": [i["item_id"] for i in items], "seller_ids": [],
        "payment_references": [p["payment_reference"] for p in captures], "shipment_ids": [],
    }
    parts: dict[str, Any] = {
        "status": "action_required", "confidence": CONFIDENCE, "causes": [], "parties": [],
        "actions": [], "lines": [], "conflicts": [], "entities": entities,
        "cited": [*sources, policy_key], "decisions": [(policy_key, rule.upper())],
    }

    if issue in ("canceled_order_paid", "unavailable_order_paid"):
        entity = d["get_order"].get(policy.get("refund_line_entity", ""))
        if not entity:
            return None
        canceled = issue == "canceled_order_paid"
        parts["lines"] = [{"reason_code": "CANCELED_ORDER_REFUND" if canceled
                           else "UNAVAILABLE_ORDER_REFUND",
                           "amount_brl": _paid(captures), "entity_id": entity}]
        parts["causes"] = ["ORDER_CANCELED_AFTER_PAYMENT" if canceled
                           else "ITEM_UNAVAILABLE_AFTER_PAYMENT"]
        parts["parties"] = list(PLATFORM)
        parts["actions"] = ["REFUND_FULL_CAPTURED_AMOUNT"]
        sellers = [key for key in d if key.startswith("get_seller:")]
        parts["cited"] += sellers
        entities["seller_ids"] = [key.partition(":")[2] for key in sellers]

    elif issue == "duplicate_charge":
        groups = _duplicate_groups(captures)
        parts["lines"] = [{"reason_code": "DUPLICATE_CAPTURE",
                           "amount_brl": _money(p["payment_value"]),
                           "entity_id": p["payment_reference"]}
                          for group in groups for p in group[1:]]
        entities["payment_references"] = [p["payment_reference"] for group in groups for p in group]
        parts["causes"] = ["DUPLICATE_CAPTURE_SAME_AUTHORIZATION"]
        parts["parties"] = list(PLATFORM)
        parts["actions"] = ["REFUND_DUPLICATE_CAPTURE"]

    elif issue == "payment_mismatch":
        difference = _money(_paid(captures) - _goods(items))
        parts["lines"] = [{"reason_code": "OVERCHARGE_DIFFERENCE", "amount_brl": difference,
                           "entity_id": order_id}]
        parts["causes"] = ["CAPTURED_TOTAL_ABOVE_ITEMS_AND_FREIGHT"]
        parts["parties"] = list(PLATFORM)
        parts["actions"] = ["REFUND_OVERCHARGE_DIFFERENCE"]

    elif issue == "valid_split_payment":
        parts.update(status="no_action", causes=["VALID_SPLIT_PAYMENT"])

    elif issue in ("late_delivery_seller", "late_delivery_logistics", "unsupported_claim"):
        shipment = d["get_shipment"]
        entities["shipment_ids"] = [shipment["shipment_id"]]
        if _delivery_conflict(d):
            source = _trusted_source(d)
            if source is None:
                return None
            parts["conflicts"] = [{"field": "delivery_date", "sources": ["order", "shipment"],
                                   "selected_source": source,
                                   "resolution_code": "DATA_SOURCES_POLICY_" + source.upper()}]
            parts["cited"].append("get_policy:data_sources")
            parts["decisions"].append(("get_policy:data_sources",
                                       "DELIVERY_DATE_FROM_" + source.upper()))
            parts["confidence"] = CONFIDENCE_INDIRECT
        if issue == "unsupported_claim":
            parts.update(status="no_action", confidence=CONFIDENCE_INDIRECT,
                         causes=["DELIVERED_BY_ESTIMATED_DATE"])
        elif "responsibility" not in policy:
            return None
        else:
            freight = _money(sum(i["freight_value"] for i in items))
            parts["lines"] = [{"reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                               "amount_brl": freight, "entity_id": order_id}]
            parts["actions"] = ["REFUND_FREIGHT"]
            if issue == "late_delivery_seller":
                sellers = _seller_ids(items)
                entities["seller_ids"] = sellers
                parts["parties"] = [{"party_type": "seller", "party_id": s} for s in sellers]
                parts["causes"] = ["SELLER_HANDED_OVER_AFTER_SHIPPING_LIMIT",
                                   "DELIVERED_AFTER_ESTIMATED_DATE"]
                parts["decisions"].append((policy_key, "RESPONSIBILITY_SELLER"))
            else:
                parts["parties"] = [{"party_type": "logistics_provider",
                                     "party_id": shipment["carrier_id"]}]
                parts["causes"] = ["CARRIER_DELIVERED_AFTER_ESTIMATED_DATE"]
                parts["decisions"].append((policy_key, "RESPONSIBILITY_LOGISTICS"))

    else:  # refund_pending, refund_failed
        wanted = "failed" if issue == "refund_failed" else "pending"
        refunds = [r for r in d["get_refunds"]["refunds"] if r["status"] == wanted]
        entities["payment_references"] = list(
            dict.fromkeys(r["payment_reference"] for r in refunds))
        if issue == "refund_pending":
            parts.update(status="no_action", causes=["REFUND_PROCESSING_WITHIN_SLA"],
                         actions=["INFORM_CUSTOMER_EXPECTED_REFUND_DATE"])
        else:
            parts["lines"] = [{"reason_code": "REISSUE_FAILED_REFUND",
                               "amount_brl": _money(r["amount"]), "entity_id": r["refund_id"]}
                              for r in refunds]
            parts["causes"] = list(dict.fromkeys(
                "REFUND_FAILED_" + _code(r.get("failure_reason") or "unknown") for r in refunds))
            parts["parties"] = [{"party_type": "payment_provider", "party_id": None}]
            parts["actions"] = ["REISSUE_REFUND"]
    return parts


def build_output(case_id: str, issue: str, parts: dict[str, Any],
                 refs: list[str]) -> dict[str, Any]:
    lines = parts["lines"]
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {"primary_issue": issue, "case_status": parts["status"],
                       "confidence": parts["confidence"]},
        "affected_entities": parts["entities"],
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": code, "rank": rank}
                              for rank, code in enumerate(parts["causes"], 1)],
            "responsible_parties": parts["parties"],
        },
        "evidence_refs": refs,
        "data_conflicts": parts["conflicts"],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": _money(sum(line["amount_brl"] for line in lines)),
            "refund_lines": lines,
        },
        "resolution_actions": parts["actions"],
    }


# --- verifier --------------------------------------------------------------------------
def _known_entities(d: dict[str, Any]) -> dict[str, set[str]]:
    """Entity ids present in found evidence of this case."""
    known: dict[str, set[str]] = defaultdict(set)
    for key, data in d.items():
        if key.startswith("get_policy") or not data.get("found", True):
            continue
        if "order_id" in data:
            known["order_ids"].add(data["order_id"])
        for item in data.get("items", []):
            known["item_ids"].add(item["item_id"])
            known["seller_ids"].add(item["seller_id"])
        for payment in data.get("payments", []):
            known["payment_references"].add(payment["payment_reference"])
        for refund in data.get("refunds", []):
            known["payment_references"].add(refund["payment_reference"])
        if "shipment_id" in data:
            known["shipment_ids"].add(data["shipment_id"])
        if "seller_id" in data:
            known["seller_ids"].add(data["seller_id"])
    return known


def verify(output: dict[str, Any], issue: str, run: CaseRun) -> str | None:
    """Invariants checked before finalize; the first failed check, or None when all pass."""
    try:
        run.trace.contracts.validate_output(output, f"verifier {run.cid}")
    except ContractError:
        return "SCHEMA"
    refs = output["evidence_refs"]
    if any(ref not in run.domains for ref in refs):  # received (and consumed) in this case
        return "EVIDENCE_OWNERSHIP"
    if issue in REQUIRED_DOMAINS and not REQUIRED_DOMAINS[issue] <= {run.domains[r] for r in refs}:
        return "REQUIRED_EVIDENCE"
    money = output["financial_resolution"]
    lines, total = money["refund_lines"], money["recommended_refund_brl"]
    if (any(line["amount_brl"] < 0 for line in lines)
            or abs(_money(sum(line["amount_brl"] for line in lines)) - total) > MONEY_EPS):
        return "REFUND_TOTAL"
    assessment = output["assessment"]
    status, confidence = assessment["case_status"], assessment["confidence"]
    if status == "no_action" and (total > 0 or lines):
        return "NO_ACTION_WITH_REFUND"
    if status == "action_required" and not output["resolution_actions"]:
        return "ACTION_MISSING"
    if issue == "insufficient_evidence" and (
            status != "needs_investigation" or total > 0
            or confidence > INSUFFICIENT_MAX_CONFIDENCE):
        return "INSUFFICIENT_EVIDENCE_SHAPE"
    known = _known_entities(run.data)
    if any(not set(ids) <= known[name] for name, ids in output["affected_entities"].items()):
        return "ENTITY_SCOPE"
    sellers = set(output["affected_entities"]["seller_ids"])
    carrier = run.data.get("get_shipment", {}).get("carrier_id")
    for party in output["root_cause_analysis"]["responsible_parties"]:
        if party["party_type"] == "seller" and party["party_id"] not in sellers:
            return "SELLER_RESPONSIBILITY"
        if party["party_type"] == "logistics_provider" and party["party_id"] != carrier:
            return "LOGISTICS_RESPONSIBILITY"
    if not 0 <= confidence <= 1:
        return "CONFIDENCE_RANGE"
    return None


# --- one case: agents, rounds, trace ---------------------------------------------------
class CaseRun:
    """State of one solve_case call: evidence never outlives the case."""

    def __init__(self, case: dict[str, Any], gateway: ResilientGateway,
                 trace: TraceWriter) -> None:
        self.cid = case["case_id"]
        self.gateway = gateway
        self.trace = trace
        self.data: dict[str, Any] = {}  # source key -> evidence data
        self.refs: dict[str, str] = {}  # source key -> evidence_ref
        self.domains: dict[str, str] = {}  # evidence_ref -> domain

    def emit(self, event_type: str, actor: str, **fields: Any) -> None:
        self.trace.emit(case_id=self.cid, event_type=event_type, actor=actor, **fields)

    def assign(self, agent: str, code: str, **attributes: str | int) -> None:
        self.emit("task_assigned", COORDINATOR, target=agent, decision_code=code,
                  attributes=attributes or None)

    def handoff(self, agent: str, code: str) -> None:
        self.emit("handoff", agent, target=COORDINATOR, decision_code=code)

    async def fetch(self, agent: str, key: str, order_id: str) -> tuple[str, str] | None:
        """One MCP call by ``agent``, consumed at once. Returns (reason, message) on failure."""
        tool, _, argument = key.partition(":")
        arguments = {ARGUMENT_NAME.get(tool, "order_id"): argument or order_id}
        outcome = await self.gateway.try_call(tool, case_id=self.cid, **arguments)
        if not outcome.ok:
            return f"TOOL_{tool}_{outcome.error_kind}".upper(), outcome.message or ""
        evidence = outcome.evidence
        ref = evidence["evidence_ref"]
        self.data[key], self.refs[key] = evidence["data"], ref
        self.domains[ref] = evidence["domain"]
        self.emit("tool_result_consumed", agent, tool_name=tool, evidence_refs=[ref])
        return None

    async def agent_task(self, agent: str, keys: list[str],
                         order_id: str) -> tuple[str, str] | None:
        results = await asyncio.gather(*(self.fetch(agent, key, order_id) for key in keys))
        failures = [failure for failure in results if failure]
        if failures:
            code = "SOURCE_UNAVAILABLE"
        elif all(self.data[key].get("found", True) for key in keys):
            code = FOUND_PREFIX[agent] + "_FOUND"
        else:
            code = FOUND_PREFIX[agent] + "_NOT_FOUND"
        self.handoff(agent, code)
        return failures[0] if failures else None

    async def run_round(self, keys: list[str], order_id: str, family: str,
                        round_no: int) -> tuple[str, str] | None:
        """Coordinator assigns the missing sources to their owners; agents work in parallel."""
        by_agent: dict[str, list[str]] = defaultdict(list)
        for key in keys:
            by_agent[AGENT_OF_TOOL[key.partition(":")[0]]].append(key)
        for agent in by_agent:
            self.assign(agent, TASK_CODE[agent], claim_family=family, round=round_no)
        results = await asyncio.gather(
            *(self.agent_task(agent, agent_keys, order_id)
              for agent, agent_keys in by_agent.items()))
        return next((failure for failure in results if failure), None)

    def apply_policy(self, issue: str) -> dict[str, Any] | None:
        _, rule = POLICY_RULE[issue]
        self.assign(POLICY, "APPLY_" + rule.upper(), primary_issue=issue)
        parts = resolve(issue, self.data)
        if parts is None:
            self.handoff(POLICY, "RULE_NOT_APPLICABLE")
            return None
        for key, code in parts["decisions"]:
            self.emit("policy_decided", POLICY, decision_code=code, evidence_refs=[self.refs[key]])
        self.handoff(POLICY, "RULE_APPLIED")
        return parts

    def finish(self, output: dict[str, Any], issue: str, code: str) -> dict[str, Any]:
        self.assign(VERIFIER, "VERIFY_OUTPUT")
        failed = verify(output, issue, self)
        if failed:  # downgrade, never patch the answer
            print(f"DOWNGRADED {self.cid}: verifier check {failed}", file=sys.stderr)
            refs = [ref for ref in output.get("evidence_refs", []) if ref in self.domains]
            output = insufficient_evidence_output(self.cid, reason="VERIFY_" + failed,
                                                  evidence_refs=refs)
            code = "DOWNGRADED_" + failed
        self.emit("verification_completed", VERIFIER, decision_code=code[:80],
                  evidence_refs=output["evidence_refs"][:20],
                  attributes={"primary_issue": output["assessment"]["primary_issue"]})
        return output

    def degrade(self, reason: str, message: str = "") -> dict[str, Any]:
        """No conclusion possible: insufficient_evidence with the evidence really received."""
        print(f"DEGRADED {self.cid}: {reason} {message}".rstrip(), file=sys.stderr)
        output = insufficient_evidence_output(self.cid, reason=reason,
                                              evidence_refs=list(self.domains))
        return self.finish(output, "insufficient_evidence", "DEGRADED_" + reason)


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Coordinator: claim family -> evidence rounds -> primary_issue -> policy -> verifier."""
    run = CaseRun(case, gateway, trace)
    family = classify_claim(case["customer_message"])
    order_ids = case.get("referenced_order_ids") or []
    if not order_ids:
        return run.degrade("NO_ORDER_REFERENCE")
    order_id = order_ids[0]

    rounds = 0
    while True:
        issue, missing = decide(family, run.data, case["received_at"])
        if not missing:
            break
        rounds += 1
        if rounds > MAX_ROUNDS:  # bounded: decide only asks for sources not received yet
            return run.degrade("ROUND_LIMIT")
        failure = await run.run_round(missing, order_id, family, rounds)
        if failure:
            return run.degrade(*failure)

    if issue is None:
        return run.degrade("NO_RULE_MATCHED")
    if issue == "insufficient_evidence":
        order_absent = not run.data["get_order"].get("found", True)
        absent = ["get_order"] if order_absent else [
            key for key, data in run.data.items() if not data.get("found", True)]
        output = insufficient_evidence_output(
            run.cid, reason="ORDER_NOT_FOUND" if order_absent else "SOURCE_NOT_FOUND",
            evidence_refs=[run.refs[key] for key in absent])
        return run.finish(output, issue, "PASS")
    parts = run.apply_policy(issue)
    if parts is None:
        return run.degrade("POLICY_RULE_MISSING")
    refs = list(dict.fromkeys(run.refs[key] for key in parts["cited"]))
    return run.finish(build_output(run.cid, issue, parts, refs), issue, "PASS")
