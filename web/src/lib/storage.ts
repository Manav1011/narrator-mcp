import { useCallback, useState } from 'react'

// Browser storage can be unavailable; the app must still work without it.
export function load<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(`ar.${key}`)
    return raw === null ? fallback : (JSON.parse(raw) as T)
  } catch {
    return fallback
  }
}

export function save(key: string, value: unknown) {
  try {
    localStorage.setItem(`ar.${key}`, JSON.stringify(value))
  } catch {
    /* ignore */
  }
}

export function useStored<T>(key: string, fallback: T) {
  const [value, setValue] = useState<T>(() => load(key, fallback))
  const set = useCallback((v: T) => (setValue(v), save(key, v)), [key])
  return [value, set] as const
}
