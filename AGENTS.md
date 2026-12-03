# AGENTS.md

## Project

Build a clear, maintainable class-based banking system with Django. Treat account and transaction data as sensitive and financial operations as correctness-critical.

## Code

- Prefer small, focused classes and methods with clear names and single responsibilities.
- Follow existing Django conventions and project structure; use class-based views where views are needed.
- Keep business rules out of views. Put domain behavior in appropriate model or service methods, and avoid unnecessary abstraction.
- Use type hints where they clarify interfaces. Write comments only to explain non-obvious decisions.
- Handle invalid input and expected failures explicitly; return clear, consistent API responses.

## Banking rules

- Use `Decimal` for money; never use floating-point arithmetic.
- Validate amounts and account state before applying operations.
- Make balance-changing operations atomic and protect against concurrent updates.
- Record deposits, withdrawals, and transfers as auditable transactions. Never silently alter or delete financial history.
- Enforce authorization and ownership checks on every account operation. Never expose secrets or sensitive account data in logs or responses.

## Changes and verification

- Make the smallest change that fully addresses the task. Preserve existing behavior unless the task requires a change.
- Add or update tests for business rules, permissions, invalid inputs, and transaction edge cases when changing behavior.
- Run relevant tests and checks after changes; report what ran and any failures.
- Do not claim behavior is verified unless the checks were actually run.
