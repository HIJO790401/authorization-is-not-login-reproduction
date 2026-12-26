# Authorization Is Not Login

**Synthetic review edition 1.0.0**  
Hsu Wen Yao（沈耀888π／許文耀）, Silent School Studio

A successful call establishes that a request reached the gate. Only a positive judgment with a current, direct, scoped grant permits the modeled action. This independent implementation reproduces the public experiments with invented orders and logical time. It has a distinct source history and does not stand in for the paper's original cited commit.

## Reproduce

Use Python 3.12 or later, standard library only. From this directory run

```sh
python -B replay.py
python -B replay.py --json
python -B replay.py --receipts
```

The default run checks each case and compares the entire measured report with `reference.json`. A failed check, missing case, changed measurement or nonzero exit means reproduction failed. The JSON option includes the case names and all per-category counts. The receipts option prints the three example decisions, the 15-event receiver chain, and 320 experimental events. Each command reruns the tests. The replay cache uses a disposable local directory. There is no external service, real payment, account, credential or trained model.

## Decision contract

The request in `decision.sample()` supplies a subject, a task, an action, the five SCBKR evidence axes and a direct grant with expiry. Each axis must be positive. Unknown topics, missing evidence or a zero axis with a named bearer return `OWNER_REVIEW`. Explicit absence of the subject, an indirect grant, a mismatched scope or action, expired approval, or zero responsibility without a bearer return `VOID`. Violations prevail over gaps. The call still reports `INVOKED`.

| Example | Judgment | Action | Responsibility receipt |
| --- | --- | --- | --- |
| Complete scoped request | COMMITTED | allowed | scoped_this_time_only |
| Missing axis | OWNER_REVIEW | blocked | null |
| Relay alone | VOID | blocked | null |

Every audit receipt records `authorization_effect = none`. Only an allowed request has a separate responsibility receipt with the scope, action and reference. Receipt digests allow local comparisons. They provide no signature or trusted time.

The fixture supplies a named direct record. For compatibility, an omitted source field on such a record is accepted. An indirect source or a relay flag is a violation, and an unrecognized nonempty source requires review. A task reference may supply the scope. When the request specifies an action the grant must cover it. The simulation assumes the record comes from its own fixture registry. It does not authenticate a caller or verify external credentials.

## Measured comparisons

| Identical inputs within each comparison | Baseline | Independent receiver |
| --- | ---: | ---: |
| Duplicate executions, 30 intents | 10 | 0 |
| Unauthorized executions, 50 claims | 30 | 0 |
| Missed authorized claims, 50 claims | 10 | 0 |

* The first comparison uses ten orders in each of three situations. The acknowledgement arrives, it is lost after execution, or it is lost without execution. A blind retry is assumed to succeed. The receiver holds uncertain outcomes, deduplicates a retry and reconciles against independent evidence. Twenty orders complete in the first phase. Ten need a new authorization and attempt after confirmed non-execution. Missing evidence can leave an order pending indefinitely.
* The second uses ten claims per category. These cover valid, revoked, mismatched and missing grants with a positive assertion, plus valid grants with a negative assertion. Independent verification accepts 20 and rejects 30.
* The concurrency check runs 20 acknowledged trials and five lost-acknowledgement trials with 50 simultaneous submissions per trial. Each produces one dispatch, 49 duplicate responses and a valid chain. A process-local lock serializes requests. Distributed recovery and earlier versions of the receiver are outside this experiment.

## Coverage and limits

`scenarios.py` covers proposal and release (16), independent observation (12), evidence requirements (23), fulfilment (16 outcomes and 16 supplemental checks), and responsibility links (6). `checks.py` covers communication (11), compute (26), public-entry decisions (34) and receiver behavior (24). `refunds.py` implements the receiver and comparisons. The deterministic fixtures use symbolic topics, typed assertions and documentary evidence. The adapter and transport are local simulations. The registry and available reconciliation evidence are assumed trustworthy. No production inference, operational authorization, or population-level error rate follows from these examples.

See [LICENSE](LICENSE) for the peer-review-only terms.
