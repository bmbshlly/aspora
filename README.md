# Aspora banking API

Django banking API with account and immutable transaction records in SQLite, Redis cache and Redis support for the existing generic item page. Django auth users remain the login identities; each has one linked `Account`. PAN values are validated and stored only as a keyed hash plus last four characters. The full PAN is never returned by the API.

SQLite is the local database (`django.sqlite3`); Django creates or updates it with `python manage.py migrate`. No PostgreSQL server or CLI is needed. Redis remains a separate dependency for transaction locks/idempotency coordination and the generic item endpoints.

## CLI quality checks

Install the development checkers once, then run the full suite from the project root:

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
make check
```

`make check` runs Ruff lint and format checks, mypy with Django type stubs, Bandit, Django system checks, both migration checks, and the Django test suite. It runs every check and returns a failure status if any check fails. The migration checks detect model changes without migration files and unapplied migrations in the local database; they do not prove a migration is safe for every production database. Redis must be running for the existing transaction tests.

For focused runs, use `make lint`, `make typecheck`, `make security`, `make django-check`, `make migration-check`, or `make test`. `make fix` applies Ruff's safe lint fixes and formatting, after which `make check` should be run again.

## Start locally

```sh
brew services start redis
source .venv/bin/activate
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

Create a local admin user with `python manage.py createsuperuser`. Use an account linked to your Django user. In Django admin, create another auth user if you need a transfer recipient, then add an Account for that user. Visit `/admin/api/account/` to see account IDs. For local Postman requests, select **Basic Auth** and use the account owner's Django username and password.

## Postman APIs

Base URL: `http://127.0.0.1:8000`

### 1. Start transaction

`POST /api/transactions/start/`

Headers: `Content-Type: application/json`, optional `Idempotency-Key: <unique-key>`.

Deposit:

```json
{"operation_type":"DEPOSIT","amount":"250.00"}
```

Withdrawal:

```json
{"operation_type":"WITHDRAWAL","amount":"25.00"}
```

Transfer:

```json
{"operation_type":"TRANSFER","amount":"25.00","to_account_id":"<recipient-account-uuid>"}
```

Success returns `201 TRANSACTION_SUCCESS` with a `txn_id` and updated balance. A repeated request with the same idempotency key and same body returns `200 TRANSACTION_REPLAYED`; reusing that key for a different body returns `409 IDEMPOTENCY_KEY_REUSED`.

Deposits and cash transfers require a staff-authorized account. Regular account owners can transfer or withdraw only.

### 2. Transaction status

`GET /api/transactions/<txn_id>/status/`

Returns `200 TRANSACTION_STATUS` and the transaction status. A transaction belonging to another user is reported as `404 TRANSACTION_NOT_FOUND`.

### 3. Check balance

`GET /api/accounts/balance/`

Returns `200 BALANCE_RETRIEVED` with balance, minimum balance, available balance, currency, and account status.

## Response and error codes

Responses use `success`, `code`, and `message`; successful API data is in `data`.

- `400`: `INVALID_JSON`, `INVALID_BODY`, `INVALID_OPERATION`, `INVALID_AMOUNT`, `RECIPIENT_REQUIRED`, `INVALID_RECIPIENT_ID`
- `401`: `AUTH_REQUIRED`, `INVALID_AUTH`, `INVALID_CREDENTIALS`
- `403`: `ACCOUNT_CLOSED`, `OPERATION_NOT_ALLOWED`
- `404`: `ACCOUNT_NOT_FOUND`, `RECIPIENT_NOT_FOUND`, `TRANSACTION_NOT_FOUND`
- `405`: `METHOD_NOT_ALLOWED`
- `409`: `INSUFFICIENT_FUNDS`, `IDEMPOTENCY_KEY_REUSED`, `SAME_ACCOUNT`, `CURRENCY_MISMATCH`
- `201`: `TRANSACTION_SUCCESS`; `200`: `TRANSACTION_REPLAYED`, `TRANSACTION_STATUS`, `BALANCE_RETRIEVED`

Money is parsed as `Decimal`, accepts at most two fractional digits, must be positive, and must not reduce balance below `min_balance`. Transfers update both accounts and transaction history inside one database transaction. Account ownership is derived from Basic Auth, never from a caller-supplied sender ID. Redis coordinates per-account transaction locks and short-lived debit holds, stores retry metadata under `tms:idempotency:{user_id}:{key}`, and stale holds are reconciled against transaction status. The database remains authoritative and persists idempotency keys. Use HTTPS and a non-trivial password outside local development.
