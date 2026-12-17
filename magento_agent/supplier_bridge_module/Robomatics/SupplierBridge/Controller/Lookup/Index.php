<?php
declare(strict_types=1);

namespace Robomatics\SupplierBridge\Controller\Lookup;

use Magento\Framework\App\Action\HttpPostActionInterface;
use Magento\Framework\App\CsrfAwareActionInterface;
use Magento\Framework\App\Request\InvalidRequestException;
use Magento\Framework\App\RequestInterface;
use Magento\Framework\Controller\Result\Json;
use Magento\Framework\Controller\Result\JsonFactory;
use Magento\Framework\Data\Form\FormKey\Validator as FormKeyValidator;
use Robomatics\SupplierBridge\Helper\Data as BridgeHelper;
use Robomatics\SupplierBridge\Model\OpenClawClient;

class Index implements HttpPostActionInterface, CsrfAwareActionInterface
{
    public function __construct(
        private readonly RequestInterface $request,
        private readonly JsonFactory $jsonFactory,
        private readonly FormKeyValidator $formKeyValidator,
        private readonly BridgeHelper $helper,
        private readonly OpenClawClient $client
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
        $allowedSet = array_unique(array_merge($allowed, ['PARKER', 'LEGRIS', 'RECTUS', 'PARFLEX', 'BURKERT', 'SMC']));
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

        // Magento is the only markup layer for this bridge: sell = cost_rm / markup_divisor.
        $costRaw = $payload['cost_rm'] ?? ($payload['price_rm'] ?? null);
        $cost = is_numeric($costRaw) ? (float)$costRaw : 0.0;
        $sell = $cost > 0 ? $this->helper->sellPriceFromCost($cost) : null;
        if ($sell !== null) {
            $payload['cost_rm'] = number_format($cost, 2, '.', '');
            $payload['price_rm'] = $sell;
            $payload['markup_divisor'] = $this->helper->getMarkupDivisor();
            $payload['markup_applied'] = true;
            $notes = isset($payload['notes']) ? (string)$payload['notes'] : '';
            $payload['notes'] = trim(
                ($notes !== '' ? $notes . ' ' : '')
                . sprintf(
                    'Magento indicative sell = cost %.2f / %.2f.',
                    $cost,
                    $this->helper->getMarkupDivisor()
                )
            );
        }

        $price = isset($payload['price_rm']) ? (string)$payload['price_rm'] : '';
        $lt = isset($payload['lead_time']) ? (string)$payload['lead_time'] : '';
        $part = isset($payload['part']) ? (string)$payload['part'] : $query;
        $respBrand = isset($payload['brand']) ? (string)$payload['brand'] : ($brand ?: 'UNKNOWN');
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
