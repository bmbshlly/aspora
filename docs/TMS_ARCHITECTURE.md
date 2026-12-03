# TMS Backend Tables

## `Account`

| Field | Type / constraint |
|---|---|
| `account_id` | UUID, primary key |
| `kind` | `default` or `system` |
| `name` | String |
| `address` | String, nullable |
| `currency` | ISO currency code |
| `balance` | Decimal, default `0.00` |
  | `min_balance` | Decimal, default `0.00` |
| `status` | `ACTIVE` or `CLOSED` |
| `created_at` | Timestamp |
| `last_transaction_failed_at` | Timestamp, nullable
|
| `number_of_failed_attempts` | Integer, default `0` |

Check constraints: `min_balance >= 0`, `balance >= min_balance`, `number_of_failed_attempts >= 0`. Reject a debit if the resulting balance would fall below `min_balance`.

Failure counter: lock the account row; reset the count if the last failure was over 10 minutes ago, increment on failure, and clear the count and timestamp on success.

## `Transaction`

| Field | Type / constraint |
|---|---|
| `txn_id` | UUID, primary key |
| `user_id` | FK to user |
| `init_user_id` | FK to `Account.user_id`; nullable for operations without a recipient |
| `transaction_type` | `DEBIT` or `CREDIT` |
| `operation_type` | `TRANSFER`, `DEPOSIT`, `WITHDRAWAL`, `CASH_TRANSFER` |
| `status` | `PENDING`, `PROCESSING`, `SUCCESS`, `FAILED` |
| `amount` | Decimal, positive |
| `currency` | ISO currency code |
| `failure_code` | String, nullable |
| `created_at` | Timestamp |
| `completed_at` | Timestamp, nullable |

Write balance, status, and failure-counter changes atomically.

## Redis debit coordination

| Redis key | Value / purpose |
|---|---|
| `tms:idempotency:{user_id}:{key}` | Request hash, `txn_id`, and result/status; replay same request, reject key reuse with different data. |
| `tms:debit-lock:{user_id}` | Unique lock token with lease; serializes debit attempts for one user. |
| `tms:debit-hold:{user_id}:{txn_id}` | Pending debit amount; subtract from spendable balance until transaction resolves. |

Flow: check idempotency → acquire per-user lock (`SET NX` with expiry) → recheck idempotency → create pending transaction and temporary hold → process debit → in one database transaction lock the account row, recheck funds, update `Account.balance` and mark `Transaction` successful → store the idempotent result, remove hold, and release the lock only if its token matches. On failure, mark failed, release the hold, update the failure counter, and release the lock.

Database balance and transaction status are authoritative; Redis holds and locks are temporary coordination state. Reconcile holds against transaction status after crashes, including clearing holds for terminal transactions. Renew long-running lock leases and keep the database row lock and atomic balance/status update as the final concurrency safeguard. Retain Redis idempotency records for the full client retry window and enable Redis persistence; if Redis state can be lost, durable deduplication must also be stored in the database.
