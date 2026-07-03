export function inr(value: string): string {
  const digits = value.replace(/[^0-9]/g, "");
  if (!digits) return value || "NA";
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0
  }).format(Number(digits));
}

export function splitPipe(value: string): string[] {
  return value
    .split("|")
    .map((item) => item.trim())
    .filter(Boolean);
}

export function statusLabel(value: string): string {
  return value.replaceAll("_", " ");
}
