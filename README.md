# Porter

**The platform team's front door for premium AI models.**

## The problem

One developer asks for a top-tier AI model, makes a good case, and gets it. Costs go up.
Then 100–200 more developers ask for the same access.
How do you assess all of them fairly without interviewing each one?

## What Porter does

Porter is a Slack / Microsoft Teams bot. For each request, it:

1. **Asks** seven questions, including why the developer needs the model, what is blocked, and what happens without it.
2. **Checks** the ticket, team budget, past usage and data-security rules.
3. **Decides** using fixed rules: approve, approve with limits, escalate, recommend an alternative, ask for more evidence, or deny.
4. **Limits** every approval with an expiry time and a spend cap.
5. **Records** the evidence, reasons, policy version and outcome.

People only review the exceptions.

> This is a working prototype. All people, tickets, models, prices and budgets are made up, and it connects to no outside services.

**Demo video:** _placeholder, add link_

## Run it

You need Python 3.11 or later. These commands are for macOS and Linux.

### 1. Set up (once)

```bash
git clone <this-repo-url> porter
cd porter
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pytest                         # expect all tests to pass
```

### 2. Start the backend (terminal 1)

```bash
.venv/bin/uvicorn backend.main:app --reload
```

Leave it running and open <http://localhost:8000/docs> to try every endpoint. Press Ctrl+C to stop it.

### 3. Run the agent (terminal 2)

```bash
.venv/bin/python -m scripts.bot_demo                       # all three scenarios, Slack
.venv/bin/python -m scripts.bot_demo --platform teams      # the same in Teams
.venv/bin/python -m scripts.bot_demo approve --chat        # Maya answers all seven questions
.venv/bin/python -m scripts.bot_demo escalate              # one scenario: approve, alternative or escalate
.venv/bin/python -m scripts.bot_demo approve --json        # the exact Slack/Teams payloads
```

The agent demo sends mock Slack or Teams events to the bot and prints its replies as text. Each run plays a scripted conversation and exits.

The agent doesn't need the backend to be running. It uses the same code directly, with a temporary database that is cleared after each run. Requests made through the agent therefore don't appear at `/requests`.

To see real cards, use `--json`, then paste a reply's `blocks` (as `{"blocks": [...]}`) into Slack's Block Kit Builder, or a Teams card's `content` into the Adaptive Cards designer.

### 4. Call the API directly

With the backend running, submit Maya's request from terminal 2:

```bash
curl -s http://localhost:8000/requests -H 'Content-Type: application/json' -d '{
  "developer_id": "maya",
  "ticket_id": "PAY-4821",
  "model_id": "premium-a",
  "why_needed": "The standard model failed twice on the root-cause trace.",
  "what_blocked": "The checkout fix is stuck.",
  "impact_if_denied": "Customers keep hitting checkout failures.",
  "duration_hours": 24,
  "expected_outcome": "Root cause found and a fix merged."
}'
```

| Endpoint | Purpose |
|---|---|
| `GET /health` | Health check |
| `GET /scenarios` | The three demo requests, ready to submit |
| `POST /requests` | Submit a request and get the decision |
| `GET /requests` | List all requests |
| `GET /requests/{id}` | Full evidence, decision and audit timeline |
| `POST /requests/{id}/outcome` | Record whether the work succeeded |
| `POST /entitlements/{id}/revoke` | End access early |

The API saves to `porter.db`. Stop the server and delete that file to start again.

## Three scenarios

| Developer | Request | Decision | Why |
|---|---|---|---|
| **Maya**, Payments | P1 checkout failures, due today | **Approve**: 24 hours, $180 cap | Blocked, customer-facing, standard model failed twice, within budget |
| **Rohan**, Internal Tools | P4 dashboard label refactor | **Recommend the standard model** | No blocker or deadline, standard model not tried, last grant barely used |
| **Sarah**, Platform | P2 auth token migration, due in 3 days | **Escalate** | Provider not approved for restricted data, and the cost exceeds the team's budget |

## How it works

> _Placeholder: system diagram image_

> _Placeholder: assessment flowchart image_

```text
Slack / Teams event
        |
   Bot adapter          asks questions, shows cards
        |
 Request service        checks the ticket, runs each step, writes the audit log
        |
 Five evaluators        turn verified facts into evidence and concerns
        |
  Policy engine         fixed rules make the decision
        |
Temporary access        expiry + spend cap, then outcome
```

**The bot asks; fixed rules decide.** Decisions use facts from the ticket, budget and usage history. Persuasive wording has no effect, and neither do instructions hidden in a ticket. The prototype's questions and explanations are fixed text, with no LLM calls. An LLM could later make the conversation more natural, but it would never make the decision.

### The five evaluators

| Evaluator | Question it answers |
|---|---|
| **Impact & Need** (primary) | How important is this work, and is it stuck? |
| **Performance** (advisory) | Is a premium model likely to do better? |
| **Price & Budget** | Can the team afford it? |
| **Usage History** | Did earlier access lead to results? |
| **Security** (hard gate) | Is this provider approved for this data? |

There is no combined score, so a strong result in one area can't hide a security failure in another.

### The policy rules

The first matching rule wins:

1. The ticket is missing, closed or someone else's, or an answer is blank → **needs more evidence**
2. Security fails → **escalate**
3. Impact is low and no standard-model failure is recorded → **recommend the standard model**
4. Impact is high, the need is proven, usage history isn't poor and the cost fits the budget → **approve** for up to 24 hours
5. Impact is medium or the value is uncertain, and the cost fits the budget → **approve with limits** for up to 4 hours
6. The cost is over budget, or the claimed deadline contradicts the ticket → **escalate**
7. Anything else → **deny**, with a way to appeal

Rules 4 and 5 also require that the claimed deadline doesn't contradict the ticket. Each active grant reserves its spend cap, so a team's budget can't be promised twice.

### Where things are

| File | Role |
|---|---|
| `backend/bot_adapter.py`, `backend/cards.py` | Conversation, and Slack / Teams cards |
| `backend/main.py` | HTTP API |
| `backend/service.py` | Request lifecycle |
| `backend/evaluators.py` | The five evaluators |
| `backend/policy.py` | The decision rules |
| `backend/database.py` | SQLite storage |
| `backend/schemas.py`, `backend/mock_data.py` | Data contracts and synthetic data |

## Limitations

- **Access is simulated.** Porter records grants and revokes but controls no real model.
- **Spending isn't measured.** Caps are recorded, not enforced, and the full amount returns to the budget when access ends.
- **The API has no login.** Anyone who can reach it can submit, view or revoke requests.
- **Escalation stops at the decision.** No reviewer is notified, and there is no reviewer action.
- **Recorded outcomes don't affect later decisions yet.** Usage history comes from the mock data.
- **The policy thresholds are starting points.** They haven't been tested against real requests.
- **Unfinished conversations are lost on restart.** They are kept in memory.

## Path to production

| Area | Prototype | Production |
|---|---|---|
| Chat | Mock events | Slack and Teams apps with verified requests |
| Work evidence | Mock tickets | Jira, Linear or Azure DevOps |
| Identity | Mock developers | Company login (SSO) with SCIM user and team sync |
| Policy | Python module | Open Policy Agent or Cedar, with reviewed and versioned rules |
| Model access | Simulated | A model gateway that enforces expiry and spend caps |
| Access accuracy | Status in SQLite | Scheduled reconciliation between Porter's records and the gateway |
| Review | Escalation label | Reviewer queue with approve and decline actions |
| Storage | SQLite | PostgreSQL |
| Learning | Outcome stored | Real spend and outcomes feed usage history and policy tuning |

A sensible first step is to run Porter in shadow mode: it recommends, people decide, and the team compares the two before automating anything.
