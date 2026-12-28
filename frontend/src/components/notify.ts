import { api } from "../api";
import { useZone } from "../state";

export const NOTIFY = "audiobank:notify";

/** One short line above the player bar. Every action answers there, so nothing on the page moves. */
export function notify(text: string): void {
  window.dispatchEvent(new CustomEvent(NOTIFY, { detail: text }));
}

/** Runs an action and says when it did not work. Returns whether it did. */
export async function attempt(action: () => Promise<unknown>, done?: string): Promise<boolean> {
  try {
    await action();
    if (done) notify(done);
    return true;
  } catch (e) {
    notify((e as Error).message);
    return false;
  }
}

/** Something to play on the chosen speaker; without one it says so. */
export function usePlayer(): (action: (zone: string) => Promise<unknown>, done?: string) => Promise<boolean> {
  const { zoneId } = useZone();
  return async (action, done = "Wird abgespielt") => {
    if (!zoneId) {
      notify("Wähle zuerst einen Lautsprecher");
      return false;
    }
    return attempt(() => action(zoneId), done);
  };
}

/** "Erneut versuchen" when the whole server was away: start afresh once it answers. */
export async function reconnect(): Promise<void> {
  // the Android app may know another address that answers
  (window as unknown as { AudiobankApp?: { connect?: () => void } }).AudiobankApp?.connect?.();
  if (await attempt(api.zones)) window.location.reload();
}
