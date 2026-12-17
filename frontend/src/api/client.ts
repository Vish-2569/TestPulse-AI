export type Health = {
  status: string
  version: string
}

export async function fetchHealth(): Promise<Health> {
  const response = await fetch('/api/health')
  if (response.status !== 200) {
    throw new Error(`Health check failed: HTTP ${response.status}`)
  }
  return response.json()
}
