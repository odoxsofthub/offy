import hashlib
import secrets
from datetime import timedelta

from odoo import api, fields, models
from odoo.tools import SQL

TOKEN_INDEX_SIZE = 12
API_KEY_INDEX_SIZE = 8


class MobileRefreshToken(models.Model):
    """Hashed, rotating refresh tokens for the mobile API.
    Only a SHA-256 hash is stored; a short clear-text ``token_index`` prefix speeds up lookup.
    Also tracks the paired ``res.users.apikeys`` access token so Odoo 17 enforces expiry and revocation."""

    _name = "mobile.refresh.token"
    _description = "Mobile API Refresh Token"
    _order = "id desc"

    user_id = fields.Many2one(
        "res.users", required=True, index=True, ondelete="cascade"
    )
    token_index = fields.Char(required=True, index=True)
    token_hash = fields.Char(required=True, index=True)
    expires_at = fields.Datetime(required=True, index=True)
    revoked = fields.Boolean(default=False, index=True)
    last_used_at = fields.Datetime()
    user_agent = fields.Char()
    selected_company_ids = fields.Many2many(
        "res.company",
        "mobile_refresh_token_company_rel",
        "token_id",
        "company_id",
        string="Selected Companies",
    )
    access_key_id = fields.Integer(index=True)
    access_token_index = fields.Char(index=True)
    access_token_hash = fields.Char(index=True)
    access_expires_at = fields.Datetime(index=True)

    @api.model
    def _hash_token(self, token):
        return hashlib.sha256((token or "").encode("utf-8")).hexdigest()

    @api.model
    def _delete_api_keys(self, *, key_ids=None, uid=False, index=False, exclude_ids=None):
        """Delete mobile_api rows from `res.users.apikeys` (raw SQL since it has no unlink ACL)."""
        from ..controllers.main import API_KEY_SCOPE  # noqa: PLC0415

        table = self.env["res.users.apikeys"].sudo()._table
        deleted = False
        if key_ids:
            self.env.cr.execute(SQL(
                "DELETE FROM %s WHERE id = ANY(%s) AND scope = %s",
                SQL.identifier(table), list(key_ids), API_KEY_SCOPE,
            ))
            deleted = True
        elif uid and index:
            self.env.cr.execute(SQL(
                "DELETE FROM %s WHERE user_id = %s AND index = %s "
                "AND (scope IS NULL OR scope = %s)",
                SQL.identifier(table), uid, index, API_KEY_SCOPE,
            ))
            deleted = True
        elif uid and exclude_ids is not None:
            if exclude_ids:
                self.env.cr.execute(SQL(
                    "DELETE FROM %s WHERE user_id = %s AND scope = %s "
                    "AND id <> ALL(%s)",
                    SQL.identifier(table), uid, API_KEY_SCOPE, list(exclude_ids),
                ))
            else:
                self.env.cr.execute(SQL(
                    "DELETE FROM %s WHERE user_id = %s AND scope = %s",
                    SQL.identifier(table), uid, API_KEY_SCOPE,
                ))
            deleted = True
        if deleted:
            self.env["res.users.apikeys"].sudo().invalidate_model()

    def revoke_sessions(self):
        """Revoke refresh tokens in *self* and delete their linked access tokens."""
        if not self:
            return 0
        now = fields.Datetime.now()
        to_revoke = self.sudo().filtered(lambda r: not r.revoked)
        if to_revoke:
            to_revoke.write({"revoked": True, "last_used_at": now})

        key_ids = [rec.access_key_id for rec in self.sudo() if rec.access_key_id]
        if key_ids:
            self._delete_api_keys(key_ids=key_ids)
        for rec in self.sudo():
            if not rec.access_key_id and rec.access_token_index:
                self._delete_api_keys(
                    uid=rec.user_id.id, index=rec.access_token_index)
        return len(to_revoke)

    @api.model
    def issue_token(self, *, user_id, expires_in_days=30, user_agent=False,
                    selected_company_ids=False, access_token=False,
                    access_key_id=False, access_expires_at=False):
        """Create and return ``(raw_token, record)``; the session is scoped to
        *selected_company_ids* (default: the user's primary company)."""
        token = secrets.token_urlsafe(48)
        if not selected_company_ids:
            user = self.env["res.users"].sudo().browse(user_id)
            selected_company_ids = [user.company_id.id]
        rec = self.sudo().create({
            "user_id": user_id,
            "token_index": token[:TOKEN_INDEX_SIZE],
            "token_hash": self._hash_token(token),
            "expires_at": fields.Datetime.now() + timedelta(days=expires_in_days),
            "user_agent": user_agent or False,
            "selected_company_ids": [fields.Command.set(selected_company_ids)],
            "access_key_id": access_key_id or 0,
            "access_token_index": (
                access_token[:API_KEY_INDEX_SIZE] if access_token else False
            ),
            "access_token_hash": (
                self._hash_token(access_token) if access_token else False
            ),
            "access_expires_at": access_expires_at or False,
        })
        return token, rec

    @api.model
    def is_access_token_valid(self, uid, token, default_lifetime):
        """Enforce expiry and session revocation for a Bearer key in Odoo 17."""
        token = (token or "").strip()
        if not uid or not token:
            return False
        now = fields.Datetime.now()
        token_hash = self._hash_token(token)
        rec = self.sudo().search([
            ("user_id", "=", uid),
            ("access_token_index", "=", token[:API_KEY_INDEX_SIZE]),
            ("access_token_hash", "=", token_hash),
        ], order="id desc", limit=1)
        if rec:
            if rec.revoked:
                return False
            if rec.access_expires_at and rec.access_expires_at < now:
                return False
            if rec.expires_at and rec.expires_at < now:
                return False
            return True

        # Pre-upgrade or unlinked API key fallback: enforce lifetime against create_date.
        from ..controllers.main import API_KEY_SCOPE  # noqa: PLC0415

        table = self.env["res.users.apikeys"].sudo()._table
        self.env.cr.execute(SQL(
            "SELECT create_date FROM %s WHERE user_id = %s AND index = %s "
            "AND scope = %s ORDER BY id DESC",
            SQL.identifier(table), uid, token[:API_KEY_INDEX_SIZE], API_KEY_SCOPE,
        ))
        rows = self.env.cr.fetchall()
        if not rows:
            return False
        cutoff = now - default_lifetime
        return any(create_date and create_date >= cutoff for create_date, in rows)

    @api.model
    def revoke_by_access_token(self, uid, token):
        """Revoke refresh session(s) paired with *token* (used on logout)."""
        token = (token or "").strip()
        if not uid or not token:
            return 0
        recs = self.sudo().search([
            ("user_id", "=", uid),
            ("access_token_index", "=", token[:API_KEY_INDEX_SIZE]),
            ("access_token_hash", "=", self._hash_token(token)),
            ("revoked", "=", False),
        ])
        return recs.revoke_sessions()

    @api.model
    def enforce_max_devices(self, uid, max_devices):
        """Evict oldest sessions (and any unlinked legacy keys) beyond ``max_devices - 1``."""
        if max_devices <= 0:
            return
        now = fields.Datetime.now()
        active = self.sudo().search([
            ("user_id", "=", uid),
            ("revoked", "=", False),
            ("expires_at", ">=", now),
        ], order="create_date asc, id asc")
        keep_slots = max_devices - 1
        overflow = len(active) - keep_slots
        if overflow > 0:
            active[:overflow].revoke_sessions()
            kept = active[overflow:]
        else:
            kept = active

        kept_key_ids = [rec.access_key_id for rec in kept if rec.access_key_id]
        # Any unlinked pre-upgrade mobile_api keys beyond remaining slots are also purged.
        from ..controllers.main import API_KEY_SCOPE  # noqa: PLC0415

        table = self.env["res.users.apikeys"].sudo()._table
        self.env.cr.execute(SQL(
            "SELECT id FROM %s WHERE user_id = %s AND scope = %s ORDER BY id DESC",
            SQL.identifier(table), uid, API_KEY_SCOPE,
        ))
        all_key_ids = [row[0] for row in self.env.cr.fetchall()]
        kept_set = set(kept_key_ids)
        unlinked_slots = max(0, keep_slots - len(kept_set))
        unlinked_ids = [kid for kid in all_key_ids if kid not in kept_set]
        if len(unlinked_ids) > unlinked_slots:
            self._delete_api_keys(key_ids=unlinked_ids[unlinked_slots:])

    @api.model
    def validate_token(self, token):
        """Return the single matching, non-revoked, non-expired token or empty."""
        token = (token or "").strip()
        if not token:
            return self.browse()
        candidates = self.sudo().search([
            ("token_index", "=", token[:TOKEN_INDEX_SIZE]),
            ("revoked", "=", False),
            ("expires_at", ">=", fields.Datetime.now()),
        ])
        token_hash = self._hash_token(token)
        return candidates.filtered(lambda r: r.token_hash == token_hash)[:1]

    @api.model
    def revoke_token(self, token, *, user_id=False):
        token = (token or "").strip()
        if not token:
            return 0
        domain = [
            ("token_index", "=", token[:TOKEN_INDEX_SIZE]),
            ("token_hash", "=", self._hash_token(token)),
            ("revoked", "=", False),
        ]
        if user_id:
            domain.append(("user_id", "=", user_id))
        recs = self.sudo().search(domain)
        return recs.revoke_sessions()

    @api.model
    def revoke_user_tokens(self, user_id):
        recs = self.sudo().search([("user_id", "=", user_id), ("revoked", "=", False)])
        return recs.revoke_sessions()

    @api.model
    def _cron_cleanup(self):
        """Delete expired tokens and long-revoked ones (30-day retention), plus orphaned API keys."""
        cutoff = fields.Datetime.now() - timedelta(days=30)
        stale = self.sudo().search([
            "|",
            ("expires_at", "<", cutoff),
            "&", ("revoked", "=", True), ("create_date", "<", cutoff),
        ])
        if stale:
            stale.revoke_sessions()
            stale.unlink()

        from ..controllers.main import API_KEY_SCOPE  # noqa: PLC0415

        table = self.env["res.users.apikeys"].sudo()._table
        active_key_ids = [
            rec.access_key_id
            for rec in self.sudo().search([
                ("revoked", "=", False),
                ("access_key_id", ">", 0),
            ])
        ]
        if active_key_ids:
            self.env.cr.execute(SQL(
                "DELETE FROM %s WHERE scope = %s AND create_date < %s "
                "AND id <> ALL(%s)",
                SQL.identifier(table), API_KEY_SCOPE, cutoff, active_key_ids,
            ))
        else:
            self.env.cr.execute(SQL(
                "DELETE FROM %s WHERE scope = %s AND create_date < %s",
                SQL.identifier(table), API_KEY_SCOPE, cutoff,
            ))
        self.env["res.users.apikeys"].sudo().invalidate_model()
