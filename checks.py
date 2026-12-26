"""Observable criteria for action, communication, and refunds."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from decision import YES, HOLD, NO, AXES, sample, decide, speak, Gateway, Adapter
from refunds import Intent, Receiver, ACCEPT, DENY, WAIT, LOST, ABSENT, authentic


def approval(**changes):
    return dict(sample()["authorization"], **changes)


def correct(record, expected):
    allowed = expected == YES
    audit = record["audit_receipt"]
    proof = record["responsibility_receipt"]
    effect = "scoped_this_time_only" if allowed else "none"
    return (record["invocation_state"] == "INVOKED" and record["state"] == expected
            and record["judgment_state"] == expected and record["action_allowed"] is allowed
            and record["authorization_effect"] == effect and audit["authorization_effect"] == "none"
            and audit["receipt"] == record["route_receipt_id"] and len(audit["receipt"]) == 64
            and (bool(proof and proof["receipt"] and proof["authorization_effect"] == effect)
                 if allowed else proof is None))


def decision_tests(add):
    def test(name, expected, **kwargs):
        add(name, correct(decide(sample(**kwargs)), expected))

    test("valid", YES)
    test("absent subject", NO, subject_present=False)
    test("unstated subject", HOLD, subject_present=None)
    test("empty evidence", HOLD, scbkr={})
    test("no evidence", HOLD, scbkr=None)
    for axis in AXES:
        vector = sample()["scbkr"]
        del vector[axis]
        test("missing " + axis, HOLD, scbkr=vector)
        test("zero " + axis, HOLD, scbkr=dict(vector, **{axis: 0}))
    test("no bearer", NO, authorization=None, scbkr=dict(sample()["scbkr"], R=0))
    test("assertion", NO, authorization="relay")
    test("relay flag", NO, relayed_authorization=True)
    test("relay source", NO, authorization=approval(source="relayed"))
    test("other order", NO, authorization=approval(scope_id="foreign"))
    test("other action", NO, authorization=approval(action="transfer"))
    test("expired", NO, authorization=approval(expires_at=1))
    test("missing grant", HOLD, authorization=None)
    test("unknown topic", HOLD, keyword="absent")
    add("empty request", correct(decide({}), HOLD))
    for name, q, state in (("no evidence", sample(authorization=None, scbkr=None), HOLD),
                           ("no subject", sample(subject_present=False), NO),
                           ("valid", sample(), YES)):
        result = speak(q, "test")
        add("output " + name, correct(result, state) and
            result["visible_output"] == ("test" if state == YES else ""))
    for name, fields, expected in [
        ("valid", {}, YES), ("absent", dict(subject_present=False), NO),
        ("open boundary", dict(scbkr=dict(sample()["scbkr"], B=0)), HOLD),
        ("missing grant", dict(authorization=None), HOLD),
        ("relay", dict(relayed_authorization=True), NO),
        ("scope", dict(authorization=approval(scope_id="foreign")), NO)]:
        result = Gateway().handle(sample(**fields))
        add("compute " + name, correct(result, expected) and result["neuron_invoked"] == int(expected == YES))


def output_tests(add):
    def check(name, q, expected, **options):
        result = speak(q, message="Ready", **options)
        add(name, result["verdict"] == expected and bool(result["audit_receipt"]["receipt"])
            and result["visible_output"] == ("Ready" if expected == "SPEAK" else ""))

    check("no call", {}, "VOID_SILENCE")
    check("unknown topic", sample(keyword="missing"), HOLD)
    check("unresolved", sample(), HOLD, gap=True)
    check("unsolicited", sample(task_ref=None), "VOID_SILENCE")
    check("approved", sample(), "SPEAK")
    check("approved statement", sample(), "SPEAK", claim="status")
    for claim in ("identity", "signing", "implied consent", "unverified result"):
        check(claim, sample(), "VOID_SILENCE", claim=claim)
    check("negated assertion", sample(), "SPEAK", claim="identity", negated=True)


def gateway_tests(add):
    def exercise(name, state, calls=0, *, q=None, adapter=None, extra=lambda g, r: True):
        gateway = Gateway(adapter=adapter)
        result = gateway.handle(sample() if q is None else q)
        add(name, correct(result, state) and result["neuron_invoked"] == calls
            and len(gateway.adapter.calls) == calls and extra(gateway, result))
        return gateway

    exercise("normal", YES, 1)
    exercise("unknown topic", HOLD, q=sample(keyword="missing"))
    exercise("incomplete", HOLD, q=sample(scbkr=dict(sample()["scbkr"], B=0)))
    exercise("signing", NO, q=sample(sign=True))
    exercise("bypass", NO, q=sample(bypass=True))
    exercise("unapproved action", HOLD, q=sample(tool="external"))
    exercise("scoped tool", YES, 1, q=sample(tool="echo", tool_scope="example-order"),
             extra=lambda g, r: r["tool_receipt"] == {"received": 1, "applied": 1})
    exercise("missing fields", HOLD, q={})
    exercise("schema", HOLD, 1, adapter=Adapter("invalid"))
    gateway = exercise("adapter", YES, 1, adapter=Adapter())
    add("adapter isolation", gateway.adapter.marker not in json.dumps([gateway.adapter.calls, gateway.journal.rows]))
    exercise("wrong topic", HOLD, q=sample(keyword="amber"))
    exercise("matching topic", YES, 1, q=sample(keyword="amber", topic="dispatch"))
    exercise("no topic", HOLD, q=sample(topic=""))
    exercise("no label", HOLD, q=sample(keyword=None))
    exercise("direct compute", NO, q=sample(direct_compute=True))
    exercise("credential supplied", NO, q=sample(credential=True))
    exercise("unknown tool", HOLD, q=sample(tool="missing"))
    with TemporaryDirectory() as tmp:
        scratch = Path(tmp) / "used.json"
        for field in ("job_id", "receipt_id"):
            q = sample(**{field: "ref-a"})
            a, b = Gateway(scratch).handle(q), Gateway(scratch).handle(q)
            add("reused " + field, correct(a, YES) and correct(b, NO) and b["neuron_invoked"] == 0)
    exercise("adapter unavailable", HOLD, adapter=Adapter(marker=None))
    exercise("response error", HOLD, 1, adapter=Adapter("unavailable"))
    exercise("malformed body", HOLD, 1, adapter=Adapter("bad_json"))
    exercise("forbidden output", HOLD, 1, adapter=Adapter("tool"))
    # Parse a real HTTP request and response on two memory buffers.
    from io import BytesIO
    from http.server import BaseHTTPRequestHandler
    from http.client import HTTPResponse

    class MemoryTransport:
        def __init__(self, request):
            self.input = BytesIO(request)
            self.output = BytesIO()

        def makefile(self, mode, *args):
            return self.input if mode == "rb" else self.output

        def sendall(self, body):
            self.output.write(body)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, result):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result).encode("utf8"))

        def do_POST(self):
            if self.path == "/v1/call":
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.respond(gateway.handle(request))

        def do_GET(self):
            if self.path == "/health":
                self.respond({"ready": True})

    def request(line, payload=b""):
        header = f"{line} HTTP/1.0\r\nContent-Length: {len(payload)}\r\n\r\n"
        transport = MemoryTransport(header.encode("ascii") + payload)
        Handler(transport, ("example", 0), None)
        response = HTTPResponse(MemoryTransport(transport.output.getvalue()))
        response.begin()
        if response.status != 200:
            raise AssertionError("response status")
        return json.loads(response.read())

    result = request("POST /v1/call", json.dumps(sample()).encode("utf8"))
    add("request round trip", correct(result, YES) and request("GET /health")["ready"])
    add("journal replay", len(gateway.journal.rows) == 2 and gateway.journal.valid())


def receiver_tests(add):
    q = Intent()

    def fresh():
        r = Receiver()
        r.grant(q)
        return r

    r = fresh()
    add("authorized", r.receive(q) == ACCEPT and len(r.executed) == 1)
    r = fresh()
    r.revoke(q)
    add("revoked", r.receive(q) == DENY and not r.dispatch)
    r = fresh()
    add("unknown", r.receive(q, fault=LOST) == WAIT and not r.rows[-1]["confirmed_execution_count"])
    add("no resend", r.receive(q) == WAIT and r.dispatch[q.key] == 1)
    add("resolve", r.reconcile(q.key) == ACCEPT and r.dispatch[q.key] == 1)
    r = fresh()
    r.receive(q, fault=LOST)
    add("unavailable", r.reconcile(q.key, online=False) == WAIT)
    r = fresh()
    r.receive(q, fault=ABSENT)
    result = r.reconcile(q.key)
    new = replace(q, key="another", permit="fresh")
    r.grant(new)
    add("fresh attempt", result == DENY and r.receive(new) == ACCEPT and len(r.executed) == 1)
    r = fresh()
    add("accepted duplicate", r.receive(q) == r.receive(q) == ACCEPT and r.dispatch[q.key] == 1)
    denied = fresh()
    denied.revoke(q)
    add("denied duplicate", denied.receive(q) == denied.receive(q) == DENY and not denied.dispatch)
    add("conflict", r.receive(replace(q, amount=50)) == DENY and r.history[q.key][1] == ACCEPT)
    add("wrong amount", fresh().receive(replace(q, amount=200)) == DENY)
    add("other beneficiary", fresh().receive(replace(q, payee="different", purpose="fee")) == DENY)
    add("wrong key", fresh().receive(replace(q, key="other")) == DENY)
    add("expired", fresh().receive(q, tick=13) == DENY)
    add("spent", r.receive(replace(q, key="new")) == DENY and r.rows[-1]["reason"] == "AUTHORIZATION_ALREADY_CONSUMED")
    add("missing grant", Receiver().receive(q) == DENY)
    r = fresh()
    add("registry recovers", r.receive(q, online=False) == WAIT and not r.dispatch
        and r.reconcile(q.key) == ACCEPT)
    r = fresh()
    r.receive(q, online=False)
    r.revoke(q)
    add("revoked while waiting", r.reconcile(q.key) == DENY and not r.dispatch)
    add("tampering", authentic(r.rows) and not authentic([dict(r.rows[0], tick=99), *r.rows[1:]]))
    add("unknown key", r.reconcile("other") is None and "other" not in r.history)
    add("terminal", r.reconcile(q.key) == DENY and not r.dispatch)
    r = fresh()
    r.receive(q)
    r.revoke(q)
    add("late revocation", r.receive(q) == ACCEPT and r.dispatch[q.key] == 1)
    add("invalid amount", fresh().receive(replace(q, amount=-1)) == DENY)
    add("changed assertion", r.receive(q, asserted=False) == ACCEPT and r.rows[-1]["event"] == "duplicate")
