# Banking API reference

This page documents the three banking endpoints: account balance, starting a transaction, and checking transaction status.

## Base URL and authentication

For local development, the base URL is `http://127.0.0.1:8000`. Every endpoint on this page requires HTTP Basic authentication with the username and password of the account owner. The local demo users are documented in the [fresh workspace setup](README.md#fresh-workspace-setup).

Send JSON request bodies with `Content-Type: application/json`. Amounts should be JSON strings such as `"25.00"` so decimal precision is explicit. Responses are JSON.

### Common errors

Authentication failures use this shape:

```json
{
  "success": false,
  "code": "AUTH_REQUIRED",
  "message": "Use HTTP Basic authentication."
}
```

| HTTP status | Code | Meaning |
| --- | --- | --- |
| `401` | `AUTH_REQUIRED` | No Basic authentication header was sent. |
| `401` | `INVALID_AUTH` | The Basic authentication header is malformed. |
| `401` | `INVALID_CREDENTIALS` | The username or password is incorrect, or the user is inactive. |
| `405` | `METHOD_NOT_ALLOWED` | The endpoint does not support the requested method. |

Other errors use the same `success`, `code`, and `message` fields. The insufficient-funds response also includes a `data` object, shown below.

## 1. Read an account balance

`GET /api/accounts/balance/`

Returns the authenticated user's linked account. This is read-only and does not create a transaction.

### Inputs

No request body or query parameters are used. Authenticate as the account owner.

### Success: `200 BALANCE_RETRIEVED`

```json
{
  "success": true,
  "code": "BALANCE_RETRIEVED",
  "message": "Account balance retrieved successfully.",
  "data": {
    "account_id": "<account-uuid>",
    "currency": "INR",
    "balance": "10000.00",
    "min_balance": "500.00",
    "available_balance": "9500.00",
    "status": "ACTIVE"
  }
}
```

`available_balance` is `balance - min_balance`.

### Other outcomes

| HTTP status | Code | Meaning |
| --- | --- | --- |
| `403` | `ACCOUNT_CLOSED` | The user has an account, but it is not active. |
| `404` | `ACCOUNT_NOT_FOUND` | The authenticated user has no linked account. |
| `401` | `AUTH_REQUIRED`, `INVALID_AUTH`, `INVALID_CREDENTIALS` | See [common errors](#common-errors). |
| `405` | `METHOD_NOT_ALLOWED` | Use `GET`. |

### Example

```sh
curl -i -u john_demo:demo-pass-123 \
  http://127.0.0.1:8000/api/accounts/balance/
```

## 2. Start a transaction

`POST /api/transactions/start/`

Starts one deposit, withdrawal, cash transfer, or account-to-account transfer. A successful response includes the transaction ID and the sender's updated balance.

### Inputs

| Field/header | Required | Accepted values |
| --- | --- | --- |
| `operation_type` | Yes | `DEPOSIT`, `WITHDRAWAL`, `CASH_TRANSFER`, or `TRANSFER` |
| `amount` | Yes | Positive decimal string, or an integer JSON value, with up to 16 digits before and 2 digits after the decimal point; for example `"25.00"` |
| `to_account_id` | For `TRANSFER` | UUID of an active recipient account in the same currency |
| `Idempotency-Key` header | No | Client-generated key, up to 128 characters; reuse it only for an exact retry of the same request |

`DEPOSIT` and `CASH_TRANSFER` require a staff user. `DEPOSIT` credits the authenticated user's account. `WITHDRAWAL` and `CASH_TRANSFER` debit it. `TRANSFER` debits the authenticated user's account and credits `to_account_id`. Account owners can withdraw or transfer without staff access.

The amount must be greater than zero. Send it as a JSON string to avoid floating-point ambiguity. JSON floats, signs, exponent notation, whitespace, leading zeros (except `0`), and more than two fractional digits are rejected. Withdrawals and transfers must leave the sender at or above `min_balance`. The account must be active. Transfers cannot target the sender's own account, a missing or closed account, or an account with a different currency.

Request bodies for the supported operations:

```json
{"operation_type":"WITHDRAWAL","amount":"25.00"}
```

```json
{"operation_type":"DEPOSIT","amount":"250.00"}
```

```json
{"operation_type":"CASH_TRANSFER","amount":"250.00"}
```

The deposit and cash-transfer examples require staff credentials. `CASH_TRANSFER` debits the authenticated staff user's account; it does not specify a recipient.

### Transfer request example

Replace the placeholder with the recipient account UUID. For the local demo setup, print it with:

```sh
python manage.py shell -c "from api.models import Account; print(Account.objects.get(user__username='sandy_demo').account_id)"
```

Request:

```http
POST /api/transactions/start/
Authorization: Basic <account-owner-credentials>
Content-Type: application/json
Idempotency-Key: demo-transfer-001
```

```json
{
  "operation_type": "TRANSFER",
  "amount": "25.00",
  "to_account_id": "<recipient-account-uuid>"
}
```

Copyable local request:

```sh
RECIPIENT_ACCOUNT_ID=$(python manage.py shell -c "from api.models import Account; print(Account.objects.get(user__username='sandy_demo').account_id)")
curl -i -u john_demo:demo-pass-123 \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-transfer-001' \
  -d "{\"operation_type\":\"TRANSFER\",\"amount\":\"25.00\",\"to_account_id\":\"${RECIPIENT_ACCOUNT_ID}\"}" \
  http://127.0.0.1:8000/api/transactions/start/
```

### Success: `201 TRANSACTION_SUCCESS`

```json
{
  "success": true,
  "code": "TRANSACTION_SUCCESS",
  "message": "Transaction completed successfully.",
  "data": {
    "txn_id": "<transaction-uuid>",
    "status": "SUCCESS",
    "operation_type": "TRANSFER",
    "amount": "25.00",
    "currency": "INR",
    "balance": "9975.00"
  }
}
```

`balance` is the authenticated sender's balance after the request. A successful `TRANSFER` creates two linked transaction rows: a sender `DEBIT` and recipient `CREDIT`, both with the same amount and status. The `txn_id` in the response identifies the sender's debit row; the Django admin table displays both rows with their account and direction. A newly accepted transaction returns `201`. Repeating a successful request with the same authenticated user's idempotency key and the same request returns `200 TRANSACTION_REPLAYED` and the original debit transaction ID. Repeating a failed insufficient-funds request returns `409 INSUFFICIENT_FUNDS` with its recorded transaction ID. Reusing a key with a different request returns `409 IDEMPOTENCY_KEY_REUSED`.

### Other outcomes

| HTTP status | Code | Meaning / fix |
| --- | --- | --- |
| `400` | `INVALID_JSON` | Request body is not valid JSON. |
| `400` | `INVALID_BODY` | JSON body must be an object. |
| `400` | `INVALID_OPERATION` | Use one of the four supported operation names. |
| `400` | `INVALID_AMOUNT` | Provide a positive decimal string or integer with at most two fractional digits. Zero, negative, boolean, float, exponent, leading-zero, and over-precision inputs are rejected. |
| `400` | `RECIPIENT_REQUIRED` | Add `to_account_id` for a transfer. |
| `400` | `INVALID_RECIPIENT_ID` | `to_account_id` must be a UUID. |
| `403` | `OPERATION_NOT_ALLOWED` | Deposits and cash transfers require staff authorization. |
| `403` | `ACCOUNT_CLOSED` | The sender's account is not active. |
| `404` | `ACCOUNT_NOT_FOUND` | The authenticated user has no linked account. |
| `404` | `RECIPIENT_NOT_FOUND` | The recipient does not exist or is not active. |
| `409` | `INSUFFICIENT_FUNDS` | The debit would take the sender below `min_balance`; a failed transaction is recorded. |
| `409` | `IDEMPOTENCY_KEY_REUSED` | The key was already used for a different request. Use a new key for a new request. |
| `409` | `SAME_ACCOUNT` | Sender and recipient must be different accounts. |
| `409` | `CURRENCY_MISMATCH` | Sender and recipient must use the same currency. |
| `409` | `ACCOUNT_BUSY` | Another transaction for this user is being processed; retry shortly with the same idempotency key. |
| `503` | `REDIS_UNAVAILABLE` | Redis transaction coordination is unavailable; retry shortly with the same idempotency key. |
| `401` | `AUTH_REQUIRED`, `INVALID_AUTH`, `INVALID_CREDENTIALS` | See [common errors](#common-errors). |
| `405` | `METHOD_NOT_ALLOWED` | Use `POST`. |

Insufficient funds is the one business failure that returns a transaction record and extra response data:

```json
{
  "success": false,
  "code": "INSUFFICIENT_FUNDS",
  "message": "Insufficient funds: transaction would breach the account minimum balance.",
  "data": {
    "txn_id": "<failed-transaction-uuid>",
    "status": "FAILED",
    "balance": "10000.00"
  }
}
```

Use that `txn_id` with the status endpoint to inspect the recorded failure.

## 3. Read transaction status

`GET /api/transactions/<txn_id>/status/`

Returns a transaction owned by the authenticated user. A transaction belonging to another user is intentionally reported as not found.

### Inputs

Replace `<txn_id>` with the transaction UUID returned by the start endpoint. No request body or query parameters are used.

### Success: `200 TRANSACTION_STATUS`

```json
{
  "success": true,
  "code": "TRANSACTION_STATUS",
  "message": "Transaction status retrieved.",
  "data": {
    "txn_id": "<transaction-uuid>",
    "status": "SUCCESS",
    "operation_type": "TRANSFER",
    "transaction_type": "DEBIT",
    "amount": "25.00",
    "currency": "INR",
    "failure_code": null,
    "created_at": "2026-12-03T10:00:00+00:00",
    "completed_at": "2026-12-03T10:00:00+00:00"
  }
}
```

`status` can be `PENDING`, `PROCESSING`, `SUCCESS`, or `FAILED`. A failed transaction includes a `failure_code` such as `INSUFFICIENT_FUNDS`; `completed_at` is `null` if it has not completed.

### Other outcomes

| HTTP status | Code | Meaning |
| --- | --- | --- |
| `404` | `TRANSACTION_NOT_FOUND` | The UUID is invalid, the transaction does not exist, or it belongs to another user. |
| `401` | `AUTH_REQUIRED`, `INVALID_AUTH`, `INVALID_CREDENTIALS` | See [common errors](#common-errors). |
| `405` | `METHOD_NOT_ALLOWED` | Use `GET`. |

### Example

```sh
curl -i -u john_demo:demo-pass-123 \
  http://127.0.0.1:8000/api/transactions/<transaction-uuid>/status/
```

## Typical first-run flow

1. Run `python manage.py migrate`; in local `DEBUG=1` mode, this creates the two demo accounts with no transaction rows.
2. Call the balance endpoint for `john_demo` and `sandy_demo` to inspect their starting balances without changing data.
3. Send the test transfer request to create linked `DEBIT` and `CREDIT` rows, then use its `txn_id` to check the sender's debit row status.

The test transfer changes both balances and creates the two corresponding transaction rows.
