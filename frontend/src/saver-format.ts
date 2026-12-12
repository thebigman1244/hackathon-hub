const usd = new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 6 });
const quantity = new Intl.NumberFormat();

export function formatCost(value?: number | null) {
  return typeof value === "number" && Number.isFinite(value) ? usd.format(value) : "Unavailable";
}

export function formatCount(value?: number | null) {
  return typeof value === "number" && Number.isFinite(value) ? quantity.format(value) : "Unavailable";
}

export function providerLabel(value?: string | null) {
  if (value === "openrouter") return "OpenRouter";
  if (value === "typesafe") return "TypeSafe";
  return "Unavailable";
}
