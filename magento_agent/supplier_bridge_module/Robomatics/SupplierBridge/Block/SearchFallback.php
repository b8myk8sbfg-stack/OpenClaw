<?php
declare(strict_types=1);

namespace Robomatics\SupplierBridge\Block;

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

    public function isVisible(): bool
    {
        if (!$this->bridgeHelper->showOnEmptySearch()) {
            return false;
        }
        $resultBlock = $this->getLayout()->getBlock('search.result');
        if (!$resultBlock || !method_exists($resultBlock, 'getResultCount')) {
            return false;
        }
        return (int)$resultBlock->getResultCount() === 0;
    }

    public function getSearchQuery(): string
    {
        return trim((string)$this->catalogSearchHelper->getEscapedQueryText());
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
        return $this->getUrl('supplierbridge/lookup/index');
    }

    public function getWhatsAppNumber(): string
    {
        return $this->bridgeHelper->getWhatsAppNumber();
    }
}
