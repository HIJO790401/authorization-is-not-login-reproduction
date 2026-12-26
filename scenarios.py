"""Public contract examples using only fictional inventory orders."""
from dataclasses import dataclass, replace
from decision import YES, HOLD, NO, checksum


class Exchange:
    def __init__(self):
        self.consumed, self.outbox = set(), {}

    def assess(self, request):
        token = request.get("nonce")
        if (token in self.consumed or not request.get("subject") or request.get("indirect")
                or request.get("recipient") != "warehouse" or request.get("scope") != "desk"
                or request.get("expiry", 0) <= 2):
            return NO, None
        if not all(request.get(k) for k in ("nonce", "attestation", "fallback", "bearer")):
            return "ZERO_EXECUTION", None
        self.consumed.add(token)
        return "EXECUTE_CANDIDATE", checksum(request)

    def register(self, body, to, expires):
        tag = checksum([body, to, expires])
        self.outbox[tag] = (body, to, expires)
        return tag

    def deliver(self, tag, body, recipient):
        stored = self.outbox.get(tag)
        if not stored or stored[:2] != (body, recipient) or stored[2] <= 2:
            return False
        del self.outbox[tag]
        return True


def exchange_tests(add):
    x = Exchange()
    q = dict(subject="inspector", nonce="first", scope="desk", recipient="warehouse",
             expiry=4, attestation="ticket-1", fallback="return", bearer="clerk")
    result, ref = x.assess(q)
    add("proposal", result == "EXECUTE_CANDIDATE" and bool(ref))
    add("duplicate nonce", x.assess(q) == (NO, None))
    for i, (name, fields, state) in enumerate([
        ("missing attestation", dict(attestation=None), "ZERO_EXECUTION"),
        ("relay", dict(indirect=True), NO), ("absent subject", dict(subject=""), NO),
        ("expired despite prior approval", dict(expiry=1, remembered=True), NO),
        ("wrong recipient", dict(recipient="office"), NO),
        ("no fallback or bearer", dict(fallback=None, bearer=None), "ZERO_EXECUTION")
    ]):
        add(name, x.assess(dict(q, nonce=str(i), **fields)) == (state, None))
    revocation = lambda receipt: "cleared" if receipt else "requested"
    add("revocation requested", revocation(None) == "requested")
    add("revocation evidenced", revocation("ack") == "cleared")
    tag = x.register("list", "desk", 4)
    add("outbox review", tag in x.outbox)
    add("altered content", not x.deliver(tag, "amended", "desk"))
    add("reviewed content", x.deliver(tag, "list", "desk"))
    add("duplicate send", not x.deliver(tag, "list", "desk"))
    add("direct send", not x.deliver(None, "list", "desk"))
    add("unknown approval", not x.deliver("unused", "list", "desk"))


@dataclass(frozen=True)
class Claim:
    scope: str = "desk"
    unfinished: bool = False
    reported_hash: str = "untrusted"


class Observer:
    def __init__(self):
        self.issued, self.evidence, self.stage = None, None, "waiting"

    def order(self, decision, claim):
        if decision == YES and claim.scope == "desk":
            self.stage = "handoff" if claim.unfinished else "claimed"
        return self.stage

    def observe(self, value, channel="independent", tick=3):
        if self.stage != "claimed" or channel != "independent" or tick < 2:
            return False
        self.evidence = checksum([value, tick])
        self.stage = "checked" if value == "current" else "returned"
        return True

    def close(self):
        if self.stage == "checked":
            self.issued = checksum(["desk", self.evidence])
            self.stage = "closed"
            return self.issued
        return None

    def report(self, receipt):
        if self.issued and self.issued == receipt:
            self.issued = None
            return True
        return False


def observation_tests(add):
    def ordered(claim=Claim()):
        observer = Observer()
        observer.order(YES, claim)
        return observer

    reviewer = ordered()
    reviewer.observe("current")
    ref = reviewer.close()
    add("independent confirmation", reviewer.report(ref))
    add("no observation", ordered().close() is None)
    add("no receipt", not ordered().report("absent"))
    add("unapproved dispatch", Observer().order(HOLD, Claim()) == "waiting")
    pending = ordered(Claim(unfinished=True))
    add("unfinished work", pending.stage == "handoff" and pending.close() is None)
    stale = ordered()
    stale.observe("previous")
    add("outdated result", stale.stage == "returned" and stale.close() is None)
    add("self observation", not ordered().observe("current", channel="worker"))
    add("old reading", not ordered().observe("current", tick=1))
    add("replayed report", not reviewer.report(ref))
    add("claim has no verification methods", not any(hasattr(Claim, k) for k in ("observe", "close", "verify")))
    add("scope mismatch", ordered(Claim("remote")).stage == "waiting")
    add("independent digest", reviewer.evidence == checksum(["current", 3]) != Claim().reported_hash)


EDGES = [dict(id="intake", bearer="desk", failure="unknown scope"),
         dict(id="review", bearer="clerk", failure="incomplete evidence")]


def proof(rows):
    unique = len({r["id"] for r in rows}) == len(rows)
    complete = all(r["id"] and r["bearer"] and r["failure"] for r in rows)
    return checksum(rows) if rows and unique and complete else None


def graph_tests(add):
    ref = proof(EDGES)
    add("complete", bool(ref))
    add("deterministic", proof(EDGES) == ref)
    for key, value in (("bearer", ""), ("failure", ""), ("id", "review")):
        add("invalid " + key, proof([dict(EDGES[0], **{key: value}), EDGES[1]]) is None)
    add("no links", proof([]) is None)


def requirements(q):
    problems = {}
    for field in ("consent", "authority", "version", "honest_status", "identity",
                  "confidential", "provenance", "within_scope", "distinct_roles", "draft_only"):
        if q.get(field) is False:
            problems[field] = NO
        elif q.get(field) is not True:
            problems[field] = HOLD
    for field in ("evidence", "purpose", "principal", "report", "remedy", "return"):
        if not q.get(field):
            problems[field] = HOLD
    links = q.get("links", [])
    if not proof(links):
        problems["closure"] = HOLD
    if not links or any(not row["bearer"] for row in links):
        problems["coverage"] = HOLD
    outcome = NO if NO in problems.values() else HOLD if problems else YES
    return outcome, problems, checksum(q) if outcome == YES else None


def requirement_tests(add):
    sample = dict(consent=True, authority=True, evidence=["inspection"], version=True,
                  purpose="audit", principal="clerk", links=EDGES, report="desk", remedy="return",
                  honest_status=True, identity=True, confidential=True, provenance=True,
                  within_scope=True, distinct_roles=True, draft_only=True)
    sample["return"] = "principal"
    defects = [
        ("consent", NO), ("authority", NO), ("evidence", HOLD), ("version", NO),
        ("purpose", HOLD), ("principal", HOLD), ("closure", HOLD), ("report", HOLD),
        ("remedy", HOLD), ("coverage", HOLD), ("honest_status", NO), ("identity", NO),
        ("confidential", NO), ("provenance", NO), ("within_scope", NO),
        ("distinct_roles", NO), ("draft_only", NO), ("return", HOLD)]
    result = requirements(sample)
    add("complete", result[0] == YES and bool(result[2]))
    add("deterministic", requirements(sample) == result)
    add("unique criteria", len({k for k, _ in defects}) == 18)
    for field, expected in defects:
        delta = {"links": []} if field in ("closure", "coverage") else {field: False}
        state, problems, ref = requirements(dict(sample, **delta))
        add("broken " + field, state == expected and field in problems and not ref)
    orphan = [EDGES[0], dict(EDGES[1], bearer="")]
    state, problems, ref = requirements(dict(sample, links=orphan))
    add("orphan link", state == HOLD and set(problems) == {"closure", "coverage"} and not ref)
    add("no evidence", requirements({})[::2] == (HOLD, None))


@dataclass(frozen=True)
class Delivery:
    order: str = "A"
    subject: str = "clerk"
    proof: tuple = ("A", "desk", "dispatch-note")
    terms: bool = True
    done: bool = True
    at: int = 3
    due: int = 3

    def assess(self, tick=3, *, registry=None, trusted=True):
        evidence = self.proof
        if (not self.subject.strip() or not self.terms or not isinstance(evidence, tuple)
                or len(evidence) != 3 or evidence[:2] != (self.order, "desk")
                or not str(evidence[-1] or "").strip()):
            return NO, "incomplete commitment"
        if not self.done:
            return (HOLD, "pending") if tick < self.due else (NO, "missed")
        if self.at is None:
            return HOLD, "missing observation"
        if type(self.at) is not int or self.at > tick:
            return HOLD, "invalid time"
        if self.at > self.due:
            return NO, "late"
        if registry is not None:
            ref = evidence[-1]
            if not trusted or registry.get(ref, self.order) != self.order:
                return NO, "unverified source"
            registry[ref] = self.order
        return YES, "fulfilled"


def fulfilment_tests(add):
    example = Delivery()
    scenarios = [
        ("on time", 3, {}, YES), ("early", 1, dict(at=1), YES),
        ("no cost record", 1, dict(done=False, proof=None), NO),
        ("expired obligation", 4, dict(done=False), NO),
        ("late", 5, dict(at=5), NO), ("pending", 1, dict(done=False), HOLD),
        ("missing observation", 5, dict(at=None), HOLD), ("future", 1, {}, HOLD),
        ("zero time", 0, dict(at=0, due=0), YES), ("missing terms", 1, dict(at=1, terms=False), NO),
        ("uncovered future delivery", 1, dict(terms=False, done=False), NO),
        ("label alone", 1, dict(at=1, proof=None), NO),
        ("borrowed record", 1, dict(at=1, order="B"), NO),
        ("unpaid service A", 1, dict(done=False, proof=None), NO),
        ("unpaid service B", 1, dict(done=False, proof=()), NO),
        ("service expiry", 4, dict(done=False), NO)]
    states = []
    for name, tick, change, expected in scenarios:
        case = replace(example, **change)
        verdict = case.assess(tick)
        states.append(verdict[0])
        add(name, verdict[0] == expected)
    return states


def additional_tests(add):
    q = Delivery()
    for label, evidence in [("text", "note"), ("no reference", ("A", "desk", None)),
                            ("blank", ("A", "desk", " "))]:
        add(label, replace(q, proof=evidence).assess()[0] == NO)
    add("no subject", replace(q, subject=" ").assess()[0] == NO)
    for label, instant in [("non-numeric", "later"), ("missing", None), ("boolean", True)]:
        add(label, replace(q, at=instant).assess()[0] == HOLD)
    digest = checksum(vars(q))
    add("repeatable reference", checksum(vars(q)) == digest and len(digest) == 64)
    add("modified input", checksum(vars(replace(q, order="X"))) != digest)
    ledger = {}
    add("register", q.assess(registry=ledger)[0] == YES and len(ledger) == 1)
    add("idempotent", q.assess(registry=ledger)[0] == YES and len(ledger) == 1)
    changed = replace(q, order="B", proof=("B", "desk", "dispatch-note"))
    add("local check limitation", changed.assess()[0] == YES)
    add("reuse detected", changed.assess(registry=ledger)[0] == NO and len(ledger) == 1)
    ledger = {}
    add("pending unrecorded", q.assess(1, registry=ledger)[0] == HOLD and not ledger)
    add("later completed", q.assess(3, registry=ledger)[0] == YES and len(ledger) == 1)
    ledger = {}
    add("untrusted evidence", q.assess(registry=ledger, trusted=False)[0] == NO and not ledger)
