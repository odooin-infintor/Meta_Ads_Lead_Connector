from odoo import fields, models


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    mla_lead_id = fields.Char(
        string='Meta Lead ID', readonly=True, copy=False, index='btree_not_null')
    mla_form_id = fields.Char(string='Meta Form ID', readonly=True, copy=False)
    mla_lead_form_id = fields.Many2one(
        'meta.lead.ads.form', string='Meta Lead Form', readonly=True, copy=False,
        index='btree_not_null', ondelete='set null')
    mla_platform = fields.Selection(
        [('facebook', 'Facebook'), ('instagram', 'Instagram'), ('other', 'Other')],
        string='Meta Platform', readonly=True, copy=False)
    mla_is_organic = fields.Boolean(string='Organic Lead', readonly=True, copy=False)
    mla_campaign_name = fields.Char(string='Meta Campaign', readonly=True, copy=False)
    mla_adset_name = fields.Char(string='Meta Ad Set', readonly=True, copy=False)
    mla_ad_name = fields.Char(string='Meta Ad', readonly=True, copy=False)
    mla_config_id = fields.Many2one(
        'meta.lead.ads.config', string='Meta Connection', readonly=True, copy=False,
        ondelete='set null')
    mla_log_count = fields.Integer(
        string='Meta Logs', compute='_compute_mla_log_count', groups='sales_team.group_sale_manager')

    def _compute_mla_log_count(self):
        counts = dict(self.env['meta.lead.ads.log']._read_group(
            [('lead_id', 'in', self.ids)], ['lead_id'], ['__count']))
        for lead in self:
            lead.mla_log_count = counts.get(lead, 0)

    def action_view_mla_logs(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('meta_lead_ads_connector.meta_lead_ads_log_action')
        action['domain'] = [('lead_id', '=', self.id)]
        return action
