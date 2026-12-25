import { Button, Caption1, MessageBar, MessageBarBody, Select } from "@fluentui/react-components";
import { useSyncExternalStore, type ReactNode } from "react";
import { can, canOpen, ROLES, type Action } from "../access";
import { currentConfig, currentSession, previewRole, signOut, subscribeSession } from "../session";

/** What the signed-in person may do. Hides what they may not; the backend is what stops them. */
export function useAccess() {
  const { roles } = useSyncExternalStore(subscribeSession, currentSession);
  return {
    can: (resource: string, action: Action) => can(roles, resource, action),
    canOpen: (path: string) => canOpen(roles, path),
  };
}

export function NotAllowed({ children }: { children: ReactNode }) {
  return (
    <MessageBar intent="warning">
      <MessageBarBody>{children}</MessageBarBody>
    </MessageBar>
  );
}

/** Shows a screen only to people whose role may open it. */
export function Guard({ path, children }: { path: string; children: ReactNode }) {
  return useAccess().canOpen(path) ? children : <NotAllowed>Your role does not give you access to this page.</NotAllowed>;
}

export function SessionBar() {
  const session = useSyncExternalStore(subscribeSession, currentSession);
  if (!session.preview) {
    return session.user ? (
      <div>
        <Caption1 as="p">{`Signed in as ${session.user}`}</Caption1>
        {currentConfig().oidc && (
          <Button size="small" onClick={() => void signOut()}>
            Sign out
          </Button>
        )}
      </div>
    ) : null;
  }
  return (
    <div>
      <Caption1 as="p">Preview: records stay in this browser.</Caption1>
      {ROLES.length > 0 && (
        <Select size="small" aria-label="View as" onChange={(_, data) => previewRole(data.value)}>
          <option value="">All roles</option>
          {ROLES.map((role) => (
            <option key={role.id} value={role.id}>
              {role.name}
            </option>
          ))}
        </Select>
      )}
    </div>
  );
}
