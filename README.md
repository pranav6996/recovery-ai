# RecoverAI

RecoverAI is a Django app for handling failed payments. An expired card calls for updated payment details. A customer who has already promised to pay can wait. RecoverAI keeps the failure reason, payment history, and previous attempts together so a reviewer can see why the agent picked its next step.

Gemini proposes one of six actions: retry the payment, send a reminder, request updated payment details, wait for an event, escalate to a reviewer, or close the case. Each proposal cites facts from the case. The reviewer sees those facts alongside the action in the recovery desk.

## Run the demo

You'll need Python 3.11 or newer. From the project directory, run:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python manage.py demo
```

On Windows, use `.venv\Scripts\python` for the last two commands. On macOS, you can also double-click `start-demo.command`.

The command creates eight sample cases and prints the local URL and reviewer login. Try **INV-2408**. Approve the proposed retry and watch the case move to **Awaiting event**. Then select **Payment received** under **Simulate an event**. That confirmation moves the case to **Recovered**. The timeline records both steps.

The demo runs offline after installation. It uses a local planner, simulated payment delivery, and a SQLite database in `var/demo/`. Restart it to pick up where you left off.

## How a retry works

1. A failed payment arrives through the desk or the intake API. Pydantic validates the amount, failure reason, and permissions. Submitting the same intake twice returns the existing case.
2. The planner chooses an action. The policy checks consent, earlier attempts, and the confidence score. An opt-out blocks retries and customer contact. Confidence below 80% sends the case to manual review.
3. A reviewer approves or rejects the retry. Approval triggers a fresh policy check. An intervening event can make the proposal stale, and attempts reported at intake count toward the three-retry limit.
4. The app records the attempt before contacting the payment relay. If the relay times out, the request might already have reached the processor. RecoverAI keeps that attempt on record for reconciliation. A signed payment webhook supplies the outcome.

Requests for updated payment details and decisions to close a case also need approval. A reminder can go out once when the customer has granted contact permission.

## Connect Gemini and payment events

Set `RECOVERAI_AGENT=gemini` and `GEMINI_API_KEY` to use Gemini with the sandbox gateway. For real payment or messaging actions, configure an HTTPS relay that connects to your provider. The same case history is available from the web desk and the REST API.

The [integration guide](docs/integrations.md) covers service startup, credentials, the relay contract, and working examples of case intake and signed webhooks.

## Run the tests

```sh
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -m pytest -q
```

The suite covers the six actions and the cases that tend to go wrong around them, including duplicate callbacks, opt-outs during review, two reviewers approving at once, and interrupted deliveries.

To evaluate the planner, install the optional evaluation dependencies:

```sh
.venv/bin/python -m pip install -r requirements-eval.txt
.venv/bin/python -m evaluations.run
```

The offline DeepEval checks use synthetic payments to test action selection, grounding in case facts, identifier leakage, and approval rules. Run the same command with `--gemini` and a Gemini API key to exercise live tool calls and the G-Eval judge. These checks measure decision and workflow behavior. A recovery-rate estimate would require a separate set of payment outcomes.
