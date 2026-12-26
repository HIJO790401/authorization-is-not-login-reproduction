"""Run every synthetic check and compare the measured report to the published reference."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import checks
import scenarios
import refunds
from decision import decide, sample

VERSION = "1.0.0-synthetic"
SUITES = {
    "exchange": (scenarios.exchange_tests, 16),
    "observation": (scenarios.observation_tests, 12),
    "requirements": (scenarios.requirement_tests, 23),
    "fulfilment": (scenarios.fulfilment_tests, 16),
    "additional": (scenarios.additional_tests, 16),
    "output": (checks.output_tests, 11),
    "gateway": (checks.gateway_tests, 26),
    "decision": (checks.decision_tests, 34),
    "graph": (scenarios.graph_tests, 6),
    "receiver": (checks.receiver_tests, 24),
}


def run():
    measured = dict(version=VERSION, synthetic=True, suites={})
    for name, (exercise, count) in SUITES.items():
        results = {}

        def record(label, passed):
            if label in results:
                raise AssertionError(f"duplicate test label in {name}: {label}")
            results[label] = bool(passed)

        values = exercise(record)
        failed = [key for key, ok in results.items() if not ok]
        if len(results) != count or failed:
            raise AssertionError(f"{name}: {len(results)}/{count} run, failed {failed}")
        measured["suites"][name] = dict(passed=sum(results.values()), total=count, cases=list(results))
        if name == "fulfilment":
            measured["fulfilment_outcomes"] = values
    measured["baselines"], events = refunds.baselines()
    measured["concurrent"] = refunds.concurrent()
    receiver = refunds.canonical()
    measured["canonical"] = dict(
        receipt_count=len(receiver.rows), chain_verified=refunds.authentic(receiver.rows),
        final_attempt_state_counts=Counter(item[1] for item in receiver.history.values()),
        total_dispatches=sum(receiver.dispatch.values()), total_confirmed_executions=len(receiver.executed),
        attempts=[dict(final_state=outcome, dispatch_count=receiver.dispatch.get(key, 0),
                       confirmed_execution_count=int(key in receiver.executed))
                  for key, (_, outcome, _) in receiver.history.items()])
    if not measured["canonical"]["chain_verified"]:
        raise AssertionError("example receipt chain failed verification")
    records = dict(canonical=receiver.rows, experiments=events, decisions=[
        decide(sample()), decide(sample(scbkr=None)), decide(sample(subject_present=False))])
    return measured, records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--json", action="store_true", help="show all measured figures and case names")
    options.add_argument("--receipts", action="store_true", help="show the synthetic event records")
    args = parser.parse_args()
    measured, records = run()
    reference = json.loads(Path(__file__).with_name("reference.json").read_text(encoding="utf8"))
    if measured != reference:
        print("FAIL measured report differs from reference.json", file=sys.stderr)
        print(json.dumps(measured, indent=2))
        return 1
    if args.json or args.receipts:
        print(json.dumps(records if args.receipts else measured, indent=2, sort_keys=True))
    else:
        for name, counts in measured["suites"].items():
            print(f"{name:16} {counts['passed']}/{counts['total']}")
        data = measured["baselines"]
        for table, metric, model in (("retry", "duplicate_executions", "blind_resend_baseline"),
                                     ("claims", "unauthorized_executions", "sender_claim_only_baseline")):
            entry = data[table]
            print(f"{metric}: baseline {entry[model][metric]}, receiver {entry['three_state_receiver'][metric]}")
        print("Verified concurrent trials:", sum(t["trials_chain_verified"] for t in measured["concurrent"].values()))
        print("PASS", VERSION)
    return 0


if __name__ == "__main__":
    sys.exit(main())
