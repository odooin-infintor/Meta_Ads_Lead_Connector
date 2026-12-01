import hashlib
import hmac
import json

from odoo.tests import HttpCase, tagged

from .common import APP_SECRET, PAGE_ID, MetaLeadAdsCommon, graph_response, lead_payload, mock_graph

WEBHOOK = '/meta_lead_ads/webhook'


@tagged('post_install', '-at_install')
class TestMetaLeadAdsWebhook(MetaLeadAdsCommon, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls._create_config(cls.env)

    def _post(self, body, signature=None):
        headers = {'Content-Type': 'application/json'}
        if signature is not None:
            headers['X-Hub-Signature-256'] = signature
        self.env.flush_all()
        return self.url_open(WEBHOOK, data=body, headers=headers)

    @staticmethod
    def _sign(body, secret=APP_SECRET):
        return 'sha256=' + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    @staticmethod
    def _leadgen_body(leadgen_id='7001', page_id=PAGE_ID):
        return json.dumps({
            'object': 'page',
            'entry': [{
                'id': page_id,
                'time': 1762250000,
                'changes': [{'field': 'leadgen', 'value': {
                    'leadgen_id': leadgen_id, 'page_id': page_id, 'form_id': '555'}}],
            }],
        }).encode()

    def test_handshake(self):
        params = {
            'hub.mode': 'subscribe',
            'hub.verify_token': self.config.verify_token,
            'hub.challenge': 'challenge-123',
        }
        response = self.url_open(WEBHOOK, params=params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, 'challenge-123')
        self.assertTrue(response.headers['Content-Type'].startswith('text/plain'))

        response = self.url_open(WEBHOOK, params={**params, 'hub.verify_token': 'wrong'})
        self.assertEqual(response.status_code, 403)
        response = self.url_open(WEBHOOK, params={**params, 'hub.mode': 'unsubscribe'})
        self.assertEqual(response.status_code, 403)

    def test_signature_rejected(self):
        body = self._leadgen_body()
        with mock_graph() as mocked:
            self.assertEqual(self._post(body).status_code, 403)
            self.assertEqual(self._post(body, self._sign(body, 'other-secret')).status_code, 403)
            self.assertEqual(self._post(body, 'sha1=deadbeef').status_code, 403)
        mocked.assert_not_called()
        self.assertFalse(self.env['meta.lead.ads.log'].search([('mla_lead_id', '=', '7001')]))

    def _process_queue(self):
        self.env.invalidate_all()
        self.env['meta.lead.ads.config']._cron_process_queue()

    def test_signed_leadgen_creates_lead(self):
        body = self._leadgen_body()
        with mock_graph() as mocked:
            response = self._post(body, self._sign(body))
        self.assertEqual(response.status_code, 200)
        # the webhook only queues the lead; Meta is called by the queue cron
        mocked.assert_not_called()
        self.env.invalidate_all()
        log = self.env['meta.lead.ads.log'].search([('mla_lead_id', '=', '7001')])
        self.assertEqual(log.state, 'pending')
        self.assertEqual(log.form_id, '555')

        with mock_graph(graph_response(lead_payload('7001'))) as mocked:
            self._process_queue()
        mocked.assert_called_once()
        lead = self.env['crm.lead'].search([('mla_lead_id', '=', '7001')])
        self.assertEqual(len(lead), 1)
        self.assertEqual(lead.mla_config_id, self.config)

        # Meta re-delivers the same event: no duplicate, no new Graph call
        with mock_graph() as mocked:
            self.assertEqual(self._post(body, self._sign(body)).status_code, 200)
        mocked.assert_not_called()
        self.assertEqual(self.env['crm.lead'].search_count([('mla_lead_id', '=', '7001')]), 1)

    def test_polling_mode_ignores_webhook(self):
        self.config.sync_mode = 'polling'
        body = self._leadgen_body('7002')
        self.assertEqual(self._post(body, self._sign(body)).status_code, 200)
        self.env.invalidate_all()
        self.assertFalse(self.env['meta.lead.ads.log'].search([('mla_lead_id', '=', '7002')]))

    def test_unknown_page_ignored(self):
        body = self._leadgen_body(page_id='999')
        with mock_graph() as mocked:
            self.assertEqual(self._post(body, self._sign(body)).status_code, 200)
        mocked.assert_not_called()
