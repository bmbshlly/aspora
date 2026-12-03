# Aspora banking API

Django banking API for bank accounts and auditable transactions. Balances use decimal amounts, SQLite stores account and transaction data, and Redis coordinates transactions and backs the health check.

## Fresh workspace setup

Run these commands from the repository root. Use Python 3.12 or newer and Docker. If Redis is already available on port `6379`, skip the Docker command.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt

# Start Redis for transaction coordination and health checks.
docker run --rm --detach --name aspora-redis -p 6379:6379 redis:7-alpine

# Create/update the local database and seed local development data.
python manage.py migrate
```

With the default local setting (`DEBUG=1`), `migrate` automatically creates one Django admin superuser and two demo users, `john_demo` and `sandy_demo`, on a fresh database. Their active INR accounts start at `10000.00` and `7500.00`, respectively. A fresh database has **zero transaction rows**. Seeding runs only when `DEBUG` is enabled; existing passwords and account balances are preserved.

All seeded credentials are for local development only:

| Username | Password | Purpose |
| --- | --- | --- |
| `john_demo` | `demo-pass-123` | First account owner |
| `sandy_demo` | `demo-pass-123` | Transfer recipient |
| `admin` | `admin` | Django admin only |

Do not deploy these accounts or credentials to a shared or production environment.

## Start the server

In the same shell with the virtual environment activated:

```sh
python manage.py runserver 127.0.0.1:8000
```

The server runs at `http://127.0.0.1:8000`. Check that Django and Redis are reachable:

```sh
curl -i http://127.0.0.1:8000/health/
```

Expect HTTP `200` and `"redis":"connected"`.

## Test the API

Banking endpoints use HTTP Basic authentication. These read-only calls check both starting balances and leave the fresh database with zero transactions:

```sh
curl -sS -u john_demo:demo-pass-123 http://127.0.0.1:8000/api/accounts/balance/
curl -sS -u sandy_demo:demo-pass-123 http://127.0.0.1:8000/api/accounts/balance/
```

To test a transfer, get `sandy_demo`'s account UUID from the local database, then use it below. This optional request creates a transaction, so run the balance checks first if you want to preserve the fresh zero-transaction state.

```sh
RECIPIENT_ACCOUNT_ID=$(python manage.py shell -c "from api.models import Account; print(Account.objects.get(user__username='sandy_demo').account_id)")
curl -i -u john_demo:demo-pass-123 \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-transfer-001' \
  -d "{\"operation_type\":\"TRANSFER\",\"amount\":\"10.00\",\"to_account_id\":\"${RECIPIENT_ACCOUNT_ID}\"}" \
  http://127.0.0.1:8000/api/transactions/start/
```

Expect HTTP `201` and `"code":"TRANSACTION_SUCCESS"`. Save `data.txn_id` from the response and check its status:

```sh
TXN_ID="<txn-id-from-transfer-response>"
curl -sS -u john_demo:demo-pass-123 \
  "http://127.0.0.1:8000/api/transactions/${TXN_ID}/status/"
```

Replaying the same request with the same `Idempotency-Key` returns `200 TRANSACTION_REPLAYED`; changing the request but reusing the key returns `409 IDEMPOTENCY_KEY_REUSED`.

## API endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/health/` | Check Django and Redis availability |
| `GET` | `/api/accounts/balance/` | Read the authenticated user's account balance |
| `POST` | `/api/transactions/start/` | Deposit, withdraw, or transfer |
| `GET` | `/api/transactions/<txn_id>/status/` | Read the authenticated user's transaction status |
| `POST` | `/api/accounts/` | Create a user/account; staff authorization required |

`POST /api/transactions/start/` accepts JSON such as `{"operation_type":"WITHDRAWAL","amount":"25.00"}` or `{"operation_type":"TRANSFER","amount":"25.00","to_account_id":"<account-uuid>"}`. Deposits and cash transfers require a staff user. Regular account owners can transfer or withdraw. Amounts must be positive decimals with at most two fractional digits, and an operation cannot reduce the account below its minimum balance.

## Checks

With the virtual environment activated and Redis running:

```sh
make check
```

Focused checks are available as `make lint`, `make typecheck`, `make security`, `make django-check`, `make migration-check`, and `make test`. `make check` includes the Django tests, which use Redis.
