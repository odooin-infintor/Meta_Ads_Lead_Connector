import json
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from .common import PAGE_ID, MetaLeadAdsCommon, graph_response, lead_payload, mock_graph

CONFIG_LOGGER = 'odoo.addons.meta_lead_ads_connector.models.meta_lead_ads_config'


@tagged('post_install', '-at_install')
class TestMetaLeadAdsImport(MetaLeadAdsCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls._create_config(cls.env)
        cls.Log = cls.env['meta.lead.ads.log']
        cls.Lead = cls.env['crm.lead']

    def test_field_mapping(self):
        referred = self.env['ir.model.fields']._get('crm.lead', 'referred')
        self.config.mapping_ids = [(0, 0, {'meta_field': 'budget', 'field_id': referred.id})]

        log = self.config._process_lead_payload(lead_payload())

        self.assertEqual(log.state, 'done')
        lead = log.lead_id
        self.assertEqual(lead.email_from, 'jane@example.com')
        self.assertEqual(lead.phone, '+15550001111')
        self.assertEqual(lead.contact_name, 'Jane Doe')
        self.assertEqual(lead.partner_name, 'Acme')
        self.assertEqual(lead.function, 'CTO')
        self.assertEqual(lead.city, 'Muscat')
        self.assertEqual(lead.zip, '112')
        self.assertEqual(lead.referred, '5000')
        self.assertEqual(lead.type, 'opportunity')
        self.assertEqual(lead.campaign_id.name, 'Meta Test Campaign')
        self.assertEqual(lead.mla_platform, 'instagram')
        self.assertEqual(lead.mla_lead_id, '9001')
        self.assertEqual(lead.mla_adset_name, 'Adset A')
        self.assertEqual(lead.mla_config_id, self.config)
        # unmapped answers land in the description, escaped
        self.assertIn('favorite_color', lead.description)
        self.assertIn('&lt;b&gt;blue&lt;/b&gt;', lead.description)
        self.assertNotIn('budget', lead.description)

    def test_full_name_wins(self):
        payload = lead_payload(field_data=[
            {'name': 'full_name', 'values': ['John Smith']},
            {'name': 'first_name', 'values': ['Ignored']},
        ])
        lead = self.config._process_lead_payload(payload).lead_id
        self.assertEqual(lead.contact_name, 'John Smith')
        self.assertFalse(lead.description)

    def test_duplicate_lead_id(self):
        self.config._process_lead_payload(lead_payload())
        self.config._process_lead_payload(lead_payload())
        self.assertEqual(self.Lead.search_count([('mla_lead_id', '=', '9001')]), 1)
        self.assertEqual(self.Log.search_count([('mla_lead_id', '=', '9001')]), 1)

        # a webhook for an already imported lead must not even call Meta
        with mock_graph() as mocked:
            self.config._handle_webhook_lead('9001')
        mocked.assert_not_called()

    def test_fetch_error_then_retry(self):
        error = {'error': {'code': 190, 'message': 'Invalid OAuth access token.'}}
        with mock_graph(graph_response(error, status=400)):
            log = self.config._handle_webhook_lead('9002')
        self.assertEqual(log.state, 'error')
        self.assertIn('190', log.error)
        self.assertEqual(log.attempt_count, 1)
        self.assertNotIn('test-page-token', log.error)
        self.assertFalse(self.Lead.search([('mla_lead_id', '=', '9002')]))

        # payload has no field_data: retry fetches the lead from Meta again
        with mock_graph(graph_response(lead_payload('9002'))) as mocked:
            log.action_retry()
        mocked.assert_called_once()
        self.assertEqual(log.state, 'done')
        self.assertEqual(log.lead_id.mla_lead_id, '9002')
        # appsecret_proof is sent and the request has a timeout
        kwargs = mocked.call_args.kwargs
        self.assertIn('appsecret_proof', kwargs['params'])
        self.assertTrue(kwargs['timeout'])

    @mute_logger(CONFIG_LOGGER)
    def test_create_error_then_retry_from_payload(self):
        Config = type(self.config)
        with patch.object(Config, '_prepare_lead_vals', side_effect=ValueError('boom')):
            log = self.config._process_lead_payload(lead_payload('9003'))
        self.assertEqual(log.state, 'error')
        self.assertIn('boom', log.error)
        self.assertEqual(json.loads(log.payload)['id'], '9003')

        # stored payload has field_data: retry must not call Meta
        with mock_graph() as mocked:
            log.action_retry()
        mocked.assert_not_called()
        self.assertEqual(log.state, 'done')
        self.assertTrue(log.lead_id)

    def test_poll_leads(self):
        forms = {'data': [{'id': '555', 'name': 'Test Form', 'status': 'ACTIVE'}]}
        leads = {'data': [lead_payload('9004'), lead_payload('9005')]}
        with mock_graph(graph_response(forms), graph_response(leads)) as mocked:
            count = self.config._poll_leads()
        self.assertEqual(count, 2)
        self.assertTrue(self.config.last_poll_ts)
        form_call, leads_call = mocked.call_args_list
        self.assertTrue(form_call.args[1].endswith(f'/{PAGE_ID}/leadgen_forms'))
        self.assertTrue(leads_call.args[1].endswith('/555/leads'))
        filtering = json.loads(leads_call.kwargs['params']['filtering'])
        self.assertEqual(filtering[0]['field'], 'time_created')
        self.assertEqual(filtering[0]['operator'], 'GREATER_THAN')

    @mute_logger(CONFIG_LOGGER)
    def test_cron_survives_errors(self):
        error = {'error': {'code': 100, 'message': 'Unsupported get request.'}}
        with mock_graph(graph_response(error, status=400)):
            self.env['meta.lead.ads.config']._cron_poll_all()
        self.assertFalse(self.config.last_poll_ts)
