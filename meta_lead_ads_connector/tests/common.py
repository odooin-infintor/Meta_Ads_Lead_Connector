from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from odoo.addons.meta_lead_ads_connector.models import meta_lead_ads_config

PAGE_ID = '1122334455'
APP_SECRET = 'test-app-secret'


def graph_response(payload, status=200):
    response = MagicMock()
    response.ok = status < 400
    response.status_code = status
    response.reason = 'OK' if status < 400 else 'Bad Request'
    response.json.return_value = payload
    return response


def lead_payload(lead_id='9001', **extra):
    payload = {
        'id': lead_id,
        'created_time': '2026-11-01T10:00:00+0000',
        'form_id': '555',
        'ad_id': '111',
        'ad_name': 'Ad A',
        'adset_id': '222',
        'adset_name': 'Adset A',
        'campaign_id': '333',
        'campaign_name': 'Meta Test Campaign',
        'platform': 'ig',
        'is_organic': False,
        'field_data': [
            {'name': 'email', 'values': ['jane@example.com']},
            {'name': 'phone_number', 'values': ['+15550001111']},
            {'name': 'first_name', 'values': ['Jane']},
            {'name': 'last_name', 'values': ['Doe']},
            {'name': 'company_name', 'values': ['Acme']},
            {'name': 'job_title', 'values': ['CTO']},
            {'name': 'city', 'values': ['Muscat']},
            {'name': 'zip_code', 'values': ['112']},
            {'name': 'budget', 'values': ['5000']},
            {'name': 'favorite_color', 'values': ['<b>blue</b>']},
        ],
    }
    payload.update(extra)
    return payload


@contextmanager
def mock_graph(*responses):
    """Patch requests.request used by the connector; each call pops the next response."""
    with patch.object(meta_lead_ads_config.requests, 'request',
                      side_effect=list(responses)) as mocked:
        yield mocked


class MetaLeadAdsCommon:

    @classmethod
    def _create_config(cls, env, **vals):
        config = env['meta.lead.ads.config'].create({
            'name': 'Test Page',
            'page_id': PAGE_ID,
            'page_access_token': 'test-page-token',
            'app_secret': APP_SECRET,
            'import_as': 'opportunity',
            # tests reuse the same email; duplicate detection has its own tests
            'duplicate_action': 'create',
            **vals,
        })
        # a known form avoids a Graph call to fetch its name
        env['meta.lead.ads.form'].create({'config_id': config.id, 'meta_form_id': '555', 'name': 'Test Form'})
        return config
