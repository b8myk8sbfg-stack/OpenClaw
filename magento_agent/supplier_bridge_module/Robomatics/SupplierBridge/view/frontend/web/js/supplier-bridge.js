define([
    'jquery',
    'domReady!'
], function ($) {
    'use strict';

    /**
     * Explicit "Check suppliers" CTA — never auto-calls OpenClaw.
     */
    return function (config, element) {
        var $root = $(element);
        var $input = $root.find('.robomatics-supplier-bridge__input');
        var $status = $root.find('[data-role="status"]');
        var $card = $root.find('[data-role="card"]');
        var selectedBrand = (config.initialBrand || '').toUpperCase();

        function setStatus(text, isError) {
            if (!text) {
                $status.attr('hidden', true).text('');
                return;
            }
            $status.removeAttr('hidden')
                .toggleClass('is-error', !!isError)
                .text(text);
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

        $root.on('click', '[data-action="check"]', function () {
            var query = $.trim($input.val() || '');
            if (!query) {
                setStatus('Enter a part number.', true);
                return;
            }
            if (!selectedBrand) {
                setStatus('Select a brand chip first (SMC / Parker / Burkert / Markem).', true);
                return;
            }

            setStatus('Checking suppliers…', false);
            $card.attr('hidden', true).empty();

            $.ajax({
                url: config.lookupUrl,
                type: 'POST',
                dataType: 'json',
                data: {
                    form_key: resolveFormKey(),
                    query: query,
                    brand: selectedBrand,
                    qty: 1
                }
            }).done(function (resp) {
                renderCard(resp || {});
            }).fail(function () {
                setStatus('Lookup failed. Please use WhatsApp for a quote.', true);
            });
        });

        function renderCard(resp) {
            var brand = resp.brand || selectedBrand || 'UNKNOWN';
            var part = resp.part || $.trim($input.val() || '');
            var price = resp.price_rm || 'TBC';
            var lt = resp.lead_time || 'TBC';
            var notes = resp.notes || '';
            var wa = resp.whatsapp_url || '';
            var status = resp.status || 'needs_quote';

            if (status === 'quoted') {
                setStatus('Indicative supplier quote (not Magento stock).', false);
            } else if (status === 'needs_quote') {
                setStatus(notes || 'No live supplier price — continue on WhatsApp.', false);
            } else {
                setStatus(notes || 'Not found in supplier lists.', true);
            }

            var html = ''
                + '<div class="robomatics-supplier-bridge__quote">'
                + '<div><span>Brand</span><strong>' + escapeHtml(brand) + '</strong></div>'
                + '<div><span>Part</span><strong>' + escapeHtml(part) + '</strong></div>'
                + '<div><span>Indicative RM</span><strong>' + escapeHtml(String(price)) + '</strong></div>'
                + '<div><span>Lead time</span><strong>' + escapeHtml(String(lt)) + '</strong></div>'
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
