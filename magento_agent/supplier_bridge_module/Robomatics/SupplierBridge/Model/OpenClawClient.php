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
    public function lookup(string $query, ?string $brand, int $qty = 1, bool $async = false): array
    {
        $base = $this->helper->getApiUrl();
        $secret = $this->helper->getApiSecret();
        if ($base === '' || $secret === '') {
            return $this->unconfigured($brand, $query);
        }

        $payload = [
            'query' => $query,
            'brand' => $brand,
            'qty' => $qty > 0 ? $qty : 1,
        ];
        if ($async) {
            $payload['async'] = true;
        } else {
            // Offline brands stay sync; do not accidentally async Parker/etc.
            $payload['sync'] = true;
        }

        // Async start is fast; sync offline lists are also fast. Keep a modest timeout.
        $timeout = $async ? min(30, $this->helper->getTimeoutSeconds()) : $this->helper->getTimeoutSeconds();
        return $this->postJson($base . '/v1/supplier-lookup', $payload, $timeout, $brand, $query);
    }

    /**
     * @return array<string, mixed>
     */
    public function getJob(string $jobId, ?string $brand = null, string $part = ''): array
    {
        $base = $this->helper->getApiUrl();
        $secret = $this->helper->getApiSecret();
        if ($base === '' || $secret === '') {
            return $this->unconfigured($brand, $part);
        }
        $jobId = trim($jobId);
        if ($jobId === '') {
            return [
                'status' => 'not_found',
                'brand' => $brand ?: 'UNKNOWN',
                'part' => $part,
                'cost_rm' => null,
                'price_rm' => null,
                'lead_time' => null,
                'source' => null,
                'notes' => 'Missing supplier job id',
            ];
        }

        // Prefer GET path; fall back to POST body if needed.
        try {
            $this->curl->setTimeout(20);
            $this->curl->addHeader('Content-Type', 'application/json');
            $this->curl->addHeader('Authorization', 'Bearer ' . $secret);
            $this->curl->get($base . '/v1/supplier-lookup/jobs/' . rawurlencode($jobId));
            $status = (int)$this->curl->getStatus();
            $body = (string)$this->curl->getBody();
            if ($status >= 200 && $status < 300) {
                $decoded = $this->json->unserialize($body);
                if (is_array($decoded)) {
                    return $decoded;
                }
            }
        } catch (\Throwable $e) {
            $this->logger->warning('SupplierBridge job GET failed: ' . $e->getMessage());
        }

        return $this->postJson(
            $base . '/v1/supplier-lookup/jobs',
            ['job_id' => $jobId],
            20,
            $brand,
            $part
        );
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    private function postJson(
        string $url,
        array $payload,
        int $timeout,
        ?string $brand,
        string $query
    ): array {
        $secret = $this->helper->getApiSecret();
        try {
            $this->curl->setTimeout($timeout > 0 ? $timeout : 45);
            $this->curl->addHeader('Content-Type', 'application/json');
            $this->curl->addHeader('Authorization', 'Bearer ' . $secret);
            $this->curl->post($url, $this->json->serialize($payload));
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

    /**
     * @return array<string, mixed>
     */
    private function unconfigured(?string $brand, string $query): array
    {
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
}
