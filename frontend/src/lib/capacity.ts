export const MAX_CAPACITY = 500 // the most orders GET /api/v1/alerts returns

/** The typed capacity, or undefined while it is not a number of orders the API accepts. */
export const parseCapacity = (raw: string): number | undefined => {
  const n = Number(raw)
  return Number.isInteger(n) && n >= 1 && n <= MAX_CAPACITY ? n : undefined
}
