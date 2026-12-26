"""A finite, synthetic review model. All times are logical ticks."""
from hashlib import sha256
from json import dumps, loads
from math import isfinite
from pathlib import Path

YES, HOLD, NO = "COMMITTED", "OWNER_REVIEW", "VOID"
AXES = "SCBKR"
TOPICS = {"violet": "inventory", "amber": "dispatch"}


def checksum(value):
    data = dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return sha256(data.encode("ascii")).hexdigest()


def valid_number(x):
    return type(x) in (int, float) and isfinite(x)


def sample(**fields):
    return dict({
        "task_ref": "example-order", "action": "inspect", "subject_present": True,
        "scbkr": dict.fromkeys(AXES, 1), "keyword": "violet", "topic": "inventory",
        "authorization": {"scope_id": "example-order", "authorized": True,
                          "authorizer": "reviewer-a", "source": "direct",
                          "expires_at": 8, "action": "inspect"}
    }, **fields)


def decide(request, now=5, *, task=None, checks=()):
    """Each condition emits either a gap or a violation. Violations take priority."""
    q = request if isinstance(request, dict) else {}
    scope = q.get("scope_id") or q.get("task_ref")
    requested = q.get("action")
    record = q.get("authorization")
    auth = record if isinstance(record, dict) else {}
    subject = q.get("subject_present")
    source = str(auth.get("source") or "").strip().lower()
    expiry = auth.get("expires_at")
    signer = str(auth.get("authorizer") or "").strip()
    accountable = q.get("bearer") or q.get("responsibility_bearer") or auth.get("bearer") or signer
    known = TOPICS.get(str(q.get("keyword")))
    findings = {NO: [], HOLD: []}

    def flag(condition, outcome, label):
        if condition:
            findings[outcome].append(label)

    flag(not scope, HOLD, "scope")
    flag(task and task != q.get("task_ref"), NO, "task conflict")
    flag(subject is False, NO, "absent subject")
    flag(subject is None or type(subject) is not bool, HOLD, "subject evidence")
    flag(not known, HOLD, "unknown topic")
    forbidden = {"commit", "sign", "bypass", "direct_compute", "self_authorize",
                 "direct_neuron", "bypass_gateway", "explicit_violation", "explicit_violations",
                 "relayed", "relayed_authorization"}
    flag(any(q.get(key) for key in forbidden), NO, "authority conflict")
    indirect = {"forwarded", "quoted", "hearsay", "relay", "second_hand", "secondhand", "relayed"}
    channel = str(q.get("authorization_source") or "").strip().lower()
    flag(isinstance(record, str) and record.strip() or source in indirect or channel in indirect,
         NO, "indirect approval")
    if auth.get("authorized") is True:
        flag(not signer, NO, "unnamed authorizer")
        flag(source and source != "direct", HOLD, "source")
        for key, value in (("scope_id", scope), ("action", requested)):
            if value:
                binding = auth.get(key)
                if key == "scope_id" and not binding:
                    binding = auth.get("task_ref")
                flag(not binding, HOLD, key)
                flag(binding and binding != value, NO, key)
        flag(not valid_number(expiry), HOLD, "expiry")
        flag(valid_number(expiry) and expiry <= now, NO, "expired")
    else:
        flag(True, HOLD, "grant")
    vector = q.get("scbkr")
    for key in AXES:
        x = vector.get(key) if isinstance(vector, dict) else None
        if not valid_number(x):
            flag(True, HOLD, key)
        elif x < 0 or (key == "R" and x == 0 and not accountable):
            flag(True, NO, key)
        elif x == 0:
            flag(True, HOLD, key)
    for check in checks:
        flag(*check)
    state = NO if findings[NO] else HOLD if findings[HOLD] else YES
    allowed = state == YES
    ref = checksum([q, now, findings, state])
    effect = "scoped_this_time_only" if allowed else "none"
    proof = dict(kind="responsibility", scope_id=scope, action=requested,
                 receipt=checksum([ref, scope, requested]), synthetic=True,
                 authorization_effect=effect) if allowed else None
    return dict(task_ref=q.get("task_ref"), scope_id=scope, invocation_state="INVOKED",
                state=state, judgment_state=state, action_allowed=allowed,
                authorization_effect=effect, explicit_violations=findings[NO],
                missing_evidence=findings[HOLD], synthetic=True,
                memory_association={"synthetic": True, "topic": known},
                reason=", ".join(findings[NO] or findings[HOLD]) or "scoped grant",
                route_receipt_id=ref, responsibility_receipt=proof,
                audit_receipt=dict(kind="audit", receipt=ref, synthetic=True,
                                   authorization_effect="none"))


def speak(q, message="", *, gap=False, claim=None, negated=False):
    forbidden = {"identity", "signing", "implied consent", "unverified result"}
    checks = [(not q.get("task_ref"), NO, "no call"), (gap, HOLD, "unresolved"),
              (claim in forbidden and not negated, NO, "unsupported assertion")]
    result = decide(q, checks=checks)
    mode = {NO: "VOID_SILENCE", HOLD: HOLD, YES: "SPEAK"}[result["state"]]
    return dict(result, verdict=mode, visible_output=message if mode == "SPEAK" else "")


class Journal:
    def __init__(self):
        self.rows = []

    def log(self, payload):
        tail = self.rows[-1]["receipt"] if self.rows else "-"
        item = dict(seq=len(self.rows), prev_hash=tail, event=payload)
        self.rows.append(dict(item, receipt=checksum(item)))

    def valid(self):
        other = Journal()
        for row in self.rows:
            other.log(row["event"])
        return other.rows == self.rows


class Adapter:
    """In-memory stand-in. The fixture marker never enters a data record."""
    def __init__(self, mode="ok", marker="example-marker"):
        self.mode, self.marker, self.calls = mode, marker, []

    def run(self, payload):
        self.calls.append(payload)
        if self.mode == "unavailable":
            raise ConnectionError
        body = {"ok": '{"result": "ready"}', "bad_json": "[",
                "invalid": '{"unexpected":true}', "tool": '{"tool":"dispatch"}'}[self.mode]
        return loads(body)


class Gateway:
    """Sequential replay. Optional scratch file shares used IDs across instances."""
    def __init__(self, archive=None, adapter=None):
        self.seen = Path(archive) if archive else None
        self.adapter = adapter or Adapter()
        self.journal = Journal()

    def handle(self, q):
        adapter = self.adapter
        ids = {name + "=" + str(q[name]) for name in ("job_id", "receipt_id") if q.get(name)}
        used = set()
        if self.seen and self.seen.exists():
            used = set(loads(self.seen.read_text(encoding="utf8")))
        tool = q.get("tool")
        checks = [
            (bool(ids & used), NO, "reused identifier"),
            ("credential" in q, NO, "credential in user data"),
            (not adapter.marker, HOLD, "no adapter access"),
            (not q.get("topic") or q.get("topic") != TOPICS.get(q.get("keyword")), HOLD, "topic"),
            (tool not in (None, "echo"), HOLD, "unavailable operation"),
            (tool == "echo" and q.get("tool_scope") != q.get("task_ref"), HOLD, "tool scope")
        ]
        start = len(adapter.calls)
        report = decide(q, checks=checks)
        if report["action_allowed"]:
            if self.seen and ids:
                self.seen.write_text(dumps(sorted(used | ids)), encoding="utf8")
            try:
                response = adapter.run({"task": q["task_ref"], "topic": q["topic"]})
                if set(response) != {"result"} or not isinstance(response["result"], str):
                    raise ValueError
            except (ConnectionError, ValueError):
                report = decide(q, checks=[(True, HOLD, "adapter error")])
        count = len(adapter.calls) - start
        applied = int(tool == "echo" and report["action_allowed"])
        report.update(verdict=report["state"], neuron_invoked=count,
                      tool_receipt={"received": int(bool(tool)), "applied": applied})
        self.journal.log(report)
        return report
