import json

from odoo import fields, models


class MetaLeadAdsLog(models.Model):
    _name = 'meta.lead.ads.log'
    _description = 'Meta Lead Ads Import Log'
    _order = 'create_date desc, id desc'
    _rec_name = 'mla_lead_id'

    config_id = fields.Many2one(
        'meta.lead.ads.config', string='Connection', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='config_id.company_id', store=True)
    # The UNIQUE constraint below also creates the index used for duplicate lookups.
    mla_lead_id = fields.Char(string='Meta Lead ID', required=True, readonly=True)
    form_id = fields.Char(string='Form ID', readonly=True)
    state = fields.Selection(
        [('pending', 'Pending'), ('done', 'Created'), ('duplicate', 'Duplicate'),
         ('ignored', 'Ignored'), ('error', 'Error')],
        string='Status', required=True, default='pending', readonly=True, index=True)
    error = fields.Text(readonly=True)
    attempt_count = fields.Integer(string='Failed Attempts', readonly=True)
    payload = fields.Text(string='Payload (JSON)', readonly=True)
    lead_id = fields.Many2one('crm.lead', string='CRM Lead', readonly=True, index='btree_not_null',
                              ondelete='set null')

    _mla_lead_id_uniq = models.Constraint(
        'UNIQUE(mla_lead_id)',
        "A log already exists for this Meta lead.",
    )

    def _retry(self):
        """Re-import from the stored payload, or re-fetch the lead from Meta if it has no answers."""
        self.ensure_one()
        try:
            payload = json.loads(self.payload or '{}')
        except ValueError:
            payload = {}
        if isinstance(payload, dict) and payload.get('field_data'):
            return self.config_id._process_lead_payload(payload)
        return self.config_id._handle_webhook_lead(self.mla_lead_id)

    def action_retry(self):
        for log in self.filtered(lambda log: log.state in ('pending', 'error')):
            log._retry()
        return True
