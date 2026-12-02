{
    'name': 'Meta Lead Ads Connector: Facebook & Instagram CRM',
    'summary': 'Facebook & Instagram Lead Ads, straight into your Odoo CRM pipeline: in seconds, assigned, tagged and ready to sell.',
    'description': """
    Meta Lead Ads Connector
    =======================
    Import Facebook and Instagram Lead Ads into Odoo CRM:
    
    * Real-time import through the Meta ``leadgen`` webhook (signature verified, queued)
    * Polling-only mode for servers without a public URL, plus polling as a fallback
    * Automatic contact creation and duplicate detection by email / phone
    * Per-form settings (import on/off, lead or opportunity, team, salesperson, tags)
    * Custom mapping of form questions to CRM fields
    * Campaign, ad set, ad, platform and UTM tracking on each lead
    * KPI dashboard and reports by day, form, campaign and platform
    * Import logs with automatic and manual retry, daily token check
    """,
    'price': 99,
    'currency': 'USD',
    'version': '19.0.1.0.1',
    'category': 'Sales/CRM',
    "author": "Infintor Solutions",
    "license": "Other proprietary",
    'depends': ['crm', 'utm', 'mail'],
    'external_dependencies': {'python': ['requests']},
    'data': [
        'security/ir.model.access.csv',
        'security/meta_lead_ads_security.xml',
        'data/ir_cron.xml',
        'views/meta_lead_ads_config_views.xml',
        'views/meta_lead_ads_form_views.xml',
        'views/meta_lead_ads_log_views.xml',
        'views/crm_lead_views.xml',
        'views/meta_lead_ads_menus.xml',
    ],
    'images': ['static/description/banner.png'],
    'installable': True,
    'application': False,
}
