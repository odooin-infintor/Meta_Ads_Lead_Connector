from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class MetaLeadAdsMapping(models.Model):
    _name = 'meta.lead.ads.mapping'
    _description = 'Meta Lead Ads Field Mapping'
    _order = 'config_id, id'

    config_id = fields.Many2one(
        'meta.lead.ads.config', string='Connection', required=True, index=True, ondelete='cascade')
    meta_field = fields.Char(
        string='Meta Field Key', required=True,
        help="Question key as sent by Meta in field_data, e.g. 'budget' or 'what_is_your_budget?'.")
    field_id = fields.Many2one(
        'ir.model.fields', string='CRM Field', required=True, ondelete='cascade',
        domain=[('model', '=', 'crm.lead'), ('ttype', 'in', ('char', 'text')), ('store', '=', True)])

    _config_meta_field_uniq = models.Constraint(
        'UNIQUE(config_id, meta_field)',
        "Each Meta field can only be mapped once per connection.",
    )

    @api.constrains('field_id')
    def _check_field_id(self):
        for line in self:
            field = line.field_id
            if (field.model != 'crm.lead' or field.ttype not in ('char', 'text') or not field.store
                    or field.name.startswith('mla_')):
                raise ValidationError(_("'%s' cannot be used as a mapping target.", field.name))
