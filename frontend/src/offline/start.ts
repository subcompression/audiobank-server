/** The Android app (from 1.2 on) opened this page from its own copy because no server answered. */
export function openedWithoutServer(): boolean {
  return !!(window as unknown as { AudiobankApp?: { stored?: () => boolean } }).AudiobankApp?.stored?.();
}
