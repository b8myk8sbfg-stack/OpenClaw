<?php
declare(strict_types=1);

namespace Robomatics\SupplierBridge\Block;

use Magento\Catalog\Model\Product;
use Magento\CatalogSearch\Helper\Data as CatalogSearchHelper;
use Magento\Framework\Data\Form\FormKey;
use Magento\Framework\View\Element\Template;
use Magento\Framework\View\Element\Template\Context;
use Robomatics\SupplierBridge\Helper\Data as BridgeHelper;

class SearchFallback extends Template
{
    public function __construct(
        Context $context,
        private readonly BridgeHelper $bridgeHelper,
        private readonly CatalogSearchHelper $catalogSearchHelper,
        private readonly FormKey $formKey,
        array $data = []
    ) {
        parent::__construct($context, $data);
    }

    public function getFormKey(): string
    {
        return (string)$this->formKey->getFormKey();
    }

    /**
     * Show when Magento has zero hits, or when the typed query looks like a part
     * number and no result SKU/name matches exactly (normalized). Fuzzy hits such as
     * AS4000-04 for query AS4000-04-H must not hide the supplier CTA.
     */
    public function isVisible(): bool
    {
        if (!$this->bridgeHelper->showOnEmptySearch()) {
            return false;
        }

        $query = $this->getRawSearchQuery();
        if ($query === '') {
            return false;
        }

        $resultBlock = $this->getLayout()->getBlock('search.result');
        if (!$resultBlock || !method_exists($resultBlock, 'getResultCount')) {
            return false;
        }

        $count = (int)$resultBlock->getResultCount();
        if ($count === 0) {
            return true;
        }

        // Non-empty results: only offer supplier check for part-like queries
        // with no exact Magento SKU/name match.
        if (!$this->bridgeHelper->looksLikePartNumber($query)) {
            return false;
        }

        return !$this->hasExactCatalogMatch($resultBlock, $query);
    }

    public function hasRelatedCatalogHits(): bool
    {
        $resultBlock = $this->getLayout()->getBlock('search.result');
        if (!$resultBlock || !method_exists($resultBlock, 'getResultCount')) {
            return false;
        }
        return (int)$resultBlock->getResultCount() > 0;
    }

    public function getSearchQuery(): string
    {
        return $this->getRawSearchQuery();
    }

    /**
     * Query text for matching and the part-number input.
     * Magento\Search\Helper\Data::getQueryText() is private — use escaped + decode.
     */
    public function getRawSearchQuery(): string
    {
        return html_entity_decode(
            trim((string)$this->catalogSearchHelper->getEscapedQueryText()),
            ENT_QUOTES | ENT_HTML5,
            'UTF-8'
        );
    }

    /**
     * @return string[]
     */
    public function getBrands(): array
    {
        return $this->bridgeHelper->getBrands();
    }

    public function getLookupUrl(): string
    {
        // Path-only so phones stay on the host they opened (www vs apex)
        // and never POST to Magento's canonical base URL or localhost.
        $absolute = $this->getUrl('supplierbridge/lookup/index');
        $path = parse_url($absolute, PHP_URL_PATH);
        return is_string($path) && $path !== '' ? $path : '/supplierbridge/lookup/index/';
    }

    public function getWhatsAppNumber(): string
    {
        return $this->bridgeHelper->getWhatsAppNumber();
    }

    /**
     * @return string[]
     */
    public function getAsyncBrands(): array
    {
        return $this->bridgeHelper->getAsyncBrands();
    }

    private function hasExactCatalogMatch(object $resultBlock, string $query): bool
    {
        $queryNorm = $this->bridgeHelper->normalizePart($query);
        if ($queryNorm === '') {
            return false;
        }

        try {
            if (!method_exists($resultBlock, 'getListBlock')) {
                return false;
            }
            $list = $resultBlock->getListBlock();
            if (!$list || !method_exists($list, 'getLoadedProductCollection')) {
                return false;
            }
            $collection = $list->getLoadedProductCollection();
        } catch (\Throwable $e) {
            return false;
        }

        foreach ($collection as $product) {
            if (!$product instanceof Product) {
                continue;
            }
            $skuNorm = $this->bridgeHelper->normalizePart((string)$product->getSku());
            if ($skuNorm !== '' && $skuNorm === $queryNorm) {
                return true;
            }
            $nameNorm = $this->bridgeHelper->normalizePart((string)$product->getName());
            if ($nameNorm !== '' && $nameNorm === $queryNorm) {
                return true;
            }
        }

        return false;
    }
}
