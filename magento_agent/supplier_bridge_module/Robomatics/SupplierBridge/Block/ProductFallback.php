<?php
declare(strict_types=1);

namespace Robomatics\SupplierBridge\Block;

use Magento\Catalog\Model\Product;
use Magento\Framework\Data\Form\FormKey;
use Magento\Framework\Registry;
use Magento\Framework\View\Element\Template;
use Magento\Framework\View\Element\Template\Context;
use Robomatics\SupplierBridge\Helper\Data as BridgeHelper;

class ProductFallback extends Template
{
    public function __construct(
        Context $context,
        private readonly BridgeHelper $bridgeHelper,
        private readonly Registry $registry,
        private readonly FormKey $formKey,
        array $data = []
    ) {
        parent::__construct($context, $data);
    }

    public function getFormKey(): string
    {
        return (string)$this->formKey->getFormKey();
    }

    public function getProduct(): ?Product
    {
        $product = $this->registry->registry('current_product');
        return $product instanceof Product ? $product : null;
    }

    public function isVisible(): bool
    {
        if (!$this->bridgeHelper->showOnZeroPricePdp()) {
            return false;
        }
        $product = $this->getProduct();
        if (!$product) {
            return false;
        }
        try {
            $final = (float)$product->getPriceInfo()->getPrice('final_price')->getAmount()->getValue();
        } catch (\Throwable $e) {
            return false;
        }
        return $this->bridgeHelper->isZeroPrice($final);
    }

    public function getSearchQuery(): string
    {
        $product = $this->getProduct();
        if (!$product) {
            return '';
        }
        $name = trim((string)$product->getName());
        $sku = trim((string)$product->getSku());
        return $name !== '' ? $name : $sku;
    }

    public function getDefaultBrand(): string
    {
        $product = $this->getProduct();
        if (!$product) {
            return '';
        }
        $brandAttr = $product->getAttributeText('manufacturer')
            ?: $product->getAttributeText('brand')
            ?: $product->getData('manufacturer')
            ?: '';
        return strtoupper(trim((string)$brandAttr));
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
}
