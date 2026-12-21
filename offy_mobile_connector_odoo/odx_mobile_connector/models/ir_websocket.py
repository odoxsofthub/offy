import logging

from odoo import models
from odoo.addons.bus.websocket import wsrequest
from odoo.http import SessionExpiredException, root
from odoo.service import security

_logger = logging.getLogger(__name__)

# Query-string key the Flutter client puts its one-time ticket in when opening the websocket.
TICKET_PARAM = "ticket"


class IrWebsocket(models.AbstractModel):
    """Lets a Bearer-authenticated mobile client open a websocket via a single-use ticket.
    Odoo only authenticates ``/websocket`` by session cookie; without a ticket the default path is unchanged."""

    _inherit = "ir.websocket"

    @classmethod
    def _authenticate(cls):
        ticket = None
        try:
            ticket = wsrequest.httprequest.args.get(TICKET_PARAM)
        except Exception:
            # Defensive: never let ticket parsing break the normal web path.
            ticket = None

        if wsrequest.session.uid is not None:
            # Subsequent messages (subscribe / update_presence) on a ticket-authenticated
            # websocket or regular web session: validate stored session_token first.
            super()._authenticate()
            if ticket:
                user = wsrequest.env["res.users"].sudo().browse(wsrequest.session.uid)
                if (
                    not user.exists()
                    or not user.active
                    or not user.has_group("odx_mobile_connector.group_mobile_user")
                ):
                    wsrequest.session.logout(keep_db=True)
                    raise SessionExpiredException()
            return

        if ticket:
            # sudo(): the ticket table has no ACL for an unauthenticated connection.
            uid = wsrequest.env["mobile.realtime.ticket"].sudo()._consume(ticket)
            if uid:
                wsrequest.session.uid = uid
                wsrequest.update_env(user=uid)
                wsrequest.session.session_token = security.compute_session_token(
                    wsrequest.session, wsrequest.env
                )
                if not wsrequest.session.context:
                    # Odoo 17's context_get() is a cached frozendict, which the session store cannot unpickle.
                    wsrequest.session.context = dict(wsrequest.env["res.users"].context_get())
                ws = getattr(wsrequest, "ws", None)
                if ws is not None and getattr(ws, "_session", None) is not None:
                    ws._session.uid = uid
                    ws._session.session_token = wsrequest.session.session_token
                    ws._session.context = wsrequest.session.context
                if getattr(wsrequest.session, "sid", None):
                    # Persist without rotating sid so Websocket._session.sid and
                    # _dispatch_bus_notifications / subsequent frames stay authenticated.
                    root.session_store.save(wsrequest.session)
                return
            _logger.info("Rejected websocket connection: invalid realtime ticket.")
            raise SessionExpiredException()

        super()._authenticate()

    def _build_bus_channel_list(self, channels):
        """Subscribe a ticket-authenticated user to their own partner channel.
        The channel must stay a recordset: client-supplied string channels are not allow-listed, so a string would be guessable."""
        channels = super()._build_bus_channel_list(channels)
        user = self.env.user
        if user and not user._is_public() and user.partner_id:
            has_partner_channel = any(
                getattr(channel, "_name", None) == "res.partner"
                and channel == user.partner_id
                for channel in channels
            )
            if not has_partner_channel:
                channels.append(user.partner_id)
        return channels
