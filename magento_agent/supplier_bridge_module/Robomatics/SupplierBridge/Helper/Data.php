<?php
declare(strict_types=1);

namespace Robomatics\SupplierBridge\Helper;

use Magento\Customer\Api\Data\CustomerInterface;
use Magento\Framework\App\Helper\AbstractHelper;
use Magento\Store\Model\ScopeInterface;

class Data extends AbstractHelper
{
    private const XML_ENABLED = 'robomatics_supplier_bridge/general/enabled';
    private const XML_API_URL = 'robomatics_supplier_bridge/general/api_url';
    private const XML_API_SECRET = 'robomatics_supplier_bridge/general/api_secret';
    private const XML_PHONE = 'robomatics_supplier_bridge/general/phone';
    private const XML_BRANDS = 'robomatics_supplier_bridge/general/brands';
    private const XML_TIMEOUT = 'robomatics_supplier_bridge/general/timeout_seconds';
    private const XML_EMPTY_SEARCH = 'robomatics_supplier_bridge/general/show_on_empty_search';
    private const XML_ZERO_PDP = 'robomatics_supplier_bridge/general/show_on_zero_price_pdp';
    private const XML_WA_TPL = 'robomatics_supplier_bridge/general/whatsapp_template';
    private const XML_MARKUP = 'robomatics_supplier_bridge/general/markup_divisor';
    private const XML_STAFF_ALLOWLIST = 'robomatics_supplier_bridge/general/staff_cost_allowlist';
    private const XML_ASYNC_BRANDS = 'robomatics_supplier_bridge/general/async_brands';
    private const ENV_STAFF_ALLOWLIST = 'ROBOMATICS_SUPPLIER_BRIDGE_STAFF_ALLOWLIST';

    public function isEnabled(?int $storeId = null): bool
    {
        return $this->scopeConfig->isSetFlag(self::XML_ENABLED, ScopeInterface::SCOPE_STORE, $storeId);
    }

    public function showOnEmptySearch(?int $storeId = null): bool
    {
        return $this->isEnabled($storeId)
            && $this->scopeConfig->isSetFlag(self::XML_EMPTY_SEARCH, ScopeInterface::SCOPE_STORE, $storeId);
    }

    public function showOnZeroPricePdp(?int $storeId = null): bool
    {
        return $this->isEnabled($storeId)
            && $this->scopeConfig->isSetFlag(self::XML_ZERO_PDP, ScopeInterface::SCOPE_STORE, $storeId);
    }

    public function getApiUrl(?int $storeId = null): string
    {
        return rtrim(
            trim((string)$this->scopeConfig->getValue(self::XML_API_URL, ScopeInterface::SCOPE_STORE, $storeId)),
            '/'
        );
    }

    public function getApiSecret(?int $storeId = null): string
    {
        return trim(
            (string)$this->scopeConfig->getValue(self::XML_API_SECRET, ScopeInterface::SCOPE_STORE, $storeId)
        );
    }

    public function getTimeoutSeconds(?int $storeId = null): int
    {
        $value = (int)$this->scopeConfig->getValue(self::XML_TIMEOUT, ScopeInterface::SCOPE_STORE, $storeId);
        return $value > 0 ? $value : 45;
    }

    /**
     * Brands that use OpenClaw async jobs + Magento poll (slow portal / Chrome).
     *
     * @return string[]
     */
    public function getAsyncBrands(?int $storeId = null): array
    {
        $raw = (string)$this->scopeConfig->getValue(self::XML_ASYNC_BRANDS, ScopeInterface::SCOPE_STORE, $storeId);
        $parts = preg_split('/\s*,\s*/', strtoupper($raw)) ?: [];
        $out = [];
        foreach ($parts as $brand) {
            $brand = trim($brand);
            if ($brand !== '') {
                $out[] = $brand;
            }
        }
        return $out ?: ['SMC'];
    }

    public function brandUsesAsyncLookup(string $brand, ?int $storeId = null): bool
    {
        $brand = strtoupper(trim($brand));
        return $brand !== '' && in_array($brand, $this->getAsyncBrands($storeId), true);
    }

    /**
     * @return string[]
     */
    public function getBrands(?int $storeId = null): array
    {
        $raw = (string)$this->scopeConfig->getValue(self::XML_BRANDS, ScopeInterface::SCOPE_STORE, $storeId);
        $parts = preg_split('/\s*,\s*/', strtoupper($raw)) ?: [];
        $out = [];
        foreach ($parts as $brand) {
            $brand = trim($brand);
            if ($brand !== '') {
                if ($brand === 'BÜRKERT') {
                    $brand = 'BURKERT';
                } elseif (in_array($brand, ['MARKEM-IMAJE', 'MARKEMIMAJE', 'IMAJE'], true)) {
                    $brand = 'MARKEM';
                }
                $out[] = $brand;
            }
        }
        return $out ?: ['SMC', 'PARKER', 'LEGRIS', 'BURKERT', 'MARKEM'];
    }

    public function getPhone(?int $storeId = null): string
    {
        return trim((string)$this->scopeConfig->getValue(self::XML_PHONE, ScopeInterface::SCOPE_STORE, $storeId));
    }

    public function getWhatsAppNumber(?int $storeId = null): string
    {
        return preg_replace('/\D+/', '', $this->getPhone($storeId)) ?? '';
    }

    public function getWhatsAppTemplate(?int $storeId = null): string
    {
        $tpl = (string)$this->scopeConfig->getValue(self::XML_WA_TPL, ScopeInterface::SCOPE_STORE, $storeId);
        return $tpl !== ''
            ? $tpl
            : 'Hi Robomatics, please quote %1 %2 (indicative RM %3, LT %4).';
    }

    public function buildWhatsAppUrl(
        string $brand,
        string $part,
        string $price,
        string $leadTime,
        ?int $storeId = null
    ): string {
        $number = $this->getWhatsAppNumber($storeId);
        if ($number === '') {
            return '';
        }
        $message = __(
            $this->getWhatsAppTemplate($storeId),
            $brand,
            $part,
            $price !== '' ? $price : 'TBC',
            $leadTime !== '' ? $leadTime : 'TBC'
        )->render();
        return 'https://wa.me/' . $number . '?text=' . rawurlencode($message);
    }


    /**
     * Same convention as Magento OBM catalog: sell = cost / divisor (default 0.6).
     */
    public function getMarkupDivisor(?int $storeId = null): float
    {
        $raw = (string)$this->scopeConfig->getValue(self::XML_MARKUP, ScopeInterface::SCOPE_STORE, $storeId);
        $value = (float)$raw;
        return $value > 0 ? $value : 0.6;
    }

    /**
     * Staff who see supplier cost (not guest markup) on the Check suppliers card.
     * Prefer Magento Admin config; optional env ROBOMATICS_SUPPLIER_BRIDGE_STAFF_ALLOWLIST overrides.
     *
     * @return string[] lower-cased tokens
     */
    public function getStaffCostAllowlist(?int $storeId = null): array
    {
        $raw = getenv(self::ENV_STAFF_ALLOWLIST);
        if ($raw === false || trim((string)$raw) === '') {
            $env = $_ENV[self::ENV_STAFF_ALLOWLIST] ?? $_SERVER[self::ENV_STAFF_ALLOWLIST] ?? null;
            $raw = is_string($env) ? $env : null;
        }
        if ($raw === null || trim((string)$raw) === '') {
            $raw = (string)$this->scopeConfig->getValue(
                self::XML_STAFF_ALLOWLIST,
                ScopeInterface::SCOPE_STORE,
                $storeId
            );
        }
        $parts = preg_split('/\s*,\s*/', strtolower(trim((string)$raw))) ?: [];
        $out = [];
        foreach ($parts as $token) {
            $token = trim($token);
            if ($token !== '') {
                $out[] = $token;
            }
        }
        return $out ?: ['admin', 'stephen', 'annie'];
    }

    /**
     * Magento storefront login is email. Match allowlist against email, local-part, or firstname.
     */
    public function customerMatchesStaffAllowlist(CustomerInterface $customer, ?int $storeId = null): bool
    {
        $allow = $this->getStaffCostAllowlist($storeId);
        if ($allow === []) {
            return false;
        }
        $email = strtolower(trim((string)$customer->getEmail()));
        $local = $email;
        $at = strpos($email, '@');
        if ($at !== false) {
            $local = substr($email, 0, $at);
        }
        $firstname = strtolower(trim((string)$customer->getFirstname()));
        $candidates = array_filter([$email, $local, $firstname], static fn(string $v): bool => $v !== '');
        foreach ($candidates as $candidate) {
            if (in_array($candidate, $allow, true)) {
                return true;
            }
        }
        return false;
    }

    /**
     * Apply Magento catalog markup to raw supplier cost (guest / General fallback).
     */
    public function sellPriceFromCost(float $cost, ?int $storeId = null): ?string
    {
        if ($cost <= 0) {
            return null;
        }
        $divisor = $this->getMarkupDivisor($storeId);
        $sell = $cost / $divisor;
        return number_format($sell, 2, '.', '');
    }


    /**
     * Same compact key as OpenClaw normalize_part: strip non A-Z0-9, upper-case.
     */
    public function normalizePart(string $value): string
    {
        return strtoupper(preg_replace('/[^A-Z0-9]/i', '', $value) ?? '');
    }

    /**
     * Heuristic: typed search looks like a catalog/supplier part number.
     */
    public function looksLikePartNumber(string $query): bool
    {
        $norm = $this->normalizePart($query);
        if (strlen($norm) < 4) {
            return false;
        }
        if (!preg_match('/\d/', $norm)) {
            return false;
        }
        // Must include a letter (avoid pure numeric noise) OR long numeric article IDs (Burkert).
        if (!preg_match('/[A-Z]/', $norm) && !preg_match('/^\d{5,9}$/', $norm)) {
            return false;
        }
        return true;
    }

    public function isZeroPrice(float $amount): bool
    {
        return abs($amount) < 0.00001;
    }
}
