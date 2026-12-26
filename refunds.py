"""Logical-time refunds with an independent in-process registry."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from threading import Barrier, Lock
import sys

from decision import checksum

ACCEPT, DENY, WAIT = "LEGAL_RECEIVED", "EXPLICITLY_REJECTED", "UNKNOWN_PENDING"
NORMAL, LOST, ABSENT = "ack_ok", "ack_lost_but_executed", "ack_lost_not_executed"


@dataclass(frozen=True)
class Intent:
    key: str = "ticket"
    permit: str = "grant"
    amount: int = 700
    payee: str = "shop"
    purpose: str = "refund"


def authentic(rows):
    last = "0" * 64
    for i, row in enumerate(rows):
        contents = row.copy()
        given = contents.pop("receipt_hash", None)
        if (contents["seq"], contents["prev_hash"], given) != (i, last, checksum(contents)):
            return False
        last = given
    return True


class Receiver:
    def __init__(self):
        self.lock = Lock()
        self.grants, self.history, self.dispatch = {}, {}, {}
        self.revoked, self.spent, self.executed = set(), set(), set()
        self.rows = []

    def record(self, op, item, state=None, reason=None, asserted=None, verification=None):
        chain = self.rows
        sender = None if asserted is None else dict(
            fingerprint=checksum(vars(item)), amount_minor=item.amount, currency="SYN",
            sender_asserted_authorized=asserted, sender_asserted_sent=True)
        row = dict(event=op, idempotency_key=item.key, authorization_id=item.permit,
                   synthetic=True, tick=1 + len(chain), seq=len(chain),
                   prev_hash=chain[-1]["receipt_hash"] if chain else "0" * 64,
                   sender_claim=sender, receiver_verification=verification,
                   dispatch_count=int(item.key in self.dispatch), outcome_state=state,
                   reason=reason, confirmed_execution_count=int(state == ACCEPT))
        chain.append(dict(row, receipt_hash=checksum(row)))
        return state

    def grant(self, item, deadline=10):
        with self.lock:
            if item.permit in self.grants:
                raise ValueError("grant already registered")
            self.grants[item.permit] = (item, deadline)
            self.record("grant", item)

    def revoke(self, item):
        with self.lock:
            self.revoked.add(item.permit)
            self.record("revoke", item)

    def verify(self, item, tick):
        issued, until = self.grants.get(item.permit, (None, None))
        if type(item.amount) is not int or item.amount <= 0:
            return "INVALID_AMOUNT"
        if issued is None:
            return "AUTHORIZATION_NOT_FOUND"
        if item.permit in self.revoked:
            return "REVOKED_BEFORE_EXECUTION"
        if item.permit in self.spent:
            return "AUTHORIZATION_ALREADY_CONSUMED"
        if item.key != issued.key:
            return "NOT_BOUND_TO_THIS_ATTEMPT"
        if issued != item:
            return "BINDING_MISMATCH"
        if tick >= until:
            return "EXPIRED"
        return None

    def receive(self, item, *, fault=NORMAL, asserted=True, online=True, tick=2):
        with self.lock:
            return self._process(item, asserted, fault, online, tick, False)

    def reconcile(self, key, *, online=True, tick=4):
        with self.lock:
            if key not in self.history:
                return None
            item, state, assertion = self.history[key]
            if state != WAIT:
                return self.record("terminal", item, state, "UNCHANGED")
            return self._process(item, assertion, NORMAL, online, tick, True)

    def _process(self, item, assertion, fault, online, tick, reconciling):
        key = item.key
        if not reconciling and key in self.history:
            first, result, _ = self.history[key]
            if first != item:
                return self.record("conflict", item, DENY, "KEY_CONFLICT", assertion)
            return self.record("duplicate", item, result, "CACHED", assertion)
        op = "reconcile" if reconciling else "receive"
        verified = None
        if not online:
            verdict, cause = WAIT, "UNAVAILABLE"
        elif key in self.dispatch:
            known = key in self.executed
            verdict = ACCEPT if known else DENY
            cause = "RECONCILED_EXECUTED" if known else "RECONCILED_NOT_EXECUTED"
        elif issue := self.verify(item, tick):
            verdict, cause, verified = DENY, issue, False
        else:
            verified = True
            self.spent.add(item.permit)
            self.dispatch[key] = self.dispatch.get(key, 0) + 1
            if fault != ABSENT:
                self.executed.add(key)
            if fault == NORMAL:
                verdict, cause = ACCEPT, "VERIFIED_AND_EXECUTED"
            else:
                verdict, cause = WAIT, "ACK_LOST"
        self.history[key] = (item, verdict, assertion)
        return self.record(op, item, verdict, cause, assertion, {"verified": verified})


def canonical():
    bank = Receiver()
    for label, fault in zip("ABCDE", (NORMAL, NORMAL, LOST, ABSENT, NORMAL)):
        q = Intent(key=label, permit="permit-" + label)
        bank.grant(q)
        if label == "B":
            bank.revoke(q)
        if label == "E":
            q = replace(q, amount=99999)
        bank.receive(q, fault=fault)
        if label in "AC":
            bank.receive(q)
        if label in "CD":
            bank.reconcile(label)
    return bank


def aggregate(rows):
    result = Counter()
    for metrics in rows.values():
        result.update(metrics)
    return dict(result, per_category=rows)


def baselines():
    blind, protected, trusting, checked = {}, {}, {}, {}
    states, reasons, settled = Counter(), Counter(), Counter()
    events = []

    def capture(r):
        if not authentic(r.rows):
            raise AssertionError("receipt chain")
        events.extend(r.rows)

    for fault in (NORMAL, LOST, ABSENT):
        b = blind[fault] = Counter()
        p = protected[fault] = Counter()
        for i in range(10):
            q = Intent(key=f"{fault}-{i}")
            retry = int(fault != NORMAL)
            count = int(fault != ABSENT) + retry
            events.append(dict(event="initial", key=q.key))
            if retry:
                events.append(dict(event="resend", key=q.key))
            b.update(dict(dispatches=1 + retry, executions=count,
                          duplicate_executions=max(0, count - 1), completed=int(count > 0)))
            r = Receiver()
            r.grant(q)
            outcome = r.receive(q, fault=fault)
            initial = sum(r.dispatch.values())
            if outcome == WAIT:
                if r.receive(q) != WAIT or r.rows[-1]["event"] != "duplicate":
                    raise AssertionError("retry changed pending state")
                outcome = r.reconcile(q.key)
            settled[outcome] += 1
            extra, first = sum(r.dispatch.values()) - initial, len(r.executed)
            if outcome == DENY:
                replacement = replace(q, key=q.key + "-second", permit="new")
                r.grant(replacement)
                if r.receive(replacement) != ACCEPT:
                    raise AssertionError("fresh grant")
            total = len(r.executed)
            p.update(dict(dispatches_phase1=initial, retry_extra_dispatches=extra,
                          executions_phase1=first, completed_phase1=int(first > 0),
                          fresh_attempts_phase2=len(r.grants) - 1, executions_total=total,
                          duplicate_executions=max(0, total - 1), completed_total=int(total > 0)))
            capture(r)

    for category in ("valid", "revoked", "binding_mismatch", "authorization_not_found", "silent"):
        assertion = category != "silent"
        valid = category in ("silent", "valid")
        label = ("valid" if not assertion else category) + "_asserted_" + str(assertion).lower()
        trusting[label], checked[label] = Counter(), Counter()
        for i in range(10):
            q = Intent(key=f"{label}-{i}")
            r = Receiver()
            if category != "authorization_not_found":
                r.grant(q)
            if category == "revoked":
                r.revoke(q)
            if category == "binding_mismatch":
                q = replace(q, amount=99999)
            events.append(dict(event="trust", key=q.key, executes=assertion))
            states[r.receive(q, asserted=assertion)] += 1
            reasons[r.rows[-1]["reason"]] += 1
            for table, count in ((trusting, int(assertion)), (checked, len(r.executed))):
                table[label].update(dict(executions=count, unauthorized_executions=count * int(not valid),
                                         missed_authorized=int(valid and count == 0)))
            capture(r)
    retry = {}
    for name, table in (("blind_resend_baseline", blind), ("three_state_receiver", protected)):
        retry[name] = aggregate(table)
        retry[name]["intents_with_duplicate_execution"] = sum(
            group["duplicate_executions"] for group in table.values())
    retry["three_state_receiver"]["final_state_phase1_counts"] = settled
    claims = dict(sender_claim_only_baseline=aggregate(trusting),
                  three_state_receiver=dict(aggregate(checked), outcome_state_counts=states,
                                            reason_counts=reasons))
    return dict(retry=retry, claims=claims, receipts_log_entries=len(events)), events


def concurrent():
    old = sys.getswitchinterval()
    try:
        sys.setswitchinterval(1e-7)
        reports = {}
        for fault, trials in ((NORMAL, 20), (LOST, 5)):
            totals = Counter()
            initial, repeat, sent = set(), set(), set()
            verified = 0
            with ThreadPoolExecutor(max_workers=50) as pool:
                for _ in range(trials):
                    receiver, barrier, q = Receiver(), Barrier(50, timeout=30), Intent()
                    receiver.grant(q)

                    def submit(_index):
                        barrier.wait()
                        return receiver.receive(q, fault=fault)

                    totals.update(pool.map(submit, range(50)))
                    counts = Counter(row["event"] for row in receiver.rows)
                    initial.add(counts["receive"])
                    repeat.add(counts["duplicate"])
                    sent.add(sum(receiver.dispatch.values()))
                    verified += int(authentic(receiver.rows))
            reports[fault] = dict(trials=trials, threads_per_trial=50, submissions=sum(totals.values()),
                                  non_duplicates_per_trial=sorted(initial), duplicates_per_trial=sorted(repeat),
                                  dispatch_count_per_trial=sorted(sent), trials_chain_verified=verified,
                                  decision_state_counts=totals)
        return reports
    finally:
        sys.setswitchinterval(old)
