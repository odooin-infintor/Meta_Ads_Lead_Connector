from odoo import fields, models


class MetaLeadAdsForm(models.Model):
    _name = 'meta.lead.ads.form'
    _description = 'Meta Lead Ads Form'
    _order = 'config_id, name, id'

    name = fields.Char(required=True)
    config_id = fields.Many2one(
        'meta.lead.ads.config', string='Connection', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='config_id.company_id', store=True)
    meta_form_id = fields.Char(string='Meta Form ID', required=True, readonly=True)
    meta_status = fields.Char(string='Meta Status', readonly=True)
    import_enabled = fields.Boolean(
        string='Import Leads', default=True,
        help="Uncheck to ignore submissions of this form (they are logged as Ignored).")
    # Empty values fall back to the connection defaults.
    import_as = fields.Selection(
        [('lead', 'Lead'), ('opportunity', 'Opportunity')], string='Import As',
        help="Leave empty to use the connection default.")
    team_id = fields.Many2one('crm.team', string='Sales Team')
    user_id = fields.Many2one('res.users', string='Salesperson', domain=[('share', '=', False)])
    tag_ids = fields.Many2many('crm.tag', string='Extra Tags')
    lead_ids = fields.One2many('crm.lead', 'mla_lead_form_id', string='Leads')
    lead_count = fields.Integer(compute='_compute_lead_count')

    _config_meta_form_uniq = models.Constraint(
        'UNIQUE(config_id, meta_form_id)',
        "This Meta form is already registered for this connection.",
    )

    def _compute_lead_count(self):
        counts = dict(self.env['crm.lead'].with_context(active_test=False)._read_group(
            [('mla_lead_form_id', 'in', self.ids)], ['mla_lead_form_id'], ['__count']))
        for form in self:
            form.lead_count = counts.get(form, 0)

    def action_view_leads(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('meta_lead_ads_connector.meta_lead_ads_crm_lead_action')
        action['domain'] = [('mla_lead_form_id', '=', self.id)]
        return action
