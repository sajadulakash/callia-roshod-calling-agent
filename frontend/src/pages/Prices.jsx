import { useEffect, useState } from 'react';
import { useApi, useDebounced } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { Badge, BranchSelect, DataState, Empty, PageHeader, Pagination, SearchBox } from '../components/common.jsx';
import { formatDate, formatMoney } from '../lib/format.js';

const PAGE_SIZE = 50;

function priceCell(p) {
  if (p.price_from != null && p.price_to != null) return `${formatMoney(p.price_from)}–${formatMoney(p.price_to).replace('৳', '')}`;
  return formatMoney(p.roshod_price);
}

function discountCell(p) {
  if (p.above_mrp) return <Badge tone="warn">Above MRP</Badge>;
  if (!p.saving) return <span className="muted">—</span>;
  return (
    <>
      {formatMoney(p.saving)} <span className="muted small">({p.discount_pct}%)</span>
    </>
  );
}

function stockCell(p) {
  if (!p.available) return <Badge tone="neutral">Out of stock</Badge>;
  const qty = p.qty_available;
  return <Badge tone="good">{qty == null ? 'In stock' : Number(qty).toLocaleString('en-US', { maximumFractionDigits: 2 })}</Badge>;
}

export default function Prices() {
  const { branchId } = useApp();
  const [search, setSearch] = useState('');
  const [inStock, setInStock] = useState(true);
  const q = useDebounced(search, 350);
  const [page, setPage] = useState(1);
  useEffect(() => setPage(1), [branchId, q, inStock]);

  const { data, error, loading, reload } = useApi(
    '/prices',
    { branch_id: branchId, search: q, page, page_size: PAGE_SIZE, in_stock: inStock },
    { enabled: Boolean(branchId) },
  );

  return (
    <>
      <PageHeader title="Price lists" />
      <div className="toolbar">
        <BranchSelect allowAll={false} />
        {branchId && <SearchBox value={search} onChange={setSearch} placeholder="Search products…" />}
        {branchId && (
          <label className="check toolbar-check">
            <input type="checkbox" checked={inStock} onChange={(e) => setInStock(e.target.checked)} />
            <span>In stock only</span>
          </label>
        )}
      </div>
      {!branchId ? (
        <Empty title="Choose a branch" />
      ) : (
        <DataState
          data={data}
          error={error}
          loading={loading}
          onRetry={reload}
          isEmpty={(d) => !d.items?.length}
          emptyTitle={q ? 'No products match your search' : 'No products'}
        >
          {(d) => (
            <>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Product</th>
                      <th className="num">MRP</th>
                      <th className="num">Roshod price</th>
                      <th className="num">Discount</th>
                      <th>Price from</th>
                      <th>Stock</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.items.map((p) => (
                      <tr key={p.product_id}>
                        <td className="wrap">
                          <div className="bn">{p.name_bn}{p.pack_size ? ` ${p.pack_size}` : ''}</div>
                          {p.product_code && <div className="muted small">{p.product_code}</div>}
                        </td>
                        <td className="num">{formatMoney(p.mrp)}</td>
                        <td className="num strong">{priceCell(p)}</td>
                        <td className="num">{discountCell(p)}</td>
                        <td>
                          {p.price_source === 'pricelist' ? (
                            <>
                              <div>{p.offer_name || 'Price list'}</div>
                              {p.offer_ends && <div className="muted small">Until {formatDate(p.offer_ends)}</div>}
                            </>
                          ) : (
                            <span className="muted">Pack MRP</span>
                          )}
                        </td>
                        <td>{stockCell(p)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination page={d.page || page} pageSize={d.page_size || PAGE_SIZE} total={d.total} onPage={setPage} />
            </>
          )}
        </DataState>
      )}
    </>
  );
}
