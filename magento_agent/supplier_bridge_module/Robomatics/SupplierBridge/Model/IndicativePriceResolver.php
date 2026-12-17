<?php
declare(strict_types=1);

namespace Robomatics\SupplierBridge\Model;

use Magento\Customer\Api\Data\CustomerInterface;
use Magento\Customer\Api\GroupRepositoryInterface;
use Magento\Framework\Exception\NoSuchEntityException;
use Robomatics\SupplierBridge\Helper\Data as BridgeHelper;

/**
 * Resolve supplier-bridge indicative RM for the current storefront viewer.
 *
 * Guest → catalog markup (cost / markup_divisor, default 0.6).
 * Staff allowlist → raw cost_rm.
 * Other logged-in customers → same customer-group divisors as OBM Magento sync
 * (no active Magento catalog price rules on this store as of Dec 2026).
 */
class IndicativePriceResolver
{
    /**
     * Same divisors as magento_agent/input_file.py GROUP_PRICE_DIVISORS.
     * General / unknown groups fall back to guest markup_divisor.
     */
    private const GROUP_PRICE_DIVISORS = [
        'END USER' => 0.7,
        'Retailer' => 0.75,
        'Wholesale' => 0.8,
        'RoboCEO' => 1.0,
    ];

    public function __construct(
        private readonly BridgeHelper $helper,
        private readonly GroupRepositoryInterface $groupRepository
    ) {
    }

    /**
     * @return array{
     *   price_rm: ?string,
     *   cost_rm: string,
     *   pricing_mode: string,
     *   markup_divisor: float,
     *   customer_group: ?string,
     *   note: string
     * }
     */
    public function resolve(float $cost, ?CustomerInterface $customer = null): array
    {
        $costStr = number_format($cost, 2, '.', '');
        if ($cost <= 0) {
            return [
                'price_rm' => null,
                'cost_rm' => $costStr,
                'pricing_mode' => 'none',
                'markup_divisor' => $this->helper->getMarkupDivisor(),
                'customer_group' => null,
                'note' => '',
            ];
        }

        if ($customer !== null && $this->helper->customerMatchesStaffAllowlist($customer)) {
            return [
                'price_rm' => $costStr,
                'cost_rm' => $costStr,
                'pricing_mode' => 'staff_cost',
                'markup_divisor' => 1.0,
                'customer_group' => $this->groupCode($customer),
                'note' => 'Staff allowlist: indicative = supplier cost.',
            ];
        }

        if ($customer !== null) {
            $groupCode = $this->groupCode($customer);
            $divisor = $this->divisorForGroup($groupCode);
            $mode = isset(self::GROUP_PRICE_DIVISORS[$groupCode ?? ''])
                ? 'customer_group'
                : 'guest_markup';
            $price = $cost / $divisor;
            $priceStr = number_format($price, 2, '.', '');
            $note = $mode === 'customer_group'
                ? sprintf(
                    'Customer group %s: indicative = cost %.2f / %.2f (OBM group price table; no active catalog rules).',
                    $groupCode,
                    $cost,
                    $divisor
                )
                : sprintf(
                    'Logged-in General/unknown group: guest catalog markup cost %.2f / %.2f.',
                    $cost,
                    $divisor
                );
            return [
                'price_rm' => $priceStr,
                'cost_rm' => $costStr,
                'pricing_mode' => $mode,
                'markup_divisor' => $divisor,
                'customer_group' => $groupCode,
                'note' => $note,
            ];
        }

        $divisor = $this->helper->getMarkupDivisor();
        $priceStr = number_format($cost / $divisor, 2, '.', '');
        return [
            'price_rm' => $priceStr,
            'cost_rm' => $costStr,
            'pricing_mode' => 'guest_markup',
            'markup_divisor' => $divisor,
            'customer_group' => null,
            'note' => sprintf('Guest catalog markup: cost / %.2f.', $divisor),
        ];
    }

    private function groupCode(?CustomerInterface $customer): ?string
    {
        if ($customer === null) {
            return null;
        }
        try {
            $group = $this->groupRepository->getById((int)$customer->getGroupId());
            return (string)$group->getCode();
        } catch (NoSuchEntityException $e) {
            return null;
        }
    }

    private function divisorForGroup(?string $groupCode): float
    {
        if ($groupCode !== null && isset(self::GROUP_PRICE_DIVISORS[$groupCode])) {
            return self::GROUP_PRICE_DIVISORS[$groupCode];
        }
        return $this->helper->getMarkupDivisor();
    }
}
