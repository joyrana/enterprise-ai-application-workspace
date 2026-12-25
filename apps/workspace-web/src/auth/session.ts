/**
 * Who is signed in, and how requests prove it.
 *
 * The server decides the mode (`GET /api/v1/auth/config`):
 * - `oidc`: authorization code flow with PKCE against the organization's identity provider.
 *   Tokens are kept in memory only, so other scripts or a stolen disk cannot read them later.
 *   Reloading the page signs in again silently through the provider's own session.
 * - `dev`: identity headers for local development. The API refuses this mode in production.
 */
import type { UserManager } from "oidc-client-ts";

export interface AuthConfig {
  mode: "dev" | "oidc";
  issuer?: string | null;
  client_id?: string | null;
  scope?: string | null;
  audience?: string | null;
}

export interface Session {
  mode: "dev" | "oidc";
  user: string;
  tenant: string;
}

const dev = {
  tenant: import.meta.env.VITE_DEV_TENANT ?? "demo",
  user: import.meta.env.VITE_DEV_USER ?? "demo-user",
  /** The demo user administers its organization (set VITE_DEV_ROLES="" to drop it). */
  roles: import.meta.env.VITE_DEV_ROLES ?? "org-admin",
};

export const CALLBACK_PATH = "/auth/callback";

let session: Session = { mode: "dev", user: dev.user, tenant: dev.tenant };
let manager: UserManager | null = null;

export function currentSession(): Session {
  return session;
}

export async function authHeaders(): Promise<Record<string, string>> {
  if (manager === null) {
    return {
      "X-Dev-Tenant": dev.tenant,
      "X-Dev-User": dev.user,
      ...(dev.roles ? { "X-Dev-Roles": dev.roles } : {}),
    };
  }
  const user = await manager.getUser();
  return user && !user.expired ? { Authorization: `Bearer ${user.access_token}` } : {};
}

/** Only same-origin paths: a crafted sign-in state must not send people to another site. */
export function safeReturnPath(value: unknown): string {
  return typeof value === "string" && /^\/(?![/\\])/.test(value) && !value.startsWith(CALLBACK_PATH) ? value : "/";
}

/** Leaves the page for the identity provider and comes back to the same address. */
export async function signIn(): Promise<void> {
  const returnTo = window.location.pathname + window.location.search;
  await manager?.signinRedirect({ state: { returnTo } });
}

export async function signOut(): Promise<void> {
  await manager?.signoutRedirect({ post_logout_redirect_uri: window.location.origin });
}

/**
 * Resolves `true` when the app can render, or `false` when the browser is on its way to the
 * identity provider.
 */
export async function startSession(baseUrl: string): Promise<boolean> {
  const response = await fetch(`${baseUrl}/api/v1/auth/config`, { headers: { Accept: "application/json" } });
  if (!response.ok) throw new Error(`The workspace API answered ${response.status}.`);
  const config = (await response.json()) as AuthConfig;
  if (config.mode === "dev") return true;
  if (!config.issuer || !config.client_id) throw new Error("OIDC_WEB_CLIENT_ID is not configured on the API.");

  // Loaded only when needed: local development never downloads it.
  const oidc = await import("oidc-client-ts");
  manager = new oidc.UserManager({
    authority: config.issuer,
    client_id: config.client_id,
    redirect_uri: window.location.origin + CALLBACK_PATH,
    scope: config.scope ?? "openid profile",
    response_type: "code",
    // Some providers issue an access token for an API only when it is named in the request.
    extraQueryParams: config.audience ? { audience: config.audience } : undefined,
    userStore: new oidc.WebStorageStateStore({ store: new oidc.InMemoryWebStorage() }),
    stateStore: new oidc.WebStorageStateStore({ store: window.sessionStorage }),
    automaticSilentRenew: true,
  });

  if (window.location.pathname === CALLBACK_PATH) {
    const user = await manager.signinCallback();
    if (!user) return false; // a silent renewal inside a hidden frame
    window.history.replaceState(null, "", safeReturnPath((user.state as { returnTo?: unknown } | null)?.returnTo));
  }
  if (!(await manager.getUser())) {
    await signIn();
    return false;
  }
  const me = await fetch(`${baseUrl}/api/v1/me`, { headers: await authHeaders() });
  if (!me.ok) {
    const problem = (await me.json().catch(() => null)) as { detail?: string } | null;
    throw new Error(problem?.detail ?? `The workspace refused your account (${me.status}).`);
  }
  const identity = (await me.json()) as { tenant_id: string; user_id: string };
  session = { mode: "oidc", user: identity.user_id, tenant: identity.tenant_id };
  return true;
}
