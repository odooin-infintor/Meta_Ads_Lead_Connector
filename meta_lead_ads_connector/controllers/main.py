import hashlib
import hmac
import json
import logging

from odoo import SUPERUSER_ID, http
from odoo.http import request

_logger = logging.getLogger(__name__)


class MetaLeadAdsWebhook(http.Controller):

    @http.route('/meta_lead_ads/webhook', type='http', auth='public', methods=['GET', 'POST'],
                csrf=False, save_session=False)
    def meta_lead_ads_webhook(self, **kwargs):
        if request.httprequest.method == 'GET':
            return self._meta_handshake(kwargs)
        return self._meta_receive()

    @staticmethod
    def _text_response(body, status=200):
        return request.make_response(body, headers=[('Content-Type', 'text/plain')], status=status)

    @staticmethod
    def _configs():
        return request.env(user=SUPERUSER_ID)['meta.lead.ads.config'].search([])

    def _meta_handshake(self, params):
        token = params.get('hub.verify_token') or ''
        if params.get('hub.mode') == 'subscribe' and token:
            for config in self._configs():
                if config.verify_token and hmac.compare_digest(config.verify_token.encode(), token.encode()):
                    return self._text_response(params.get('hub.challenge') or '')
        _logger.warning("Meta Lead Ads: webhook verification rejected")
        return self._text_response('Forbidden', status=403)

    @staticmethod
    def _signature_ok(raw_body, signature, app_secret):
        if not signature.startswith('sha256='):
            return False
        expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected.encode(), signature[len('sha256='):].encode())

    def _meta_receive(self):
        raw_body = request.httprequest.get_data()
        signature = request.httprequest.headers.get('X-Hub-Signature-256', '')
        # Verify the signature before reading anything from the payload.
        trusted = self._configs().filtered(
            lambda c: c.app_secret and self._signature_ok(raw_body, signature, c.app_secret))
        if not trusted:
            _logger.warning("Meta Lead Ads: webhook signature mismatch")
            return self._text_response('Forbidden', status=403)

        try:
            data = json.loads(raw_body)
        except ValueError:
            _logger.warning("Meta Lead Ads: webhook body is not valid JSON")
            return self._text_response('OK')
        if not isinstance(data, dict):
            return self._text_response('OK')

        for entry in data.get('entry') or []:
            page_id = str(entry.get('id') or '')
            config = trusted.filtered(lambda c: c.page_id == page_id)[:1]
            if not config:
                _logger.info("Meta Lead Ads: no connection matches page %s", page_id)
                continue
            if config.sync_mode == 'polling':
                continue
            for change in entry.get('changes') or []:
                if change.get('field') != 'leadgen':
                    continue
                value = change.get('value') or {}
                leadgen_id = value.get('leadgen_id')
                if not leadgen_id:
                    continue
                # Only queue here: the import runs in the queue cron so Meta gets a fast 200.
                try:
                    config._enqueue_webhook_lead(str(leadgen_id), value.get('form_id'))
                except Exception:  # noqa: BLE001 - always acknowledge, the log keeps the error
                    _logger.exception("Meta Lead Ads: could not queue webhook lead %s", leadgen_id)
        return self._text_response('OK')
