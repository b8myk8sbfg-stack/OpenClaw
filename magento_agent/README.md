# Magento Stock and Price Agent

This agent is independent of the OpenClaw inquiry services. It connects to
Magento 2.4.6 over HTTPS using a Magento integration (OAuth 1.0a). It does not
need SSH or direct database access to the AWS Lightsail instance.

## OBM catalog background sync

Nightly incremental sync (OBM master → Magento): STORE qty from `GetAllProduct`,
cost from the newest Stock FIFO Costing CSV in
`/Users/evon/Robo_eStore/magento/fifo_inbox/`, create missing IDs only, disable
orphans, CALL TO INQUIRE when cost is blank/zero.

```bash
# dry-run
uv run python -m magento_agent.obm_sync --fifo-inbox /Users/evon/Robo_eStore/magento/fifo_inbox

# apply
uv run python -m magento_agent.obm_sync --apply --confirm APPLY --fifo-inbox /Users/evon/Robo_eStore/magento/fifo_inbox

# LaunchAgent install (02:30 Asia/Singapore)
bash scripts/install_obm_magento_sync.sh install
```

Details: project store `docs/obm-magento-cron-sync.md`.

Magento 2.4.6-p3 on robomatics.sg does not expose Multi-Source Inventory REST
routes, so quantity is read and written with the legacy `stockItems` API.

## 1. Create a Magento integration

In Magento Admin, open **System → Extensions → Integrations**, add an
integration, and grant only the catalog/product and inventory permissions
needed to read and update products. Activate it and copy its access token.

Copy the configuration template:

```bash
cp magento_agent/.env.example magento_agent/.env
```

Copy all four Magento integration values into `magento_agent/.env`, not
`.env.example`:

- `MAGENTO_ACCESS_TOKEN`
- `MAGENTO_ACCESS_TOKEN_SECRET`
- `CONSUMER_KEY`
- `CONSUMER_SECRET`

`.env.example` is a template and can be committed. `.env` is ignored by git.
This shop rejects standalone Bearer tokens, so the agent signs REST calls with
OAuth 1.0a using those four values.

## 2. Prepare the update file

### OBM Stock Value Report (Phase 1)

Export **Stock Value Report** from OBM with **Stock Value Based on FIFO Cost**.
The agent skips the letterhead and reads:

- `Stock Code` → Magento SKU
- `Total Qty` → warehouse quantity
- `Unit Cost` → Magento cost (FIFO)
- selling price = FIFO cost ÷ 0.6 (40% gross margin), rounded to 2 decimal places

Rows with FIFO cost `0` still update quantity; cost and store price are left
unchanged and flagged in the report.

Warehouse SKUs that are not in Magento are created as enabled simple products
(name from Stock Name, price = FIFO ÷ 0.6, qty from Total Qty, cost = FIFO).

Customer group prices are written as Magento tier prices (qty 1):

- General / not logged in: catalog price = FIFO ÷ 0.6
- END USER: FIFO ÷ 0.7
- Retailer: FIFO ÷ 0.75
- Wholesale: FIFO ÷ 0.8
- RoboCEO: FIFO cost (created automatically if missing)

Example:

```bash
uv run python -m magento_agent "Agent2/Stock Value Report 20261103.xlsx"
```

### Simple CSV / Excel

Use CSV or Excel with these case-insensitive columns:

- `sku` (required)
- `stock` (optional when only changing price)
- `price` (optional when only changing stock)
- `cost` / `unit cost` (optional; if present with no `price`, FIFO ÷ 0.6 is applied)

See `sample_updates.csv`. Blank stock or price cells leave that value unchanged.
Duplicate SKUs, negative values, and malformed numbers are rejected.

## 3. Dry run

From the repository root:

```bash
uv run python -m magento_agent path/to/updates.xlsx
```

The agent reads current Magento values, displays differences, and writes JSON
and CSV audit reports under `magento_agent/reports/`. It makes no changes.

Use `--limit 10` for a first pass against a handful of SKUs.

## 4. Apply an approved file

After reviewing the dry-run report:

```bash
uv run python -m magento_agent path/to/updates.xlsx --apply --confirm APPLY
```

Price changes over 50% are blocked by default. To apply a reviewed large price
change, add `--allow-large-price-changes`.

The default safety limit is 2000 input rows and can be changed with
`MAGENTO_MAX_UPDATES`.
