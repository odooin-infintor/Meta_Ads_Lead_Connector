{
    'name': 'Facebook & Instagram Lead Ads Connector for CRM',
    'summary': 'Auto-import Facebook & Instagram Lead Ads into CRM with field mapping, UTM tracking and webhooks.',
    # 'name': 'Meta Lead Ads Connector: Facebook & Instagram Leads to Odoo CRM',
    # 'summary': 'Real-time Facebook and Instagram Lead Ads sync to Odoo CRM with webhook, '
    #            'field mapping and campaign tracking.',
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
    'version': '19.0.1.0.0',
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
