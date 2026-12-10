from odoo.tests import HttpCase, tagged

# Polls for a rendered form or list; any console error (e.g. an OWL template failure) fails the test.
WAIT_FOR_VIEW = """
const started = Date.now();
const check = () => {
    if (document.querySelector('.o_form_view, .o_list_view')) {
        console.log('test successful');
    } else if (Date.now() - started > 20000) {
        console.error('the view never rendered');
    } else {
        setTimeout(check, 200);
    }
};
check();
"""

# The feature form only: a list fallback must not pass, and the access widget and chatter must both render.
WAIT_FOR_FEATURE_FORM = """
const started = Date.now();
const check = () => {
    const parts = {
        form: document.querySelector('.o_form_view'),
        access_widget: document.querySelector('.o_form_view input[placeholder="Search users..."]'),
        chatter: document.querySelector('.o-mail-Chatter'),
    };
    const missing = Object.keys(parts).filter((name) => !parts[name]);
    if (!missing.length) {
        console.log('test successful');
    } else if (Date.now() - started > 20000) {
        console.error('the feature form never rendered: missing ' + missing.join(', '));
    } else {
        setTimeout(check, 200);
    }
};
check();
"""


@tagged("post_install", "-at_install")
class TestBackendJs(HttpCase):
    """The backend and the connector's screens load in a real browser without JS errors."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # browser_js logs in with password == login.
        cls.env["res.users"].create({
            "name": "OFFY JS Admin",
            "login": "offy_js_admin",
            "password": "offy_js_admin",
            "email": "offy_js_admin@test.com",
            "groups_id": [
                (4, cls.env.ref("base.group_system").id),
                (4, cls.env.ref("odx_mobile_connector.group_mobile_admin").id),
            ],
        })

    def test_backend_loads(self):
        self.browser_js("/web", "console.log('test successful')", "odoo.isReady",
                        login="offy_js_admin")

    def test_feature_form_with_access_widget_and_chatter(self):
        feature = self.env.ref("odx_mobile_connector.feature_leave")
        # The form hides the chatter unless both global settings are on (`show_chatter` defaults to False).
        self.env["mobile.config"].sudo().get_config().write({
            "log_notes_enabled": True,
            "show_chatter": True,
        })
        self.browser_js(
            "/web#action=odx_mobile_connector.action_mobile_feature&id=%s&view_type=form" % feature.id,
            WAIT_FOR_FEATURE_FORM, "odoo.isReady", login="offy_js_admin")

    def test_config_screen(self):
        self.browser_js(
            "/web#action=odx_mobile_connector.action_mobile_config",
            WAIT_FOR_VIEW, "odoo.isReady", login="offy_js_admin")
