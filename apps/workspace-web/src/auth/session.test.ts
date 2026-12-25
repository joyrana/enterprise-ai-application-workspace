import { afterEach, describe, expect, it, vi } from "vitest";
import { mockFetch } from "../test/fetchMock";

const manager = {
  getUser: vi.fn(),
  signinRedirect: vi.fn(),
  signinCallback: vi.fn(),
  signoutRedirect: vi.fn(),
};
vi.mock("oidc-client-ts", () => ({
  UserManager: vi.fn(function () {
    return manager;
  }),
  WebStorageStateStore: vi.fn(),
  InMemoryWebStorage: vi.fn(),
}));

const CONFIG = "/api/v1/auth/config";
const OIDC = { mode: "oidc", issuer: "https://login.example.com", client_id: "web", scope: "openid", audience: "api" };

async function load() {
  vi.resetModules();
  return import("./session");
}

afterEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("session", () => {
  it("uses identity headers only when the API says it is in development mode", async () => {
    mockFetch([{ method: "GET", path: CONFIG, body: { mode: "dev" } }]);
    const s = await load();
    expect(await s.startSession("")).toBe(true);
    expect(await s.authHeaders()).toMatchObject({ "X-Dev-User": "demo-user" });
  });

  it("sends people to the identity provider and remembers where they were", async () => {
    mockFetch([{ method: "GET", path: CONFIG, body: OIDC }]);
    manager.getUser.mockResolvedValue(null);
    window.history.replaceState(null, "", "/projects/abc/code?x=1");
    const s = await load();
    expect(await s.startSession("")).toBe(false);
    expect(manager.signinRedirect).toHaveBeenCalledWith({ state: { returnTo: "/projects/abc/code?x=1" } });
    expect(await s.authHeaders()).toEqual({});
  });

  it("finishes sign-in, restores the page and sends only the bearer token", async () => {
    mockFetch([
      { method: "GET", path: CONFIG, body: OIDC },
      { method: "GET", path: "/api/v1/me", body: { tenant_id: "acme", user_id: "u-1", roles: [] } },
    ]);
    manager.signinCallback.mockResolvedValue({ state: { returnTo: "/projects/abc" } });
    manager.getUser.mockResolvedValue({ access_token: "t0k", expired: false });
    window.history.replaceState(null, "", "/auth/callback?code=1&state=2");
    const s = await load();
    expect(await s.startSession("")).toBe(true);
    expect(window.location.pathname).toBe("/projects/abc");
    expect(await s.authHeaders()).toEqual({ Authorization: "Bearer t0k" });
    expect(s.currentSession()).toEqual({ mode: "oidc", user: "u-1", tenant: "acme" });
  });

  it("never returns to another site", async () => {
    const { safeReturnPath } = await load();
    expect(safeReturnPath("/projects")).toBe("/projects");
    for (const bad of ["//evil.example", "/\\evil.example", "https://evil.example", "/auth/callback", undefined]) {
      expect(safeReturnPath(bad)).toBe("/");
    }
  });
});
