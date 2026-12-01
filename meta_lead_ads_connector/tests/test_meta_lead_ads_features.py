from odoo.tests import TransactionCase, tagged

from .common import MetaLeadAdsCommon, graph_response, lead_payload, mock_graph


@tagged('post_install', '-at_install')
class TestMetaLeadAdsFeatures(MetaLeadAdsCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls._create_config(cls.env)
        cls.form = cls.config.form_ids
        cls.Log = cls.env['meta.lead.ads.log']

    def test_duplicate_by_email_logs_note(self):
        self.config.duplicate_action = 'note'
        first = self.config._process_lead_payload(lead_payload('6001')).lead_id
        log = self.config._process_lead_payload(lead_payload('6002'))
        self.assertEqual(log.state, 'duplicate')
        self.assertEqual(log.lead_id, first)
        self.assertFalse(self.env['crm.lead'].search([('mla_lead_id', '=', '6002')]))
        self.assertIn('New Meta Lead Ads submission', first.message_ids[0].body)

    def test_duplicate_by_email_skip(self):
        self.config.duplicate_action = 'skip'
        first = self.config._process_lead_payload(lead_payload('6003')).lead_id
        messages = len(first.message_ids)
        log = self.config._process_lead_payload(lead_payload('6004'))
        self.assertEqual(log.state, 'duplicate')
        self.assertEqual(len(first.message_ids), messages)

    def test_partner_created_and_reused(self):
        lead1 = self.config._process_lead_payload(lead_payload('6005')).lead_id
        lead2 = self.config._process_lead_payload(lead_payload('6006')).lead_id
        self.assertTrue(lead1.partner_id)
        self.assertEqual(lead1.partner_id.email, 'jane@example.com')
        self.assertEqual(lead1.partner_id.company_name, 'Acme')
        self.assertEqual(lead2.partner_id, lead1.partner_id)

    def test_no_partner_when_disabled(self):
        self.config.create_partner = False
        lead = self.config._process_lead_payload(lead_payload('6007')).lead_id
        self.assertFalse(lead.partner_id)

    def test_form_disabled_is_ignored(self):
        self.form.import_enabled = False
        log = self.config._process_lead_payload(lead_payload('6008'))
        self.assertEqual(log.state, 'ignored')
        self.assertFalse(log.lead_id)

    def test_form_overrides(self):
        team = self.env['crm.team'].create({'name': 'Meta Team'})
        tag = self.env['crm.tag'].create({'name': 'From Form'})
        self.form.write({'import_as': 'lead', 'team_id': team.id, 'tag_ids': [(6, 0, tag.ids)]})
        lead = self.config._process_lead_payload(lead_payload('6009')).lead_id
        self.assertEqual(lead.type, 'lead')
        self.assertEqual(lead.team_id, team)
        self.assertIn(tag, lead.tag_ids)
        self.assertEqual(lead.mla_lead_form_id, self.form)
        self.assertEqual(self.form.lead_count, 1)

    def test_location_and_medium(self):
        payload = lead_payload('6010', field_data=[
            {'name': 'email', 'values': ['loc@example.com']},
            {'name': 'country', 'values': ['US']},
            {'name': 'state', 'values': ['CA']},
            {'name': 'street_address', 'values': ['1 Main St']},
        ])
        lead = self.config._process_lead_payload(payload).lead_id
        self.assertEqual(lead.country_id, self.env.ref('base.us'))
        self.assertEqual(lead.state_id.code, 'CA')
        self.assertEqual(lead.street, '1 Main St')
        self.assertEqual(lead.medium_id.name, 'Instagram')
        self.assertFalse(lead.description)

    def test_activity_scheduled(self):
        activity_type = self.env.ref('mail.mail_activity_data_call')
        self.config.write({'activity_type_id': activity_type.id, 'user_id': self.env.user.id})
        lead = self.config._process_lead_payload(lead_payload('6011')).lead_id
        self.assertEqual(lead.activity_ids.activity_type_id, activity_type)

    def test_queue_and_automatic_retry(self):
        log = self.config._enqueue_webhook_lead('6012', '555')
        self.assertEqual(log.state, 'pending')

        error = {'error': {'code': 2, 'message': 'Temporary error'}}
        with mock_graph(graph_response(error, status=500)):
            self.env['meta.lead.ads.config']._cron_process_queue()
        self.assertEqual(log.state, 'error')
        self.assertEqual(log.attempt_count, 1)

        with mock_graph(graph_response(lead_payload('6012'))):
            self.env['meta.lead.ads.config']._cron_process_queue()
        self.assertEqual(log.state, 'done')

        # a lead already imported is not queued again
        self.assertEqual(self.config._enqueue_webhook_lead('6012').state, 'done')

    def test_retry_stops_after_max_attempts(self):
        log = self.config._enqueue_webhook_lead('6013')
        log.attempt_count = 5
        log.state = 'error'
        with mock_graph() as mocked:
            self.env['meta.lead.ads.config']._cron_process_queue()
        mocked.assert_not_called()

    def test_token_check(self):
        self.config.app_id = '42'
        scopes = ['leads_retrieval', 'pages_manage_metadata', 'pages_show_list',
                  'pages_read_engagement', 'pages_manage_ads']
        ok = {'data': {'is_valid': True, 'expires_at': 0, 'scopes': scopes}}
        with mock_graph(graph_response(ok)) as mocked:
            self.config._check_token()
        self.assertEqual(self.config.token_status, 'valid')
        self.assertNotIn('appsecret_proof', mocked.call_args.kwargs['params'])

        missing = {'data': {'is_valid': True, 'expires_at': 1893456000, 'scopes': scopes[1:]}}
        with mock_graph(graph_response(missing)):
            self.config._check_token()
        self.assertEqual(self.config.token_status, 'invalid')
        self.assertIn('leads_retrieval', self.config.token_message)
        self.assertTrue(self.config.token_expires_at)

    def test_kpis(self):
        self.config._process_lead_payload(lead_payload('6014'))
        with mock_graph(graph_response({'error': {'code': 100, 'message': 'x'}}, status=400)):
            self.config._handle_webhook_lead('6015')
        self.config.invalidate_recordset()
        self.assertEqual(self.config.kpi_total, 1)
        self.assertEqual(self.config.kpi_today, 1)
        self.assertEqual(self.config.kpi_failed, 1)
        self.assertEqual(self.config.kpi_success_rate, 50.0)
