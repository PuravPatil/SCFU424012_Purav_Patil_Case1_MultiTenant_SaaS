// SYNTHETIC demo identities for the local prototype.
// Choosing a tenant in the dashboard = "logging in" as that tenant: the UI then sends
// that tenant's demo API key in the X-Api-Key header. The backend - not the UI -
// decides which data the key may touch.
export const TENANTS = {
  'tenant-acme': { label: 'Tenant A', name: 'Acme Logistics', key: 'demo-key-acme-7f3a', color: '#38bdf8', icon: '🚚' },
  'tenant-globex': { label: 'Tenant B', name: 'Globex Retail', key: 'demo-key-globex-91c2', color: '#f472b6', icon: '🛍️' },
}
export const other = (tid) => Object.keys(TENANTS).find((t) => t !== tid)
