<?php
declare(strict_types=1);

namespace Robomatics\SupplierBridge\Controller\Lookup;

use Magento\Customer\Model\Session as CustomerSession;
use Magento\Framework\App\Action\HttpPostActionInterface;
use Magento\Framework\App\CsrfAwareActionInterface;
use Magento\Framework\App\Request\InvalidRequestException;
use Magento\Framework\App\RequestInterface;
use Magento\Framework\Controller\Result\Json;
use Magento\Framework\Controller\Result\JsonFactory;
use Magento\Framework\Data\Form\FormKey\Validator as FormKeyValidator;
use Robomatics\SupplierBridge\Helper\Data as BridgeHelper;
use Robomatics\SupplierBridge\Model\IndicativePriceResolver;
use Robomatics\SupplierBridge\Model\OpenClawClient;

class Index implements HttpPostActionInterface, CsrfAwareActionInterface
{
    public function __construct(
        private readonly RequestInterface $request,
        private readonly JsonFactory $jsonFactory,
        private readonly FormKeyValidator $formKeyValidator,
        private readonly BridgeHelper $helper,
        private readonly OpenClawClient $client,
        private readonly CustomerSession $customerSession,
        private readonly IndicativePriceResolver $priceResolver
    ) {
    }

    public function execute(): Json
    {
        $result = $this->jsonFactory->create();
        if (!$this->helper->isEnabled()) {
            return $result->setHttpResponseCode(403)->setData([
                'status' => 'not_found',
                'notes' => 'Supplier bridge disabled',
            ]);
        }

        if (!$this->formKeyValidator->validate($this->request)) {
            return $result->setHttpResponseCode(401)->setData([
                'status' => 'not_found',
                'notes' => 'Invalid form key',
            ]);
        }

        $query = trim((string)$this->request->getParam('query', ''));
        $brand = strtoupper(trim((string)$this->request->getParam('brand', '')));
        $qty = (int)$this->request->getParam('qty', 1);
        if ($qty < 1) {
            $qty = 1;
        }

        $allowed = $this->helper->getBrands();
        // Parker family aliases always allowed when PARKER/LEGRIS present
        $allowedSet = array_unique(array_merge($allowed, [
            'PARKER', 'LEGRIS', 'RECTUS', 'PARFLEX', 'BURKERT', 'SMC',
            'MARKEM', 'MARKEM-IMAJE', 'IMAJE',
        ]));
        if ($brand === 'MARKEM-IMAJE' || $brand === 'IMAJE') {
            $brand = 'MARKEM';
        }
        if ($brand !== '' && !in_array($brand, $allowedSet, true)) {
            return $result->setData([
                'status' => 'needs_quote',
                'brand' => $brand,
                'part' => $query,
                'price_rm' => null,
                'lead_time' => null,
                'source' => null,
                'notes' => 'Unsupported brand for supplier check. Please request a quote via WhatsApp.',
                'whatsapp_url' => $this->helper->buildWhatsAppUrl($brand ?: 'UNKNOWN', $query, '', ''),
            ]);
        }

        if ($query === '') {
            return $result->setData([
                'status' => 'not_found',
                'notes' => 'Enter a part number',
            ]);
        }

        $payload = $this->client->lookup($query, $brand !== '' ? $brand : null, $qty);

        // Magento is the only markup layer: viewer-aware indicative price.
        $costRaw = $payload['cost_rm'] ?? ($payload['price_rm'] ?? null);
        $cost = is_numeric($costRaw) ? (float)$costRaw : 0.0;
        $customer = null;
        if ($this->customerSession->isLoggedIn()) {
            try {
                $customer = $this->customerSession->getCustomerData();
            } catch (\Throwable $e) {
                $customer = null;
            }
        }

        $priced = $this->priceResolver->resolve($cost, $customer);
        if ($priced['price_rm'] !== null) {
            $payload['cost_rm'] = $priced['cost_rm'];
            $payload['price_rm'] = $priced['price_rm'];
            $payload['markup_divisor'] = $priced['markup_divisor'];
            $payload['pricing_mode'] = $priced['pricing_mode'];
            $payload['customer_group'] = $priced['customer_group'];
            $payload['markup_applied'] = $priced['pricing_mode'] !== 'staff_cost';
            // Guests / non-staff: do not echo dealer cost in the card notes.
            if ($priced['pricing_mode'] === 'staff_cost') {
                $notes = isset($payload['notes']) ? (string)$payload['notes'] : '';
                $payload['notes'] = trim(
                    ($notes !== '' ? $notes . ' ' : '') . $priced['note']
                );
            } elseif ($priced['pricing_mode'] === 'customer_group') {
                $notes = isset($payload['notes']) ? (string)$payload['notes'] : '';
                $payload['notes'] = trim(
                    ($notes !== '' ? $notes . ' ' : '')
                    . sprintf('Indicative for your account group (%s).', (string)$priced['customer_group'])
                );
            } else {
                // guest_markup — keep supplier notes, omit cost formula from UI
                if (!isset($payload['notes']) || trim((string)$payload['notes']) === '') {
                    $payload['notes'] = 'Indicative storefront price (catalog markup).';
                }
            }
        }

        $price = isset($payload['price_rm']) ? (string)$payload['price_rm'] : '';
        $lt = isset($payload['lead_time']) ? (string)$payload['lead_time'] : '';
        $part = isset($payload['part']) ? (string)$payload['part'] : $query;
        $respBrand = isset($payload['brand']) ? (string)$payload['brand'] : ($brand ?: 'UNKNOWN');
        // WhatsApp prefill uses the same price_rm shown to this viewer.
        $payload['whatsapp_url'] = $this->helper->buildWhatsAppUrl($respBrand, $part, $price, $lt);

        return $result->setData($payload);
    }

    public function createCsrfValidationException(RequestInterface $request): ?InvalidRequestException
    {
        return null;
    }

    public function validateForCsrf(RequestInterface $request): ?bool
    {
        return true;
    }
}
