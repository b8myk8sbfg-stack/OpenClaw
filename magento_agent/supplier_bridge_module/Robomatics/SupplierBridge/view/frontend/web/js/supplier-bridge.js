define([
    'jquery',
    'domReady!'
], function ($) {
    'use strict';

    /**
     * Explicit "Check suppliers" CTA — never auto-calls OpenClaw.
     * SMC (async brands): poll job_id until portal returns; do not flash TBC mid-wait.
     */
    return function (config, element) {
        var $root = $(element);
        var $input = $root.find('.robomatics-supplier-bridge__input');
        var $status = $root.find('[data-role="status"]');
        var $card = $root.find('[data-role="card"]');
        var $checkBtn = $root.find('[data-action="check"]');
        // Use a non-jQuery-data attribute. jQuery .data('bridgeReady') reads
        // data-bridge-ready and would skip init if the fallback set that first.
        if (element.getAttribute('data-robomatics-bound') === '1') {
            return;
        }
        element.setAttribute('data-robomatics-bound', '1');
        var selectedBrand = (config.initialBrand || '').toUpperCase();
        var asyncBrands = (config.asyncBrands || ['SMC']).map(function (b) {
            return String(b || '').toUpperCase();
        });
        var maxPollMs = parseInt(config.maxPollMs, 10) || 300000;
        var pollTimer = null;
        var busy = false;
        var pollFailCount = 0;
        var maxPollFails = 8;

        function setStatus(text, isError, isWaiting) {
            if (!text) {
                $status.attr('hidden', true).text('').removeClass('is-error is-waiting');
                return;
            }
            $status.removeAttr('hidden')
                .toggleClass('is-error', !!isError)
                .toggleClass('is-waiting', !!isWaiting)
                .text(text);
        }

        function setBusy(isBusy) {
            busy = !!isBusy;
            $checkBtn.prop('disabled', busy);
            $root.toggleClass('is-busy', busy);
        }

        function hideCard() {
            $card.attr('hidden', true).empty();
        }

        function selectBrand(brand) {
            selectedBrand = (brand || '').toUpperCase();
            $root.find('.robomatics-supplier-bridge__chip').each(function () {
                var $chip = $(this);
                $chip.toggleClass('is-active', $chip.data('brand') === selectedBrand);
            });
        }

        if (selectedBrand) {
            selectBrand(selectedBrand);
        }

        $root.on('click', '.robomatics-supplier-bridge__chip', function () {
            if (busy) {
                return;
            }
            selectBrand($(this).data('brand'));
        });

        function resolveFormKey() {
            var fromInput = $('input[name="form_key"]').val();
            if (fromInput) {
                return fromInput;
            }
            var match = document.cookie.match(/(?:^|; )form_key=([^;]*)/);
            if (match && match[1]) {
                return decodeURIComponent(match[1]);
            }
            return config.formKey || '';
        }

        /**
         * Keep lookup/poll on the host the phone actually opened
         * (www vs apex) so Cloudflare/mobile never call localhost or a
         * cross-origin Magento base URL.
         */
        function resolveLookupUrl() {
            var raw = config.lookupUrl || '/supplierbridge/lookup/index/';
            try {
                var parsed = new URL(raw, window.location.href);
                return window.location.origin + parsed.pathname + parsed.search;
            } catch (e) {
                return raw;
            }
        }

        function clearPoll() {
            if (pollTimer) {
                clearTimeout(pollTimer);
                pollTimer = null;
            }
        }

        function postLookup(data) {
            return $.ajax({
                url: resolveLookupUrl(),
                type: 'POST',
                dataType: 'json',
                timeout: 25000,
                cache: false,
                data: $.extend({
                    form_key: resolveFormKey(),
                    qty: 1
                }, data || {})
            });
        }

        function finishWithError(message) {
            clearPoll();
            setBusy(false);
            hideCard();
            setStatus(message, true, false);
        }

        function isServiceFailure(resp) {
            var notes = String((resp && resp.notes) || '').toLowerCase();
            if (!notes) {
                return false;
            }
            return notes.indexOf('unavailable') !== -1
                || notes.indexOf('service error') !== -1
                || notes.indexOf('not configured') !== -1
                || notes.indexOf('unexpected supplier') !== -1
                || notes.indexOf('unknown or expired supplier job') !== -1
                || notes.indexOf('missing supplier job') !== -1
                || notes.indexOf('lookup error') !== -1
                || notes.indexOf('did not start') !== -1;
        }

        function schedulePoll(resp, startedAt) {
            var waitMs = parseInt(resp.poll_after_ms, 10) || 1500;
            setStatus(
                resp.notes || 'Checking SMC dealer portal — please wait.',
                false,
                true
            );
            hideCard();
            clearPoll();
            pollTimer = setTimeout(function () {
                postLookup({
                    job_id: resp.job_id,
                    query: resp.part || $.trim($input.val() || ''),
                    brand: selectedBrand
                }).done(function (next) {
                    pollFailCount = 0;
                    handleResponse(next || {}, startedAt);
                }).fail(function () {
                    pollFailCount += 1;
                    if (pollFailCount <= maxPollFails && (Date.now() - startedAt) <= maxPollMs) {
                        setStatus(
                            'Still checking SMC dealer portal — retrying…',
                            false,
                            true
                        );
                        hideCard();
                        schedulePoll(resp, startedAt);
                        return;
                    }
                    finishWithError(
                        'Lookup failed while waiting for the SMC portal. Please try Check suppliers again, or use WhatsApp.'
                    );
                });
            }, waitMs);
        }

        function handleResponse(resp, startedAt) {
            resp = resp || {};
            var status = resp.status || 'needs_quote';

            if (status === 'in_progress') {
                if (!resp.job_id) {
                    finishWithError(
                        'SMC lookup started without a job id. Please try Check suppliers again, or use WhatsApp.'
                    );
                    return;
                }
                var elapsed = Date.now() - startedAt;
                if (elapsed > maxPollMs) {
                    finishWithError(
                        'SMC portal is still working after a long wait. Try Check suppliers again, or continue on WhatsApp.'
                    );
                    return;
                }
                schedulePoll(resp, startedAt);
                return;
            }

            setBusy(false);
            clearPoll();
            renderCard(resp);
        }

        $root.on('click', '[data-action="check"]', function () {
            if (busy) {
                return;
            }
            var query = $.trim($input.val() || '');
            if (!query) {
                setStatus('Enter a part number.', true);
                return;
            }
            if (!selectedBrand) {
                setStatus('Select a brand chip first (SMC / Parker / Burkert / Markem).', true);
                return;
            }

            clearPoll();
            pollFailCount = 0;
            setBusy(true);
            hideCard();

            var isAsync = asyncBrands.indexOf(selectedBrand) !== -1;
            setStatus(
                isAsync
                    ? 'Checking SMC dealer portal — please wait.'
                    : 'Checking suppliers…',
                false,
                isAsync
            );

            var startedAt = Date.now();
            postLookup({
                query: query,
                brand: selectedBrand
            }).done(function (resp) {
                handleResponse(resp || {}, startedAt);
            }).fail(function () {
                finishWithError('Lookup failed. Please use WhatsApp for a quote.');
            });
        });

        function renderCard(resp) {
            var brand = resp.brand || selectedBrand || 'UNKNOWN';
            var part = resp.part || $.trim($input.val() || '');
            var price = resp.price_rm;
            var lt = resp.lead_time;
            var notes = resp.notes || '';
            var wa = resp.whatsapp_url || '';
            var status = resp.status || 'needs_quote';

            if (status === 'in_progress') {
                setStatus(notes || 'Checking suppliers — please wait…', false, true);
                hideCard();
                return;
            }

            if (isServiceFailure(resp)) {
                finishWithError(notes || 'Supplier lookup failed. Please try again or use WhatsApp.');
                return;
            }

            if (status === 'quoted') {
                if (!price || String(price).toUpperCase() === 'TBC') {
                    finishWithError(
                        notes || 'Supplier returned a quote without a price. Please try again or use WhatsApp.'
                    );
                    return;
                }
                setStatus('Indicative supplier quote (not Magento stock).', false);
            } else if (status === 'needs_quote') {
                setStatus(notes || 'No live supplier price — continue on WhatsApp.', isServiceFailure(resp));
            } else {
                setStatus(notes || 'Not found in supplier lists.', true);
            }

            var priceText = price ? String(price) : 'TBC';
            var ltText = lt ? String(lt) : 'TBC';

            var html = ''
                + '<div class="robomatics-supplier-bridge__quote">'
                + '<div><span>Brand</span><strong>' + escapeHtml(brand) + '</strong></div>'
                + '<div><span>Part</span><strong>' + escapeHtml(part) + '</strong></div>'
                + '<div><span>Indicative RM</span><strong>' + escapeHtml(priceText) + '</strong></div>'
                + '<div><span>Lead time</span><strong>' + escapeHtml(ltText) + '</strong></div>'
                + (notes ? '<p class="robomatics-supplier-bridge__notes">' + escapeHtml(notes) + '</p>' : '')
                + (wa
                    ? '<a class="action primary robomatics-supplier-bridge__wa" href="' + escapeAttr(wa)
                        + '" target="_blank" rel="noopener noreferrer">WhatsApp / request quote</a>'
                    : '')
                + '<p class="robomatics-supplier-bridge__disclaimer">Not available for Add to Cart from supplier warehouse.</p>'
                + '</div>';

            $card.html(html).removeAttr('hidden');
        }

        function escapeHtml(value) {
            return String(value)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;');
        }

        function escapeAttr(value) {
            return escapeHtml(value).replace(/'/g, '&#39;');
        }
    };
});
