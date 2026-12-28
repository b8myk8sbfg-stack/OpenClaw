<?php
declare(strict_types=1);

namespace Robomatics\SupplierBridge\Controller\Lookup;

use Magento\Customer\Api\Data\CustomerInterface;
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
        $jobId = trim((string)$this->request->getParam('job_id', ''));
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

        // Poll an in-flight SMC (async) job — do not flash TBC while portal scrapes.
        if ($jobId !== '') {
            $payload = $this->client->getJob($jobId, $brand !== '' ? $brand : null, $query);
            return $result->setData($this->finalizePayload($payload, $query, $brand));
        }

        if ($query === '') {
            return $result->setData([
                'status' => 'not_found',
                'notes' => 'Enter a part number',
            ]);
        }

        $async = $this->helper->brandUsesAsyncLookup($brand);
        $payload = $this->client->lookup($query, $brand !== '' ? $brand : null, $qty, $async);
        return $result->setData($this->finalizePayload($payload, $query, $brand));
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    private function finalizePayload(array $payload, string $query, string $brand): array
    {
        $status = (string)($payload['status'] ?? '');
        if ($status === 'in_progress') {
            $jobId = trim((string)($payload['job_id'] ?? ''));
            if ($jobId === '') {
                return [
                    'status' => 'needs_quote',
                    'brand' => $brand !== '' ? $brand : (string)($payload['brand'] ?? 'UNKNOWN'),
                    'part' => (string)($payload['part'] ?? $query),
                    'cost_rm' => null,
                    'price_rm' => null,
                    'lead_time' => null,
                    'source' => $payload['source'] ?? null,
                    'notes' => 'Supplier lookup did not start. Please try again or use WhatsApp.',
                    'whatsapp_url' => $this->helper->buildWhatsAppUrl(
                        $brand !== '' ? $brand : 'UNKNOWN',
                        $query,
                        '',
                        ''
                    ),
                ];
            }
            $payload['notes'] = $payload['notes']
                ?? 'Checking SMC dealer portal — please wait. Do not refresh.';
            $payload['poll_after_ms'] = (int)($payload['poll_after_ms'] ?? 1500);
            // No WhatsApp / price card until the portal returns a terminal status.
            $payload['whatsapp_url'] = '';
            $payload['price_rm'] = null;
            $payload['cost_rm'] = null;
            $payload['lead_time'] = null;
            return $payload;
        }

        // Magento is the only markup layer: viewer-aware indicative price.
        $costRaw = $payload['cost_rm'] ?? ($payload['price_rm'] ?? null);
        $cost = is_numeric($costRaw) ? (float)$costRaw : 0.0;
        $customer = $this->currentCustomer();

        $priced = $this->priceResolver->resolve($cost, $customer);
        if ($priced['price_rm'] !== null) {
            $payload['cost_rm'] = $priced['cost_rm'];
            $payload['price_rm'] = $priced['price_rm'];
            $payload['markup_divisor'] = $priced['markup_divisor'];
            $payload['pricing_mode'] = $priced['pricing_mode'];
            $payload['customer_group'] = $priced['customer_group'];
            $payload['markup_applied'] = $priced['pricing_mode'] !== 'staff_cost';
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
                if (!isset($payload['notes']) || trim((string)$payload['notes']) === '') {
                    $payload['notes'] = 'Indicative storefront price (catalog markup).';
                }
            }
        }

        // Keep supplier cost out of responses for viewers who are not priced at cost.
        $seesCost = $priced['price_rm'] !== null
            && ($priced['pricing_mode'] === 'staff_cost' || (float)$priced['markup_divisor'] === 1.0);
        if (!$seesCost) {
            unset($payload['cost_rm'], $payload['markup_divisor']);
            if ($priced['price_rm'] === null) {
                $payload['price_rm'] = null;
            }
        }

        $price = isset($payload['price_rm']) ? (string)$payload['price_rm'] : '';
        $lt = isset($payload['lead_time']) ? (string)$payload['lead_time'] : '';
        $part = isset($payload['part']) ? (string)$payload['part'] : $query;
        $respBrand = isset($payload['brand']) ? (string)$payload['brand'] : ($brand ?: 'UNKNOWN');
        $payload['whatsapp_url'] = $this->helper->buildWhatsAppUrl($respBrand, $part, $price, $lt);

        return $payload;
    }

    private function currentCustomer(): ?CustomerInterface
    {
        if (!$this->customerSession->isLoggedIn()) {
            return null;
        }
        try {
            return $this->customerSession->getCustomerData();
        } catch (\Throwable $e) {
            return null;
        }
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
