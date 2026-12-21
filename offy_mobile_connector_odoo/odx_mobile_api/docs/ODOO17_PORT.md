# Odoo 17 port of odx_mobile_connector / odx_mobile_api

## Expenses
- Odoo 17 groups expenses in `hr.expense.sheet`; the API creates one sheet per app claim with
  `_get_default_expense_sheet_values()`, as `action_submit_expenses` does (17 has no `_create_sheets_from_expense`).
- Odoo 17 has no auto-approve: a submitted sheet waits for a manager.
- Withdrawing or deleting a claim uses `action_reset_approval_expense_sheets`; `action_reset_expense_sheets`
  also reverses journal entries, which needs accounting rights an employee does not have.
- App status mapping (sheet `state` -> app):

| Odoo 17 state        | App status |
|----------------------|------------|
| `done`               | `paid`     |
| `approved`           | `approved` |
| `submitted`          | `pending`  |
| `draft`, `reported`  | `draft`    |

## Other Odoo 17 differences
- Access checks: `check_access_rights(op)` + `check_access_rule(op)` instead of `has_access(op)`.
- API keys: `_generate(scope, name)`; Odoo 17 keys have no expiry, so the API stores each key's expiry with its session (`mobile.refresh.token.access_expires_at`) and rejects it after that time.
- Crons: `numbercall = -1`, otherwise Odoo 17 runs them once and deactivates them.
- Payments: `account.move.payment_id` (not `origin_payment_id`); the memo is the payment's `ref`.
- Receipt preview: `_message_set_main_attachment_id(attachment_ids)` only sets an empty main attachment.
- Payroll: no YTD computation, so payslip lines never carry `ytd`.
- Attendance: no `resource.calendar.flexible_hours`; every target comes from the schedule.
- Comments: no "edited" marker; tracking-only and emptied messages have a `""` body.
