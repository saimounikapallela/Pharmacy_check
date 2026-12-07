/* Fetch wrappers for existing Pharmacy_check FastAPI endpoints */

window.PharmacyAPI = (() => {
  async function request(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `Request failed (${res.status})`);
    }
    return data;
  }

  return {
    getHealth: () => request("/api/health"),
    getFacilities: () => request("/api/facilities"),
    createFacility: (payload) =>
      request("/api/facilities", { method: "POST", body: JSON.stringify(payload) }),
    getDashboard: (facilityId) => request(`/api/dashboard?facility_id=${facilityId}`),
    getInventory: (facilityId, search = "", status = "all") =>
      request(
        `/api/inventory?facility_id=${facilityId}&search=${encodeURIComponent(search)}&status=${encodeURIComponent(status)}`
      ),
    lookupBarcode: (barcode, facilityId) =>
      request(`/api/barcode/${encodeURIComponent(barcode)}?facility_id=${facilityId}`),
    stockIn: (payload) =>
      request("/api/stock-in", { method: "POST", body: JSON.stringify(payload) }),
    stockOut: (payload) =>
      request("/api/stock-out", { method: "POST", body: JSON.stringify(payload) }),
    searchNetwork: (query, facilityId, onlyAvailable = false) =>
      request(
        `/api/network/search?query=${encodeURIComponent(query)}&facility_id=${facilityId}&only_available=${onlyAvailable}`
      ),
    executeRedistribution: (payload) =>
      request("/api/redistribution/execute", { method: "POST", body: JSON.stringify(payload) }),
    getTransferHistory: () => request("/api/redistribution/history"),
    getStockoutPredictions: (facilityId) =>
      request(`/api/intelligence/stockout?facility_id=${facilityId}`),
    getExpiryIntelligence: (facilityId) =>
      request(`/api/intelligence/expiry?facility_id=${facilityId}`),
    getRedistributionRecommendations: () => request("/api/intelligence/redistribution"),
    getProcurementPlan: (facilityId) =>
      request(`/api/intelligence/procurement?facility_id=${facilityId}`),
    getDecisionIntelligence: (facilityId) =>
      request(`/api/intelligence/decisions?facility_id=${facilityId}`),
    getIntelligenceSummary: (facilityId) =>
      request(`/api/intelligence/summary?facility_id=${facilityId}`),
    createProcurement: (payload) =>
      request("/api/procurement/create", { method: "POST", body: JSON.stringify(payload) }),
    resetDemo: () => request("/api/demo/reset", { method: "POST" }),
  };
})();
