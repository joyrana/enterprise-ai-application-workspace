import type { UserManager } from "oidc-client-ts";
import { ROLES, RULES } from "./access";

/**
 * public/config.json, read when the app starts, so one build works in every environment:
 *
 *   {
 *     "apiUrl": "https://api.example.com",
 *     "oidc": { "issuer": "https://login.example.com", "clientId": "my-app", "rolesClaim": "roles" }
 *   }
 *
 * Without `apiUrl` the app is a preview: records stay in this browser and you can switch roles.
 */
export interface AppConfig {
  apiUrl?: string;
  oidc?: { issuer: string; clientId: string; scope?: string; audience?: string; rolesClaim?: string };
}

export interface Session {
  /** True when there is no server: roles are chosen in the app, not proven. */
  preview: boolean;
  user: string;
  roles: readonly string[];
}

const CALLBACK = "/auth/callback";

let config: AppConfig = {};
let session: Session = { preview: true, user: "Preview", roles: ROLES.map((r) => r.id) };
let manager: UserManager | null = null;
const listeners = new Set<() => void>();

export const currentConfig = () => config;
export const currentSession = () => session;

export function subscribeSession(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function setSession(next: Session): void {
  session = next;
  listeners.forEach((listener) => listener());
}

/** Preview only: look at the app as someone with this role. */
export function previewRole(role: string): void {
  if (!session.preview) return;
  setSession({ ...session, roles: role ? [role] : ROLES.map((r) => r.id) });
}

export async function authHeaders(): Promise<Record<string, string>> {
  const user = await manager?.getUser();
  return user && !user.expired ? { Authorization: `Bearer ${user.access_token}` } : {};
}

export async function signOut(): Promise<void> {
  await manager?.signoutRedirect({ post_logout_redirect_uri: window.location.origin });
}

function rolesIn(claims: Record<string, unknown>, path: string): string[] {
  const value = path in claims ? claims[path] : path.split(".").reduce<unknown>(
    (node, part) => (typeof node === "object" && node !== null ? (node as Record<string, unknown>)[part] : undefined),
    claims,
  );
  const names = typeof value === "string" ? value.split(" ") : Array.isArray(value) ? value : [];
  return names.filter((name): name is string => ROLES.some((r) => r.id === name));
}

/** Resolves false when the browser is on its way to the identity provider. */
export async function startSession(): Promise<boolean> {
  const response = await fetch("/config.json", { cache: "no-store" });
  try {
    config = (await response.json()) as AppConfig;
  } catch {
    throw new Error("config.json is missing or is not valid JSON.");
  }
  if (!config.apiUrl) return true;
  const settings = config.oidc;
  if (!settings) {
    if (Object.keys(RULES).length > 0) {
      throw new Error("This app has access rules, so config.json must set up sign-in (oidc) next to apiUrl.");
    }
    setSession({ preview: false, user: "", roles: [] });
    return true;
  }

  const oidc = await import("oidc-client-ts");
  manager = new oidc.UserManager({
    authority: settings.issuer,
    client_id: settings.clientId,
    redirect_uri: window.location.origin + CALLBACK,
    scope: settings.scope ?? "openid profile",
    response_type: "code",
    extraQueryParams: settings.audience ? { audience: settings.audience } : undefined,
    // Tokens stay in memory. A reload signs in again through the provider's own session.
    userStore: new oidc.WebStorageStateStore({ store: new oidc.InMemoryWebStorage() }),
    stateStore: new oidc.WebStorageStateStore({ store: window.sessionStorage }),
    automaticSilentRenew: true,
  });
  if (window.location.pathname === CALLBACK) {
    const returned = await manager.signinCallback();
    if (!returned) return false; // a silent renewal in a hidden frame
    const target = (returned.state as { returnTo?: unknown } | null)?.returnTo;
    const safe = typeof target === "string" && /^\/(?![/\\])/.test(target) ? target : "/";
    window.history.replaceState(null, "", safe);
  }
  const user = await manager.getUser();
  if (!user) {
    await manager.signinRedirect({ state: { returnTo: window.location.pathname + window.location.search } });
    return false;
  }
  setSession({
    preview: false,
    user: user.profile.name ?? user.profile.sub,
    roles: rolesIn(user.profile as Record<string, unknown>, settings.rolesClaim ?? "roles"),
  });
  return true;
}
