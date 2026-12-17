<?php
declare(strict_types=1);

namespace Robomatics\SupplierBridge\Model;

use Magento\Framework\HTTP\Client\Curl;
use Magento\Framework\Serialize\Serializer\Json;
use Psr\Log\LoggerInterface;
use Robomatics\SupplierBridge\Helper\Data as BridgeHelper;

class OpenClawClient
{
    public function __construct(
        private readonly Curl $curl,
        private readonly Json $json,
        private readonly BridgeHelper $helper,
        private readonly LoggerInterface $logger
    ) {
    }

    /**
     * @return array<string, mixed>
     */
    public function lookup(string $query, ?string $brand, int $qty = 1): array
    {
        $base = $this->helper->getApiUrl();
        $secret = $this->helper->getApiSecret();
        if ($base === '' || $secret === '') {
            return [
                'status' => 'needs_quote',
                'brand' => $brand ?: 'UNKNOWN',
                'part' => $query,
                'cost_rm' => null,
                'price_rm' => null,
                'lead_time' => null,
                'source' => null,
                'notes' => 'Supplier lookup is not configured. Please request a quote via WhatsApp.',
            ];
        }

        $payload = [
            'query' => $query,
            'brand' => $brand,
            'qty' => $qty > 0 ? $qty : 1,
        ];

        try {
            $this->curl->setTimeout($this->helper->getTimeoutSeconds());
            $this->curl->addHeader('Content-Type', 'application/json');
            $this->curl->addHeader('Authorization', 'Bearer ' . $secret);
            $this->curl->post($base . '/v1/supplier-lookup', $this->json->serialize($payload));
            $status = (int)$this->curl->getStatus();
            $body = (string)$this->curl->getBody();
            if ($status < 200 || $status >= 300) {
                $this->logger->warning('SupplierBridge OpenClaw HTTP {status}', ['status' => $status]);
                return [
                    'status' => 'needs_quote',
                    'brand' => $brand ?: 'UNKNOWN',
                    'part' => $query,
                    'cost_rm' => null,
                'price_rm' => null,
                    'lead_time' => null,
                    'source' => null,
                    'notes' => 'Supplier service unavailable. Please request a quote via WhatsApp.',
                ];
            }
            $decoded = $this->json->unserialize($body);
            return is_array($decoded) ? $decoded : [
                'status' => 'needs_quote',
                'brand' => $brand ?: 'UNKNOWN',
                'part' => $query,
                'cost_rm' => null,
                'price_rm' => null,
                'lead_time' => null,
                'source' => null,
                'notes' => 'Unexpected supplier response. Please request a quote via WhatsApp.',
            ];
        } catch (\Throwable $e) {
            $this->logger->error('SupplierBridge OpenClaw error: ' . $e->getMessage());
            return [
                'status' => 'needs_quote',
                'brand' => $brand ?: 'UNKNOWN',
                'part' => $query,
                'cost_rm' => null,
                'price_rm' => null,
                'lead_time' => null,
                'source' => null,
                'notes' => 'Supplier service error. Please request a quote via WhatsApp.',
            ];
        }
    }
}
