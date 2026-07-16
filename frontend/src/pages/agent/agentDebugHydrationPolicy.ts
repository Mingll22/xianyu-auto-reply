export async function runAfterAuthHydration(hydrated: boolean, action: () => void | Promise<void>): Promise<boolean> {
  if (!hydrated) return false
  await action()
  return true
}
