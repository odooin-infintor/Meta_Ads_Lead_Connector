import hashlib
import hmac
import json
import logging
import secrets
from datetime import datetime, time, timedelta, timezone

import requests
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command, Domain
from odoo.tools import email_normalize

_logger = logging.getLogger(__name__)

MANAGER_GROUP = 'sales_team.group_sale_manager'
GRAPH_BASE_URL = 'https://graph.facebook.com'
GRAPH_TIMEOUT = 20
WEBHOOK_ROUTE = '/meta_lead_ads/webhook'
MAX_ATTEMPTS = 5
LEAD_FIELDS = ','.join([
    'id', 'created_time', 'ad_id', 'ad_name', 'adset_id', 'adset_name', 'campaign_id',
    'campaign_name', 'form_id', 'field_data', 'platform', 'is_organic',
])
REQUIRED_SCOPES = {'leads_retrieval', 'pages_manage_metadata', 'pages_show_list',
                   'pages_read_engagement', 'pages_manage_ads'}
# Meta standard question key -> crm.lead field; the first key found wins.
STANDARD_FIELD_MAP = {
    'email': 'email_from',
    'work_email': 'email_from',
    'phone_number': 'phone',
    'work_phone_number': 'phone',
    'company_name': 'partner_name',
    'job_title': 'function',
    'street_address': 'street',
    'city': 'city',
    'zip_code': 'zip',
    'post_code': 'zip',
    'website': 'website',
}
NAME_KEYS = {'full_name', 'first_name', 'last_name'}
LOCATION_KEYS = {'country', 'state', 'province'}
PLATFORM_MAP = {'fb': 'facebook', 'facebook': 'facebook', 'ig': 'instagram', 'instagram': 'instagram'}
FINAL_STATES = ('done', 'duplicate', 'ignored')


class MetaLeadAdsConfig(models.Model):
    _name = 'meta.lead.ads.config'
    _description = 'Meta Lead Ads Connection'
    _inherit = ['mail.thread']
    _order = 'name, id'
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one(
        'res.company', string='Company', required=True, default=lambda self: self.env.company)
    page_id = fields.Char(string='Facebook Page ID', required=True, tracking=True)
    app_id = fields.Char(
        string='App ID', help="Optional. Enables the detailed token check (expiry date and permissions).")
    page_access_token = fields.Char(
        string='Page Access Token', groups=MANAGER_GROUP, copy=False,
        help="Long-lived Page access token with the leads_retrieval permission.")
    app_secret = fields.Char(
        string='App Secret', groups=MANAGER_GROUP, copy=False,
        help="Used to sign Graph API calls (appsecret_proof) and to verify webhook signatures.")
    graph_version = fields.Char(string='Graph API Version', required=True, default='v27.0')
    verify_token = fields.Char(
        string='Verify Token', groups=MANAGER_GROUP, copy=False, required=True,
        default=lambda self: secrets.token_urlsafe(32),
        help="Paste this value in the Meta App webhook configuration.")
    webhook_url = fields.Char(string='Webhook Callback URL', compute='_compute_webhook_url')
    sync_mode = fields.Selection(
        [('webhook', 'Webhook (real-time)'), ('polling', 'Polling only')],
        string='Sync Mode', required=True, default='webhook', tracking=True,
        help="Webhook: Meta pushes new leads instantly and polling recovers missed ones.\n"
             "Polling only: no public URL needed, leads are fetched by the scheduled job.")

    # CRM defaults
    import_as = fields.Selection(
        [('lead', 'Lead'), ('opportunity', 'Opportunity')],
        string='Import As', required=True, default='lead')
    team_id = fields.Many2one('crm.team', string='Sales Team', check_company=True)
    user_id = fields.Many2one('res.users', string='Salesperson', domain=[('share', '=', False)])
    source_id = fields.Many2one('utm.source', string='Source')
    tag_ids = fields.Many2many('crm.tag', string='Tags')
    create_partner = fields.Boolean(
        string='Create Contact', default=True,
        help="Link each lead to a contact, reusing an existing contact with the same email.")
    duplicate_action = fields.Selection(
        [('create', 'Always create a new lead'),
         ('note', 'Log answers on the existing lead'),
         ('skip', 'Skip the new lead')],
        string='When Email/Phone Exists', required=True, default='note',
        help="What to do when an open lead with the same email or phone already exists.")
    activity_type_id = fields.Many2one(
        'mail.activity.type', string='Follow-up Activity',
        domain="['|', ('res_model', '=', False), ('res_model', '=', 'crm.lead')]",
        help="Schedule this activity for the salesperson on every new lead.")
    mapping_ids = fields.One2many('meta.lead.ads.mapping', 'config_id', string='Field Mapping')
    form_ids = fields.One2many('meta.lead.ads.form', 'config_id', string='Lead Forms')

    # Status
    last_poll_ts = fields.Datetime(string='Last Poll', copy=False)
    last_poll_count = fields.Integer(string='Leads in Last Poll', copy=False, readonly=True)
    token_status = fields.Selection(
        [('unknown', 'Not Checked'), ('valid', 'Valid'), ('invalid', 'Invalid')],
        string='Token Status', default='unknown', copy=False, readonly=True, tracking=True)
    token_checked_at = fields.Datetime(string='Token Checked On', copy=False, readonly=True)
    token_expires_at = fields.Datetime(string='Token Expires On', copy=False, readonly=True)
    token_message = fields.Char(string='Token Details', copy=False, readonly=True)

    # KPIs
    log_count = fields.Integer(compute='_compute_kpis')
    form_count = fields.Integer(compute='_compute_kpis')
    kpi_total = fields.Integer(string='Leads Synced', compute='_compute_kpis')
    kpi_today = fields.Integer(string="Today's Leads", compute='_compute_kpis')
    kpi_failed = fields.Integer(string='Failed Leads', compute='_compute_kpis')
    kpi_success_rate = fields.Float(string='Success Rate (%)', compute='_compute_kpis', digits=(16, 1))

    _page_company_uniq = models.Constraint(
        'UNIQUE(page_id, company_id)',
        "This Facebook Page is already connected for this company.",
    )

    def _compute_webhook_url(self):
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        for config in self:
            config.webhook_url = base_url.rstrip('/') + WEBHOOK_ROUTE

    def _compute_kpis(self):
        Log = self.env['meta.lead.ads.log']
        domain = [('config_id', 'in', self.ids)]
        today = datetime.combine(fields.Date.context_today(self), time.min)
        by_state = {
            (config.id, state): count
            for config, state, count in Log._read_group(domain, ['config_id', 'state'], ['__count'])
        }
        today_done = dict(Log._read_group(
            domain + [('state', '=', 'done'), ('create_date', '>=', today)], ['config_id'], ['__count']))
        forms = dict(self.env['meta.lead.ads.form']._read_group(domain, ['config_id'], ['__count']))
        for config in self:
            counts = {state: by_state.get((config.id, state), 0)
                      for state in ('pending', 'done', 'duplicate', 'ignored', 'error')}
            processed = counts['done'] + counts['duplicate'] + counts['error']
            config.log_count = sum(counts.values())
            config.form_count = forms.get(config, 0)
            config.kpi_total = counts['done']
            config.kpi_today = today_done.get(config, 0)
            config.kpi_failed = counts['error']
            config.kpi_success_rate = (
                100.0 * (counts['done'] + counts['duplicate']) / processed if processed else 0.0)

    # ------------------------------------------------------------------
    # Graph API helpers
    # ------------------------------------------------------------------

    def _graph_request(self, method, path, params=None, data=None, auth=True, token=None, files=None):
        """Call the Graph API with the Page token, or with ``token`` (e.g. an ads System User token)."""
        self.ensure_one()
        config = self.sudo()
        params = dict(params or {})
        if auth:
            token = token or config.page_access_token
            if not token or not config.app_secret:
                raise UserError(_("Set the access token and App Secret on '%s' first.", config.name))
            credentials = {
                'access_token': token,
                'appsecret_proof': hmac.new(
                    config.app_secret.encode(), token.encode(), hashlib.sha256,
                ).hexdigest(),
            }
            if method == 'GET':
                params.update(credentials)
            else:
                data = {**(data or {}), **credentials}
        url = f"{GRAPH_BASE_URL}/{config.graph_version.strip('/')}/{path.lstrip('/')}"
        try:
            response = requests.request(
                method, url, params=params, data=data, files=files, timeout=GRAPH_TIMEOUT)
        except requests.exceptions.RequestException as e:
            # Only the exception class is reported: its text can contain the URL with the token.
            _logger.warning("Meta Graph API %s %s unreachable (%s)", method, path, type(e).__name__)
            raise UserError(_("Could not reach the Meta Graph API (%s).", type(e).__name__)) from None
        try:
            result = response.json()
        except ValueError:
            result = {}
        error = result.get('error') if isinstance(result, dict) else None
        if not response.ok or error:
            error = error or {}
            code = error.get('code', response.status_code)
            message = error.get('error_user_msg') or error.get('message') or response.reason or _("Unknown error")
            if error.get('fbtrace_id'):
                message = f"{message} (trace {error['fbtrace_id']})"
            _logger.warning("Meta Graph API error on %s %s: [%s] %s", method, path, code, message)
            raise UserError(_("Meta Graph API error %(code)s: %(message)s", code=code, message=message))
        return result

    def _graph_get(self, path, params=None):
        return self._graph_request('GET', path, params=params)

    def _graph_paginate(self, path, params=None):
        """Yield every item of a cursor-paginated Graph API edge."""
        params = {'limit': 100, **(params or {})}
        while True:
            result = self._graph_get(path, params)
            yield from result.get('data', [])
            paging = result.get('paging') or {}
            after = (paging.get('cursors') or {}).get('after')
            if not paging.get('next') or not after:
                return
            params['after'] = after

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------

    def _notify(self, message, notif_type='success'):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Meta Lead Ads"),
                'message': message,
                'type': notif_type,
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_test_connection(self):
        self.ensure_one()
        page = self._graph_get(self.page_id, {'fields': 'id,name'})
        return self._notify(_("Connected to Facebook Page '%(name)s' (%(id)s).",
                              name=page.get('name'), id=page.get('id')))

    def action_subscribe_page(self):
        self.ensure_one()
        result = self._graph_request(
            'POST', f'{self.page_id}/subscribed_apps', data={'subscribed_fields': 'leadgen'})
        if not result.get('success'):
            raise UserError(_("Meta did not confirm the Page subscription."))
        return self._notify(_("Page subscribed to leadgen webhooks."))

    def action_fetch_leads(self):
        self.ensure_one()
        count = self._poll_leads()
        return self._notify(_("%s new lead(s) imported.", count))

    def action_sync_forms(self):
        self.ensure_one()
        forms = self._sync_forms()
        return self._notify(_("%s lead form(s) synchronized.", len(forms)))

    def action_check_token(self):
        self.ensure_one()
        self._check_token()
        notif_type = 'success' if self.token_status == 'valid' else 'danger'
        return self._notify(self.token_message, notif_type)

    def action_view_logs(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('meta_lead_ads_connector.meta_lead_ads_log_action')
        action['domain'] = [('config_id', '=', self.id)]
        action['context'] = {'default_config_id': self.id}
        return action

    def action_view_failed_logs(self):
        action = self.action_view_logs()
        action['domain'] += [('state', '=', 'error')]
        return action

    def action_view_forms(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('meta_lead_ads_connector.meta_lead_ads_form_action')
        action['domain'] = [('config_id', '=', self.id)]
        action['context'] = {'default_config_id': self.id}
        return action

    def action_view_leads(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('meta_lead_ads_connector.meta_lead_ads_crm_lead_action')
        action['domain'] = [('mla_config_id', '=', self.id)]
        return action

    # ------------------------------------------------------------------
    # Token check and forms
    # ------------------------------------------------------------------

    def _check_token(self):
        """Validate the Page token. With an App ID, also read expiry and granted scopes."""
        for config in self:
            vals = {'token_checked_at': fields.Datetime.now(), 'token_expires_at': False}
            try:
                if config.app_id:
                    secret = config.sudo().app_secret or ''
                    info = config._graph_request('GET', 'debug_token', auth=False, params={
                        'input_token': config.sudo().page_access_token or '',
                        'access_token': f'{config.app_id}|{secret}',
                    }).get('data') or {}
                    missing = REQUIRED_SCOPES - set(info.get('scopes') or [])
                    if info.get('expires_at'):
                        vals['token_expires_at'] = datetime.fromtimestamp(
                            info['expires_at'], tz=timezone.utc).replace(tzinfo=None)
                    if not info.get('is_valid'):
                        vals.update(token_status='invalid', token_message=_("Meta reports the token as invalid."))
                    elif missing:
                        vals.update(token_status='invalid', token_message=_(
                            "Missing permissions: %s", ', '.join(sorted(missing))))
                    else:
                        vals.update(token_status='valid', token_message=_("Token is valid with all permissions."))
                else:
                    config._graph_get(config.page_id, {'fields': 'id'})
                    vals.update(token_status='valid', token_message=_("Token is valid."))
            except UserError as e:
                vals.update(token_status='invalid', token_message=str(e))
            was_valid = config.token_status != 'invalid'
            config.write(vals)
            if vals['token_status'] == 'invalid' and was_valid:
                config.message_post(body=_("Meta token check failed: %s", vals['token_message']))

    def _sync_forms(self):
        self.ensure_one()
        Form = self.env['meta.lead.ads.form'].sudo()
        forms = Form
        for item in self._graph_paginate(f'{self.page_id}/leadgen_forms', {'fields': 'id,name,status'}):
            form = Form.search([('config_id', '=', self.id), ('meta_form_id', '=', item['id'])], limit=1)
            vals = {'name': item.get('name') or item['id'], 'meta_status': item.get('status')}
            if form:
                form.write(vals)
            else:
                form = Form.create({'config_id': self.id, 'meta_form_id': item['id'], **vals})
            forms |= form
        return forms

    def _get_or_create_form(self, meta_form_id):
        self.ensure_one()
        if not meta_form_id:
            return self.env['meta.lead.ads.form']
        Form = self.env['meta.lead.ads.form'].sudo()
        form = Form.search([('config_id', '=', self.id), ('meta_form_id', '=', meta_form_id)], limit=1)
        if not form:
            try:
                name = self._graph_get(meta_form_id, {'fields': 'name'}).get('name')
            except UserError:
                name = False
            form = Form.create({'config_id': self.id, 'meta_form_id': meta_form_id,
                                'name': name or _("Form %s", meta_form_id)})
        return form

    # ------------------------------------------------------------------
    # Webhook queue and import
    # ------------------------------------------------------------------

    def _get_log(self, lead_ref):
        return self.env['meta.lead.ads.log'].sudo().search([('mla_lead_id', '=', lead_ref)], limit=1)

    def _is_lead_final(self, lead_ref):
        return self._get_log(lead_ref).state in FINAL_STATES

    def _write_log(self, lead_ref, vals):
        """Create or update the unique log of a Meta lead."""
        self.ensure_one()
        vals = {'config_id': self.id, **vals}
        log = self._get_log(lead_ref)
        if log:
            log.write(vals)
        else:
            log = self.env['meta.lead.ads.log'].sudo().create({'mla_lead_id': lead_ref, **vals})
        return log

    def _enqueue_webhook_lead(self, leadgen_id, form_id=False):
        """Store a webhook notification as a pending log and wake up the queue cron."""
        self.ensure_one()
        leadgen_id = str(leadgen_id)
        log = self._get_log(leadgen_id)
        if log.state in FINAL_STATES:
            return log
        log = self._write_log(leadgen_id, {'state': 'pending', 'form_id': form_id or log.form_id})
        self.env.ref('meta_lead_ads_connector.cron_meta_lead_ads_process_queue')._trigger()
        return log

    def _handle_webhook_lead(self, leadgen_id):
        self.ensure_one()
        leadgen_id = str(leadgen_id)
        log = self._get_log(leadgen_id)
        if log.state in FINAL_STATES:
            return log
        try:
            payload = self._graph_get(leadgen_id, {'fields': LEAD_FIELDS})
        except UserError as e:
            return self._write_log(leadgen_id, {
                'state': 'error', 'error': str(e), 'attempt_count': log.attempt_count + 1})
        return self._process_lead_payload(payload)

    def _process_lead_payload(self, payload):
        self.ensure_one()
        lead_ref = str(payload.get('id') or '')
        if not lead_ref:
            _logger.warning("Meta Lead Ads: payload without lead id ignored (config %s)", self.id)
            return self.env['meta.lead.ads.log']
        log = self._get_log(lead_ref)
        if log.state in FINAL_STATES:
            return log
        log_vals = {'form_id': payload.get('form_id'), 'payload': json.dumps(payload, indent=2)}
        try:
            with self.env.cr.savepoint():
                form = self._get_or_create_form(payload.get('form_id'))
                if form and not form.import_enabled:
                    return self._write_log(lead_ref, {
                        **log_vals, 'state': 'ignored', 'error': _("Import is disabled for this form.")})
                vals = self._prepare_lead_vals(payload, form)
                existing = self._find_existing_lead(vals)
                if existing and self.duplicate_action != 'create':
                    if self.duplicate_action == 'note':
                        existing.message_post(body=self._answers_html(payload, _("New Meta Lead Ads submission:")))
                    return self._write_log(lead_ref, {
                        **log_vals, 'state': 'duplicate', 'error': False, 'lead_id': existing.id})
                if self.create_partner:
                    vals['partner_id'] = self._find_or_create_partner(vals).id
                lead = self.env['crm.lead'].sudo().with_company(self.company_id).create(vals)
                if self.activity_type_id and lead.user_id:
                    lead.activity_schedule(
                        activity_type_id=self.activity_type_id.id, user_id=lead.user_id.id,
                        summary=_("Follow up Meta lead"))
        except Exception as e:  # noqa: BLE001 - any failure must end up in a retryable log
            _logger.exception("Meta Lead Ads: could not import lead %s", lead_ref)
            return self._write_log(lead_ref, {
                **log_vals, 'state': 'error', 'error': str(e), 'attempt_count': log.attempt_count + 1})
        return self._write_log(lead_ref, {**log_vals, 'state': 'done', 'error': False, 'lead_id': lead.id})

    @api.model
    def _parse_field_data(self, field_data):
        """Return an ordered {question key: answer} dict from Meta's field_data."""
        answers = {}
        for item in field_data or []:
            key = (item.get('name') or '').strip()
            value = ', '.join(str(v) for v in item.get('values') or [] if v not in (None, ''))
            if key and value:
                answers[key] = value
        return answers

    def _answers_html(self, payload, title):
        answers = self._parse_field_data(payload.get('field_data'))
        rows = Markup().join(
            Markup('<li><strong>%s:</strong> %s</li>') % (key, value) for key, value in answers.items())
        return Markup('<p>%s</p><ul>%s</ul>') % (title, rows)

    def _prepare_lead_vals(self, payload, form=False):
        self.ensure_one()
        form = form or self.env['meta.lead.ads.form']
        answers = self._parse_field_data(payload.get('field_data'))
        vals = {}
        used = set()

        for key, fname in STANDARD_FIELD_MAP.items():
            if key in answers:
                vals.setdefault(fname, answers[key])
                used.add(key)

        contact_name = answers.get('full_name') or ' '.join(
            filter(None, [answers.get('first_name'), answers.get('last_name')]))
        used |= NAME_KEYS & answers.keys()
        if contact_name:
            vals['contact_name'] = contact_name

        vals.update(self._prepare_location_vals(answers))
        used |= LOCATION_KEYS & answers.keys()

        for line in self.mapping_ids:
            key = (line.meta_field or '').strip()
            if key in answers and line.field_id:
                vals[line.field_id.name] = answers[key]
                used.add(key)

        extra = [(key, value) for key, value in answers.items() if key not in used]
        if extra:
            rows = Markup().join(
                Markup('<li><strong>%s:</strong> %s</li>') % (key, value) for key, value in extra)
            vals['description'] = Markup('<p>%s</p><ul>%s</ul>') % (_("Lead Ads form answers:"), rows)

        lead_ref = str(payload['id'])
        campaign_name = (payload.get('campaign_name') or '').strip()
        title = contact_name or vals.get('email_from') or _("Meta Lead %s", lead_ref)
        vals['name'] = f"{title} - {campaign_name}" if campaign_name else title
        UtmMixin = self.env['utm.mixin'].sudo()
        if campaign_name:
            vals['campaign_id'] = UtmMixin._find_or_create_record('utm.campaign', campaign_name).id

        platform = PLATFORM_MAP.get((payload.get('platform') or '').lower(), 'other' if payload.get('platform') else False)
        if platform in ('facebook', 'instagram'):
            vals['medium_id'] = UtmMixin._find_or_create_record('utm.medium', platform.capitalize()).id

        vals.update({
            'type': form.import_as or self.import_as,
            'company_id': self.company_id.id,
            'team_id': (form.team_id or self.team_id).id or False,
            'user_id': (form.user_id or self.user_id).id or False,
            'source_id': self.source_id.id or False,
            'tag_ids': [Command.set((self.tag_ids | form.tag_ids).ids)],
            'mla_lead_id': lead_ref,
            'mla_form_id': payload.get('form_id') or False,
            'mla_lead_form_id': form.id or False,
            'mla_platform': platform,
            'mla_is_organic': bool(payload.get('is_organic')),
            'mla_campaign_name': campaign_name or False,
            'mla_adset_name': payload.get('adset_name') or False,
            'mla_ad_name': payload.get('ad_name') or False,
            'mla_config_id': self.id,
        })
        return vals

    @api.model
    def _prepare_location_vals(self, answers):
        vals = {}
        country = False
        if answers.get('country'):
            name = answers['country'].strip()
            country = self.env['res.country'].search(
                ['|', ('code', '=ilike', name), ('name', '=ilike', name)], limit=1)
            vals['country_id'] = country.id or False
        state_name = (answers.get('state') or answers.get('province') or '').strip()
        if state_name:
            domain = ['|', ('code', '=ilike', state_name), ('name', '=ilike', state_name)]
            if country:
                domain = [('country_id', '=', country.id)] + domain
            vals['state_id'] = self.env['res.country.state'].search(domain, limit=1).id or False
        return {key: value for key, value in vals.items() if value}

    def _find_existing_lead(self, vals):
        """Return an open lead of the same company with the same email or phone."""
        self.ensure_one()
        conditions = []
        email = email_normalize(vals.get('email_from') or '')
        if email:
            conditions.append([('email_normalized', '=', email)])
        if vals.get('phone'):
            Lead = self.env['crm.lead']
            sanitized = Lead._phone_format(number=vals['phone'], country=self.company_id.country_id)
            conditions.append([('phone_sanitized', '=', sanitized)] if sanitized else [('phone', '=', vals['phone'])])
        if not conditions:
            return self.env['crm.lead']
        domain = Domain.OR(conditions) & Domain([
            ('company_id', 'in', [self.company_id.id, False]),
            ('active', '=', True),
            ('probability', '<', 100),
        ])
        return self.env['crm.lead'].sudo().search(domain, order='id desc', limit=1)

    def _find_or_create_partner(self, vals):
        self.ensure_one()
        Partner = self.env['res.partner'].sudo().with_company(self.company_id)
        email = email_normalize(vals.get('email_from') or '')
        if email:
            partner = Partner.search([
                ('email_normalized', '=', email),
                ('company_id', 'in', [self.company_id.id, False]),
            ], limit=1)
            if partner:
                return partner
        name = vals.get('contact_name') or vals.get('partner_name') or vals.get('email_from')
        if not name:
            return Partner
        return Partner.create({
            'name': name,
            'email': vals.get('email_from'),
            'phone': vals.get('phone'),
            'company_name': vals.get('partner_name') if vals.get('contact_name') else False,
            'function': vals.get('function'),
            'street': vals.get('street'),
            'city': vals.get('city'),
            'zip': vals.get('zip'),
            'country_id': vals.get('country_id'),
            'state_id': vals.get('state_id'),
            'website': vals.get('website'),
            'company_id': self.company_id.id,
        })

    # ------------------------------------------------------------------
    # Polling and crons
    # ------------------------------------------------------------------

    def _poll_leads(self):
        """Sync the Page forms, then fetch leads created since the last poll."""
        self.ensure_one()
        start = fields.Datetime.now()
        since = self.last_poll_ts or (start - timedelta(hours=24))
        filtering = json.dumps([{
            'field': 'time_created',
            'operator': 'GREATER_THAN',
            'value': int(since.replace(tzinfo=timezone.utc).timestamp()),
        }])
        imported = 0
        for form in self._sync_forms().filtered('import_enabled'):
            leads = self._graph_paginate(
                f'{form.meta_form_id}/leads', {'fields': LEAD_FIELDS, 'filtering': filtering})
            for payload in leads:
                if self._is_lead_final(str(payload.get('id'))):
                    continue
                if self._process_lead_payload(payload).state == 'done':
                    imported += 1
        # Overlap the next window slightly so leads created during this run are not missed.
        self.write({'last_poll_ts': start - timedelta(seconds=60), 'last_poll_count': imported})
        return imported

    @api.model
    def _cron_poll_all(self):
        for config in self.search([]):
            try:
                with self.env.cr.savepoint():
                    count = config._poll_leads()
                _logger.info("Meta Lead Ads: %s lead(s) imported for connection %s", count, config.id)
            except Exception:  # noqa: BLE001 - one broken connection must not stop the others
                _logger.exception("Meta Lead Ads: polling failed for connection %s", config.id)

    @api.model
    def _cron_process_queue(self):
        """Import pending webhook leads and retry failed ones (up to MAX_ATTEMPTS)."""
        logs = self.env['meta.lead.ads.log'].sudo().search([
            ('config_id.active', '=', True),
            '|', ('state', '=', 'pending'),
            '&', ('state', '=', 'error'), ('attempt_count', '<', MAX_ATTEMPTS),
        ], order='id', limit=200)
        in_cron = bool(self.env.context.get('cron_id'))
        for log in logs:
            log._retry()
            if in_cron:
                self.env['ir.cron']._commit_progress(processed=1)

    @api.model
    def _cron_check_tokens(self):
        for config in self.search([]):
            try:
                config._check_token()
            except Exception:  # noqa: BLE001
                _logger.exception("Meta Lead Ads: token check failed for connection %s", config.id)
