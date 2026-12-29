/**
 * The Android capsule exposes a deliberately tiny, fixed bridge. The dashboard
 * runs in a normal browser too, so every use must be optional.
 */
export type CapsuleBridge = {
  openSettings?: (target: string) => string;
  permission?: () => string;
  installed?: () => string;
  /** Fixed, zero-argument Linux provisioning recipe (Android capsule only). */
  provision?: () => string;
  /** Merged setup status JSON: last provision result plus latest echoed log. */
  setupStatus?: () => string;
  /** Ask Termux to echo the live setup log back into the app. */
  refreshSetupStatus?: () => string;
  /** Runtime ownership/state exposed by the Application-scoped controller. */
  runtimeMode?: () => string;
  /** "STATE|port|detail" snapshot from RuntimeController. */
  runtimeState?: () => string;
  /** "yes" only when the APK actually ships its own runtime bundle. */
  bundledRuntime?: () => string;
  alwaysOn?: () => boolean;
  setAlwaysOn?: (enabled: boolean) => void;
};

export type CapsuleRuntimeStatus = {
  state: string;
  port: number;
  detail: string;
};

/** Parse the controller's "STATE|port|detail" format defensively. */
export function parseRuntimeState(raw: unknown): CapsuleRuntimeStatus | null {
  if (typeof raw !== 'string') return null;
  const [state = '', portText = '', ...rest] = raw.split('|');
  if (!state) return null;
  const port = Number(portText);
  return {
    state,
    port: Number.isFinite(port) && port > 0 ? Math.trunc(port) : 0,
    detail: rest.join('|').trim(),
  };
}

declare global {
  interface Window {
    XgptRuntime?: CapsuleBridge;
  }
}

export type AndroidSettingsTarget =
  | 'accessibility'
  | 'app'
  | 'termux'
  | 'termux_api'
  | 'storage'
  | 'battery'
  | 'notifications'
  | 'shizuku'
  | 'files';

export function capsuleBridge(): CapsuleBridge | null {
  if (typeof window === 'undefined') return null;
  const bridge = window.XgptRuntime;
  if (!bridge || typeof bridge.openSettings !== 'function') return null;
  return bridge;
}

export function capsuleRuntimeBridge(): CapsuleBridge | null {
  if (typeof window === 'undefined') return null;
  const bridge = window.XgptRuntime;
  if (!bridge || typeof bridge.runtimeState !== 'function') return null;
  return bridge;
}

export function openAndroidSettings(target: AndroidSettingsTarget): boolean {
  const bridge = capsuleBridge();
  if (!bridge?.openSettings) return false;
  try {
    return bridge.openSettings(target) !== 'unknown';
  } catch {
    return false;
  }
}
